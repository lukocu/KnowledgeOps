"""Spadek do BM25 w aplikacji: funkcja, grafy odpowiedzi i audytu, ślad (bez bazy)."""

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from langchain_core.callbacks import BaseCallbackHandler

from app.answering.graph import build_answer_graph, initial_state
from app.answering.schemas import RetrievalInfo
from app.auditing.graph import (
    build_audit_graph,
    initial_audit_state,
    make_pool_retriever,
    summarize_retrieval,
)
from app.auditing.schemas import ExtractedClaim, ExtractOutput
from app.db import AsyncPool
from app.retrieval import (
    EmbeddingUnavailableError,
    RetrievalOutcome,
    RetrievedChunk,
    retrieve_with_fallback,
)
from app.settings import Settings
from tests.answering.fakes import Script, ScriptedChatModel
from tests.test_audit_graph import AuditScript, FakeAuditChatModel, _context

pytestmark = pytest.mark.anyio

BASE_SET = "cs-base"


class _DummyPool:
    """Pula bez bazy; liczy otwarte połączenia."""

    def __init__(self) -> None:
        self.open = 0

    @asynccontextmanager
    async def connection(self, **_: Any) -> Any:
        self.open += 1
        try:
            yield object()
        finally:
            self.open -= 1


@dataclass
class FakeBackend:
    """Sztuczny embedder i sztuczne `retrieve` (zapamiętuje wywołania)."""

    pool: _DummyPool = field(default_factory=_DummyPool)
    hits: list[RetrievedChunk] = field(default_factory=list)
    embed_error: Callable[[str], Exception | None] = lambda _: None
    retrieve_error: Exception | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def embed(self, query: str) -> list[float]:
        # Embedding nie może trzymać połączenia z puli.
        assert self.pool.open == 0
        error = self.embed_error(query)
        if error is not None:
            raise error
        return [1.0]

    async def retrieve(
        self, conn: object, query: str, **kwargs: Any
    ) -> list[RetrievedChunk]:
        self.calls.append({"query": query, **kwargs})
        if kwargs["method"] != "bm25":
            if self.retrieve_error is not None:
                raise self.retrieve_error
            # Gotowy wektor, policzony przed otwarciem połączenia.
            assert await kwargs["embed_query_fn"](query) == [1.0]
        return self.hits

    async def run(self, **overrides: Any) -> RetrievalOutcome:
        values: dict[str, Any] = {
            "method": "hybrid",
            "chunk_set_id": BASE_SET,
            "extra_chunk_set_ids": ["synthetic@v1"],
            "k": 8,
            "embed_query_fn": self.embed,
            "embedding_config_id": "bge-m3@1024",
            "embedding_timeout_s": 1.0,
        }
        return await retrieve_with_fallback(
            self.pool.connection, "query", **(values | overrides)
        )


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> FakeBackend:
    fake = FakeBackend()

    async def resolve(conn: object, chunk_set_id: str, **_: Any) -> list[str]:
        return [chunk_set_id, "synthetic@v1"]

    monkeypatch.setattr("app.retrieval.retrieve", fake.retrieve)
    for module in ("app.answering.nodes", "app.auditing.graph"):
        monkeypatch.setattr(f"{module}.resolve_active_chunk_set_ids", resolve)
        monkeypatch.setattr(f"{module}.make_query_embedder", lambda _: fake.embed)
    return fake


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql://unused",
        "chunk_set_id": BASE_SET,
        "synthetic_chunk_set_id": "synthetic@v1",
        "retrieval_method": "hybrid",
        "embedding_model": "bge-m3",
        "embedding_dimensions": 1024,
        "embedding_timeout_s": 1.0,
        "audit_claim_concurrency": 1,
        "audit_max_claims": 12,
        "chat_timeout_s": 5,
        "openai_api_key": None,
        "langfuse_public_key": None,
        "langfuse_secret_key": None,
    }
    return Settings(**(values | overrides))


def _unavailable(_: str) -> Exception:
    return EmbeddingUnavailableError("serwer embeddingów nie odpowiada")


class _TraceRecorder(BaseCallbackHandler):
    """Metadane kroków śladu o nazwie `retrieval_method`."""

    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []

    def on_chain_start(self, serialized: Any, inputs: Any, **kwargs: Any) -> None:
        if kwargs.get("name") == "retrieval_method":
            self.steps.append(dict(kwargs.get("metadata") or {}))


# --- retrieve_with_fallback ---------------------------------------------------


async def test_uses_configured_method_when_embeddings_work(
    backend: FakeBackend,
) -> None:
    outcome = await backend.run()

    assert (outcome.method_configured, outcome.method_used) == ("hybrid", "hybrid")
    assert outcome.fallback_reason is None
    assert [call["method"] for call in backend.calls] == ["hybrid"]


async def test_unavailable_embeddings_fall_back_to_bm25(backend: FakeBackend) -> None:
    backend.embed_error = _unavailable

    outcome = await backend.run(method="vector")

    assert (outcome.method_configured, outcome.method_used) == ("vector", "bm25")
    assert outcome.fallback_reason == "embeddings_unavailable"
    assert [call["method"] for call in backend.calls] == ["bm25"]
    assert backend.calls[0]["extra_chunk_set_ids"] == ["synthetic@v1"]
    assert backend.calls[0]["k"] == 8


async def test_missing_vectors_fall_back_to_bm25(backend: FakeBackend) -> None:
    backend.retrieve_error = EmbeddingUnavailableError("brak aktualnych wektorów")

    outcome = await backend.run()

    assert outcome.method_used == "bm25"
    assert [call["method"] for call in backend.calls] == ["hybrid", "bm25"]


async def test_slow_embedding_is_cut_off_and_falls_back(backend: FakeBackend) -> None:
    async def slow(_: str) -> list[float]:
        await asyncio.sleep(5)
        return [1.0]

    outcome = await backend.run(embed_query_fn=slow, embedding_timeout_s=0.01)

    assert outcome.fallback_reason == "embeddings_unavailable"
    assert [call["method"] for call in backend.calls] == ["bm25"]


async def test_other_errors_are_not_caught(backend: FakeBackend) -> None:
    backend.embed_error = lambda _: RuntimeError("błąd programu")
    with pytest.raises(RuntimeError, match="błąd programu"):
        await backend.run()
    assert backend.calls == []

    backend.embed_error = lambda _: None
    backend.retrieve_error = ValueError("błąd SQL")
    with pytest.raises(ValueError, match="błąd SQL"):
        await backend.run()
    assert [call["method"] for call in backend.calls] == ["hybrid"]


async def test_bm25_does_not_call_the_embedder(backend: FakeBackend) -> None:
    backend.embed_error = lambda _: AssertionError("BM25 nie liczy embeddingu")

    outcome = await backend.run(method="bm25")

    assert (outcome.method_used, outcome.fallback_reason) == ("bm25", None)


# --- graf odpowiedzi ------------------------------------------------------------


@pytest.mark.parametrize("method", ["bm25", "vector", "hybrid"])
async def test_answer_graph_uses_method_from_settings(
    backend: FakeBackend, method: str
) -> None:
    settings = _settings(retrieval_method=method, embedding_model="inny-model")
    graph = build_answer_graph(
        chat_model=ScriptedChatModel(script=Script()),
        pool=cast(AsyncPool, backend.pool),
        settings=settings,
    )
    recorder = _TraceRecorder()

    final = await graph.ainvoke(
        initial_state("question", settings), {"callbacks": [recorder]}
    )

    expected = {
        "method_configured": method,
        "method_used": method,
        "fallback_reason": None,
    }
    assert final["retrieval"] == RetrievalInfo.model_validate(expected)
    assert [call["method"] for call in backend.calls] == [method]
    if method != "bm25":
        assert backend.calls[0]["embedding_config_id"] == "inny-model@1024"
    assert len(recorder.steps) == 1
    assert expected.items() <= recorder.steps[0].items()


async def test_answer_graph_records_fallback_in_state_and_trace(
    backend: FakeBackend,
) -> None:
    backend.embed_error = _unavailable
    settings = _settings()
    graph = build_answer_graph(
        chat_model=ScriptedChatModel(script=Script()),
        pool=cast(AsyncPool, backend.pool),
        settings=settings,
    )
    recorder = _TraceRecorder()

    final = await graph.ainvoke(
        initial_state("question", settings), {"callbacks": [recorder]}
    )

    expected = {
        "method_configured": "hybrid",
        "method_used": "bm25",
        "fallback_reason": "embeddings_unavailable",
    }
    assert final["retrieval"] == RetrievalInfo.model_validate(expected)
    assert expected.items() <= recorder.steps[0].items()


async def test_missing_embedding_url_falls_back_with_real_embedder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeBackend()

    async def resolve(conn: object, chunk_set_id: str, **_: Any) -> list[str]:
        return [chunk_set_id]

    monkeypatch.setattr("app.retrieval.retrieve", fake.retrieve)
    monkeypatch.setattr("app.auditing.graph.resolve_active_chunk_set_ids", resolve)
    retrieve_fn = make_pool_retriever(
        cast(AsyncPool, fake.pool), _settings(embedding_base_url=None)
    )

    _, outcome = await retrieve_fn("query", BASE_SET, False, 5)

    assert (outcome.method_used, outcome.fallback_reason) == (
        "bm25",
        "embeddings_unavailable",
    )


# --- graf audytu ----------------------------------------------------------------


def _audit_script(count: int) -> AuditScript:
    return AuditScript(
        extract=ExtractOutput(
            case_context=_context(),
            claims=[
                ExtractedClaim(
                    claim_label=f"Claim {i}",
                    claim_text=f"Claim {i} text.",
                    source_excerpt=f"Claim {i} text.",
                    search_query=f"claim {i}",
                )
                for i in range(1, count + 1)
            ],
        )
    )


@pytest.mark.parametrize(
    ("failing", "used", "fallback_claims"),
    [
        (set(), "hybrid", 0),
        ({"claim 2"}, "mixed", 1),
        ({"claim 1", "claim 3"}, "mixed", 2),
        ({"claim 1", "claim 2", "claim 3"}, "bm25", 3),
    ],
)
async def test_audit_graph_counts_claims_that_fell_back(
    backend: FakeBackend, failing: set[str], used: str, fallback_claims: int
) -> None:
    backend.embed_error = lambda query: (
        _unavailable(query) if query in failing else None
    )
    settings = _settings()
    graph = build_audit_graph(
        chat_model=FakeAuditChatModel(script=_audit_script(3)),
        settings=settings,
        pool=cast(AsyncPool, backend.pool),
    )
    recorder = _TraceRecorder()

    final = await graph.ainvoke(
        initial_audit_state(
            case_description="Case",
            resolution_note="Claim 1 text. Claim 2 text. Claim 3 text.",
            settings=settings,
        ),
        {"callbacks": [recorder]},
    )

    expected = {
        "method_configured": "hybrid",
        "method_used": used,
        "fallback_reason": "embeddings_unavailable" if fallback_claims else None,
    }
    assert final["retrieval"] == RetrievalInfo.model_validate(expected)
    assert final["retrieval_fallback_claims"] == fallback_claims
    assert len(recorder.steps) == 1
    with_count = {**expected, "retrieval_fallback_claims": fallback_claims}
    assert with_count.items() <= recorder.steps[0].items()


async def test_audit_graph_does_not_catch_other_errors(backend: FakeBackend) -> None:
    backend.embed_error = lambda _: RuntimeError("błąd programu")
    settings = _settings()
    graph = build_audit_graph(
        chat_model=FakeAuditChatModel(script=_audit_script(1)),
        settings=settings,
        pool=cast(AsyncPool, backend.pool),
    )

    with pytest.raises(RuntimeError, match="błąd programu"):
        await graph.ainvoke(
            initial_audit_state(
                case_description="Case",
                resolution_note="Claim 1 text.",
                settings=settings,
            )
        )


def test_summary_without_claims_keeps_configured_method() -> None:
    info, fallback_claims = summarize_retrieval("hybrid", [])

    assert (info.method_used, info.fallback_reason, fallback_claims) == (
        "hybrid",
        None,
        0,
    )


# --- odczyt z zapisanego config -------------------------------------------------


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({}, ("bm25", "bm25", None)),
        (
            {"retrieval_method": "hybrid", "retrieval_method_used": "hybrid"},
            ("hybrid", "hybrid", None),
        ),
        (
            {"retrieval_method": "hybrid", "retrieval_method_used": "bm25"},
            ("hybrid", "bm25", "embeddings_unavailable"),
        ),
        (
            {
                "retrieval_method": "hybrid",
                "retrieval_method_used": "mixed",
                "retrieval_fallback_claims": 2,
            },
            ("hybrid", "mixed", "embeddings_unavailable"),
        ),
        ({"retrieval_method": "hybrid"}, None),
    ],
)
def test_retrieval_info_from_saved_config(
    config: dict[str, Any], expected: tuple[str, str, str | None] | None
) -> None:
    info = RetrievalInfo.from_config(config)

    actual = (
        None
        if info is None
        else (info.method_configured, info.method_used, info.fallback_reason)
    )
    assert actual == expected
