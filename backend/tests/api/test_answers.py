"""API odpowiedzi na fałszywym modelu: strumień SSE, sesja, zapis i odczyt."""

import asyncio
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import Runnable, RunnableLambda

from app.answering.schemas import (
    ClaimVerdict,
    ConflictCheckOutput,
    ConflictComparisonOutput,
    DraftClaim,
    DraftOutput,
    VerifyOutput,
)
from app.api.answers import ChatModelFactory, get_chat_model_factory
from app.main import app
from app.settings import Settings
from app.techqa.chunking import ChunkerConfig
from app.techqa.importer import import_snapshot
from app.techqa.search import search_chunks
from tests.answering.fakes import Script, ScriptedChatModel
from tests.techqa.helpers import CHUNK_SET_ID, SNAPSHOT_ID, build_snapshot

pytestmark = pytest.mark.db

QUESTION = "information about this problem"
COOKIE = "kops_session"
BM25_RETRIEVAL = {
    "method_configured": "bm25",
    "method_used": "bm25",
    "fallback_reason": None,
}


class FailingChatModel(BaseChatModel):
    """Model, którego każde wywołanie kończy się limitem czasu."""

    @property
    def _llm_type(self) -> str:
        return "failing-fake"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise AssertionError("graf ma używać wyłącznie with_structured_output")

    def with_structured_output(
        self, schema: Any, **kwargs: Any
    ) -> Runnable[LanguageModelInput, Any]:
        def fail(_: LanguageModelInput) -> Any:
            raise TimeoutError("limit czasu modelu")

        return RunnableLambda(fail)


class SlowChatModel(BaseChatModel):
    """Model, który odpowiada dłużej niż termin całego zapytania."""

    @property
    def _llm_type(self) -> str:
        return "slow-fake"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise AssertionError("graf ma używać wyłącznie with_structured_output")

    def with_structured_output(
        self, schema: Any, **kwargs: Any
    ) -> Runnable[LanguageModelInput, Any]:
        async def slow(_: LanguageModelInput) -> Any:
            await asyncio.sleep(10)
            raise AssertionError("termin zapytania powinien minąć wcześniej")

        return RunnableLambda(slow)


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHUNK_SET_ID", CHUNK_SET_ID)
    monkeypatch.setenv("RETRIEVAL_METHOD", "bm25")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)


@pytest.fixture
def use_model() -> Iterator[Callable[[BaseChatModel], None]]:
    """Podmienia fabrykę modelu czatu w aplikacji."""

    def install(model: BaseChatModel) -> None:
        def factory(_: Settings) -> BaseChatModel:
            return model

        def provider() -> ChatModelFactory:
            return factory

        app.dependency_overrides[get_chat_model_factory] = provider

    yield install
    app.dependency_overrides.pop(get_chat_model_factory, None)


def scripted_answer(conn: psycopg.Connection) -> ScriptedChatModel:
    """Model, który cytuje dwa najlepsze fragmenty i uznaje je za poparte."""
    hits = search_chunks(conn, QUESTION, method="bm25", chunk_set_id=CHUNK_SET_ID, k=8)
    assert len(hits) >= 2, "mini-migawka ma za mało trafień"
    claims = [
        DraftClaim(
            text=f"Claim {i}.",
            code=None,
            chunk_id=hit.chunk_id,
            quote=hit.snippet[:40].strip(),
        )
        for i, hit in enumerate(hits[:2])
    ]
    verdicts = [
        ClaimVerdict(claim_index=i, reasoning="r", verdict="supported")
        for i in range(len(claims))
    ]
    conflicts = (
        [
            ConflictCheckOutput(
                reasoning="Claims complement each other.",
                has_conflict=False,
                scope_relation=None,
                side_a_claim_indices=[],
                side_b_claim_indices=[],
                conflicting_doc_ids=[],
                summary=None,
                comparison=None,
                refine_hint=None,
            )
        ]
        if hits[0].doc_id != hits[1].doc_id
        else []
    )
    script = Script(
        drafts=[DraftOutput(claims=claims)],
        verifies=[VerifyOutput(verdicts=verdicts)],
        conflicts=conflicts,
    )
    return ScriptedChatModel(script=script)


def scripted_conflict(conn: psycopg.Connection) -> ScriptedChatModel:
    """Model, który cytuje dwa różne dokumenty i zgłasza konflikt A vs B."""
    hits = search_chunks(conn, QUESTION, method="bm25", chunk_set_id=CHUNK_SET_ID, k=8)
    first = hits[0]
    second = next(h for h in hits[1:] if h.doc_id != first.doc_id)
    claims = [
        DraftClaim(
            text="Recommendation A.",
            code=None,
            chunk_id=first.chunk_id,
            quote=first.snippet[:40].strip(),
        ),
        DraftClaim(
            text="Recommendation B.",
            code=None,
            chunk_id=second.chunk_id,
            quote=second.snippet[:40].strip(),
        ),
    ]
    verdicts = [
        ClaimVerdict(claim_index=0, reasoning="r", verdict="supported"),
        ClaimVerdict(claim_index=1, reasoning="r", verdict="supported"),
    ]
    conflict = ConflictCheckOutput(
        reasoning="Documents give mutually exclusive values.",
        has_conflict=True,
        scope_relation="unknown_scope",
        side_a_claim_indices=[0],
        side_b_claim_indices=[1],
        conflicting_doc_ids=[first.doc_id, second.doc_id],
        summary="Sources give different recommendations.",
        comparison=ConflictComparisonOutput(
            value_label="setting",
            side_a_value="A",
            side_b_value="B",
        ),
        refine_hint="Specify the version.",
    )
    return ScriptedChatModel(
        script=Script(
            drafts=[DraftOutput(claims=claims)],
            verifies=[VerifyOutput(verdicts=verdicts)],
            conflicts=[conflict],
        )
    )


def parse_sse(text: str) -> list[tuple[str, Any]]:
    events: list[tuple[str, Any]] = []
    for block in text.split("\n\n"):
        name = ""
        data = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data += line.removeprefix("data:").strip()
        if name:
            events.append((name, json.loads(data)))
    return events


def post(client: TestClient, question: str = QUESTION) -> list[tuple[str, Any]]:
    response = client.post("/api/answers", json={"question": question})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return parse_sse(response.text)


def count_answers(conn: psycopg.Connection) -> int:
    row = conn.execute("SELECT count(*) FROM answers").fetchone()
    assert row is not None
    return int(row[0])


def test_stream_has_stages_in_order_and_ends_with_result(
    api_client: TestClient,
    imported_conn: psycopg.Connection,
    use_model: Callable[[BaseChatModel], None],
) -> None:
    use_model(scripted_answer(imported_conn))
    events = post(api_client)

    names = [name for name, _ in events]
    assert set(names[:-1]) == {"stage"}
    assert names[-1] == "result"
    stages = [(d["stage"], d["status"]) for name, d in events if name == "stage"]
    hits = search_chunks(
        imported_conn, QUESTION, method="bm25", chunk_set_id=CHUNK_SET_ID, k=8
    )
    expected_stages = [
        ("retrieve", "started"),
        ("retrieve", "done"),
        ("draft", "started"),
        ("draft", "done"),
        ("quote_check", "started"),
        ("quote_check", "done"),
        ("verify", "started"),
        ("verify", "done"),
    ]
    if hits[0].doc_id != hits[1].doc_id:
        expected_stages.extend(
            [("detect_conflict", "started"), ("detect_conflict", "done")]
        )
    expected_stages.extend([("compose", "started"), ("compose", "done")])
    assert stages == expected_stages
    result = events[-1][1]
    assert result["outcome"] == "answered"
    assert count_answers(imported_conn) == 1


def test_session_cookie_is_issued_httponly_and_only_hash_is_stored(
    api_client: TestClient,
    imported_conn: psycopg.Connection,
    use_model: Callable[[BaseChatModel], None],
) -> None:
    use_model(scripted_answer(imported_conn))
    response = api_client.post("/api/answers", json={"question": QUESTION})
    set_cookie = response.headers["set-cookie"]
    assert set_cookie.startswith(f"{COOKIE}=")
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    assert "Path=/api" in set_cookie
    assert "Secure" not in set_cookie

    token = api_client.cookies[COOKIE]
    row = imported_conn.execute("SELECT session_hash FROM answers").fetchone()
    assert row is not None
    assert row[0] != token
    assert len(row[0]) == 64


def test_get_in_same_session_returns_saved_result(
    api_client: TestClient,
    imported_conn: psycopg.Connection,
    use_model: Callable[[BaseChatModel], None],
) -> None:
    use_model(scripted_answer(imported_conn))
    answer_id = post(api_client)[-1][1]["answer_id"]

    response = api_client.get(f"/api/answers/{answer_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == answer_id
    assert body["question"] == QUESTION
    assert body["outcome"] == "answered"
    assert body["snapshot_id"] == SNAPSHOT_ID
    assert body["chunk_set_id"] == CHUNK_SET_ID
    assert [c["text"] for c in body["result"]["claims"]] == ["Claim 0.", "Claim 1."]
    assert body["config"]["k"] == 8
    assert body["config"]["retrieval_method"] == "bm25"
    assert body["config"]["retrieval_method_used"] == "bm25"
    assert body["retrieval"] == BM25_RETRIEVAL
    assert body["config"]["chunk_set_ids"] == [CHUNK_SET_ID]
    assert set(body["config"]["prompt_versions"]) == {
        "draft",
        "verify",
        "detect_conflict",
    }
    assert body["duration_ms"] is not None


def test_unavailable_embeddings_are_saved_as_bm25_fallback(
    api_client: TestClient,
    imported_conn: psycopg.Connection,
    use_model: Callable[[BaseChatModel], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RETRIEVAL_METHOD", "hybrid")
    monkeypatch.delenv("EMBEDDING_BASE_URL", raising=False)
    use_model(scripted_answer(imported_conn))
    answer_id = post(api_client)[-1][1]["answer_id"]

    body = api_client.get(f"/api/answers/{answer_id}").json()

    assert body["outcome"] == "answered"
    assert body["config"]["retrieval_method"] == "hybrid"
    assert body["config"]["retrieval_method_used"] == "bm25"
    assert body["retrieval"] == {
        "method_configured": "hybrid",
        "method_used": "bm25",
        "fallback_reason": "embeddings_unavailable",
    }


def test_record_without_retrieval_keys_reads_as_bm25(
    api_client: TestClient,
    imported_conn: psycopg.Connection,
    use_model: Callable[[BaseChatModel], None],
) -> None:
    use_model(scripted_answer(imported_conn))
    answer_id = post(api_client)[-1][1]["answer_id"]
    imported_conn.execute(
        "UPDATE answers SET config = config"
        " - 'retrieval_method' - 'retrieval_method_used' WHERE id = %s",
        (answer_id,),
    )
    imported_conn.commit()

    response = api_client.get(f"/api/answers/{answer_id}")

    assert response.status_code == 200
    assert "retrieval_method" not in response.json()["config"]
    assert response.json()["retrieval"] == BM25_RETRIEVAL


def test_other_or_missing_cookie_is_404(
    api_client: TestClient,
    imported_conn: psycopg.Connection,
    use_model: Callable[[BaseChatModel], None],
) -> None:
    use_model(scripted_answer(imported_conn))
    answer_id = post(api_client)[-1][1]["answer_id"]

    api_client.cookies.clear()
    api_client.cookies.set(COOKIE, "inna-sesja", domain="testserver", path="/api")
    assert api_client.get(f"/api/answers/{answer_id}").status_code == 404

    # Druga, prawdziwa sesja (wydana przez POST) też nie widzi cudzej odpowiedzi.
    api_client.cookies.clear()
    use_model(scripted_answer(imported_conn))
    post(api_client, "Inne pytanie drugiej sesji")
    assert COOKIE in api_client.cookies
    assert api_client.get(f"/api/answers/{answer_id}").status_code == 404

    api_client.cookies.clear()
    response = api_client.get(f"/api/answers/{answer_id}")
    assert response.status_code == 404
    assert "set-cookie" not in response.headers


def test_unknown_or_malformed_id_is_404(api_client: TestClient) -> None:
    api_client.cookies.set(COOKIE, "jakas-sesja", domain="testserver", path="/api")
    unknown = "00000000-0000-4000-8000-000000000000"
    assert api_client.get(f"/api/answers/{unknown}").status_code == 404
    assert api_client.get("/api/answers/nie-uuid").status_code == 404


def test_model_failure_saves_failed_row_and_sends_error(
    api_client: TestClient,
    imported_conn: psycopg.Connection,
    use_model: Callable[[BaseChatModel], None],
) -> None:
    use_model(FailingChatModel())
    events = post(api_client)

    name, data = events[-1]
    assert name == "error"
    assert data["code"] == "model_unavailable"
    assert data["answer_id"] is not None
    row = imported_conn.execute(
        "SELECT outcome, result, error FROM answers WHERE id = %s", (data["answer_id"],)
    ).fetchone()
    assert row is not None
    assert row[0] == "failed"
    assert row[1] is None
    assert "TimeoutError" in row[2]

    record = api_client.get(f"/api/answers/{data['answer_id']}").json()
    assert record["outcome"] == "failed"
    assert record["result"] is None


def test_missing_api_key_sends_error_without_row(
    api_client: TestClient, imported_conn: psycopg.Connection
) -> None:
    events = post(api_client)
    assert len(events) == 1
    name, data = events[0]
    assert name == "error"
    assert data["code"] == "model_not_configured"
    assert data["answer_id"] is None
    assert count_answers(imported_conn) == 0


@pytest.mark.parametrize("question", ["", "   ", "x" * 2001])
def test_invalid_question_is_422(api_client: TestClient, question: str) -> None:
    response = api_client.post("/api/answers", json={"question": question})
    assert response.status_code == 422


def test_answer_survives_snapshot_reimport(
    api_client: TestClient,
    imported_conn: psycopg.Connection,
    use_model: Callable[[BaseChatModel], None],
    tmp_path: Path,
) -> None:
    use_model(scripted_answer(imported_conn))
    answer_id = post(api_client)[-1][1]["answer_id"]

    again = tmp_path / "again"
    again.mkdir()
    data_dir, manifest = build_snapshot(again)
    import_snapshot(imported_conn, data_dir, manifest, ChunkerConfig())

    assert count_answers(imported_conn) == 1
    record = api_client.get(f"/api/answers/{answer_id}")
    assert record.status_code == 200
    assert record.json()["outcome"] == "answered"


def test_answer_deadline_saves_failed_row_and_sends_error(
    api_client: TestClient,
    imported_conn: psycopg.Connection,
    use_model: Callable[[BaseChatModel], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANSWER_DEADLINE_S", "0.5")
    use_model(SlowChatModel())
    events = post(api_client)

    assert [name for name, _ in events][0] == "stage"
    name, data = events[-1]
    assert name == "error"
    assert data["code"] == "model_unavailable"
    assert data["answer_id"] is not None
    row = imported_conn.execute(
        "SELECT outcome, error FROM answers WHERE id = %s", (data["answer_id"],)
    ).fetchone()
    assert row is not None
    assert row[0] == "failed"
    assert "TimeoutError" in row[1]


def test_conflicting_stream_saves_conflicting_outcome_and_loads_via_get(
    api_client: TestClient,
    imported_conn: psycopg.Connection,
    use_model: Callable[[BaseChatModel], None],
) -> None:
    use_model(scripted_conflict(imported_conn))
    events = post(api_client)

    stages = [(d["stage"], d["status"]) for name, d in events if name == "stage"]
    assert ("detect_conflict", "started") in stages
    assert ("detect_conflict", "done") in stages
    assert stages[-2:] == [("compose", "started"), ("compose", "done")]

    name, payload = events[-1]
    assert name == "result"
    assert payload["outcome"] == "conflicting"
    answer_id = payload["answer_id"]

    row = imported_conn.execute(
        "SELECT outcome FROM answers WHERE id = %s", (answer_id,)
    ).fetchone()
    assert row == ("conflicting",)

    record = api_client.get(f"/api/answers/{answer_id}")
    assert record.status_code == 200
    body = record.json()
    assert body["outcome"] == "conflicting"
    assert body["config"]["chunk_set_ids"] == [CHUNK_SET_ID]
    res = body["result"]
    assert res["outcome"] == "conflicting"
    assert res["conflict_type"] == "different_recommendations"
    assert len(res["sides"]) == 2
    assert [s["label"] for s in res["sides"]] == ["A", "B"]
    assert [r["kind"] for r in res["comparison_rows"]] == [
        "recommendation",
        "audience",
        "doc_date",
        "product_version",
    ]


def test_historical_citation_without_new_fields_loads_from_db(
    api_client: TestClient,
    imported_conn: psycopg.Connection,
    use_model: Callable[[BaseChatModel], None],
) -> None:
    # Uzyskaj prawdziwą sesję przez POST, potem nadpisz `result` historycznym JSON.
    use_model(scripted_answer(imported_conn))
    answer_id = post(api_client)[-1][1]["answer_id"]

    legacy_result = {
        "outcome": "answered",
        "claims": [{"text": "Legacy claim.", "code": None, "citation": 1}],
        "citations": [
            {
                "n": 1,
                "chunk_id": f"{CHUNK_SET_ID}/doc0/0",
                "doc_id": "doc0",
                "title": "Legacy Title",
                "headings": [],
                "claims": [
                    {
                        "claim_index": 0,
                        "quote": "Legacy quote",
                        "quote_start": 0,
                        "quote_end": 12,
                    }
                ],
            }
        ],
        "checked_chunks": [],
        "omitted_claims": 0,
    }
    imported_conn.execute(
        "UPDATE answers SET result = %s::jsonb WHERE id = %s",
        (json.dumps(legacy_result), answer_id),
    )
    imported_conn.commit()

    response = api_client.get(f"/api/answers/{answer_id}")
    assert response.status_code == 200
    cit = response.json()["result"]["citations"][0]
    assert cit["snapshot_id"] is None
    assert cit["is_synthetic"] is False
    assert cit["doc_date"] is None
    assert cit["product_version"] is None
