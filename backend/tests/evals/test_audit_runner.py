"""Runner ewaluacji audytu z atrapą modelu i wyszukiwania (dane wymyślone)."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

import pytest
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from langfuse import Langfuse
from pydantic import Field, SecretStr

from app import cli
from app.auditing.schemas import (
    CaseContext,
    ClaimVerdictOutput,
    ExtractedClaim,
    ExtractOutput,
)
from app.embeddings import EmbeddingUnavailableError
from app.evals.audit_dataset import (
    AuditDatasetFile,
    AuditEvalItem,
    AuditExpectedClaim,
    LoadedAuditDataset,
    audit_dataset_sha256,
)
from app.evals.audit_runner import (
    AuditGateError,
    AuditPreflightError,
    AuditRunArtifact,
    AuditScope,
    build_audit_run_config,
    confirm_audit_eval_run,
    run_audit_eval,
    write_audit_run,
)
from app.evals.dataset import Split
from app.retrieval import ChunkSetReproInfo, RetrievedChunk
from app.settings import Settings
from tests.evals.test_runner import _FakeLangfuseClient

pytestmark = pytest.mark.anyio

SNAPSHOT_ID = "techqa@rev"
CHUNK_SET_ID = "techqa@rev/sections-v1"
FIRST = "Replace the bulb."
SECOND = "Paint the lamp green."
NOTE = f"{FIRST} {SECOND}"
PASSAGE = "Replace the bulb when the lamp stays dark."


class FakeAuditModel(BaseChatModel):
    """Zawsze dwie tezy; błędy sterowane znacznikiem w opisie sprawy lub tezie."""

    preflight_error: Exception | None = None
    calls: list[str] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-audit-eval"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise AssertionError("oczekiwano with_structured_output")

    def with_structured_output(
        self, schema: Any, *, strict: bool | None = None, **kwargs: Any
    ) -> Runnable[LanguageModelInput, Any]:
        assert strict is True
        model = self

        async def respond(messages: LanguageModelInput) -> Any:
            assert isinstance(messages, Sequence)
            text = str(cast(BaseMessage, messages[-1]).content)
            model.calls.append(schema.__name__)
            if schema is ExtractOutput:
                if "BREAK-EXTRACT" in text:
                    raise RuntimeError("upstream 502")
                if "SLOW-AUDIT" in text:
                    await asyncio.sleep(5)
                # Opis sprawy nie trafia do weryfikacji, więc znacznik przechodzi
                # przez kontekst sprawy.
                markers = [m for m in ("BREAK-VERIFY", "SLOW-VERIFY") if m in text]
                return _extract_output(" ".join(markers))
            if schema is ClaimVerdictOutput:
                if "BREAK-VERIFY" in text and f"Claim: {SECOND}" in text:
                    raise RuntimeError("upstream 502")
                if "SLOW-VERIFY" in text:
                    await asyncio.sleep(5)
                return ClaimVerdictOutput(
                    reasoning="not covered",
                    verdict="insufficient",
                    scope_relation="unclear",
                    scope_note=None,
                    evidence_chunk_id=None,
                    evidence_quote=None,
                )
            if model.preflight_error is not None:
                raise model.preflight_error
            return {"ready": True}

        def unused(_: LanguageModelInput) -> Any:
            raise AssertionError("oczekiwano wywołania asynchronicznego")

        return RunnableLambda(unused, afunc=respond)


def _extract_output(markers: str = "") -> ExtractOutput:
    return ExtractOutput(
        case_context=CaseContext(
            problem=f"The lamp is dark. {markers}",
            environment=None,
            solution=None,
            constraints=[],
            missing_info=[],
        ),
        claims=[
            ExtractedClaim(
                claim_label=text,
                claim_text=text,
                source_excerpt=text,
                search_query=text,
            )
            for text in (FIRST, SECOND)
        ],
    )


class FakeSearch:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def retrieve(
        self, conn: object, query: str, **kwargs: Any
    ) -> list[RetrievedChunk]:
        self.calls.append({"query": query, **kwargs})
        return [
            RetrievedChunk(
                rank=1,
                score=1.0,
                chunk_id=f"{CHUNK_SET_ID}/doc-canonical/0",
                doc_id="doc-canonical",
                title="Lamp",
                headings=[],
                text=PASSAGE,
                snapshot_id=SNAPSHOT_ID,
            )
        ]


class FakeEmbedder:
    """Działa dla zapytania kontrolnego; `broken` psuje pozostałe zapytania."""

    def __init__(self, *, broken: bool = False, broken_probe: bool = False) -> None:
        self.queries: list[str] = []
        self.broken = broken
        self.broken_probe = broken_probe

    async def __call__(self, query: str) -> list[float]:
        self.queries.append(query)
        if self.broken_probe or (self.broken and query != "test"):
            raise EmbeddingUnavailableError("serwer embeddingów nie odpowiada")
        return [1.0]


@asynccontextmanager
async def _connect() -> AsyncIterator[Any]:
    yield object()


@pytest.fixture
def search(monkeypatch: pytest.MonkeyPatch) -> FakeSearch:
    for var in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    fake = FakeSearch()
    monkeypatch.setattr("app.retrieval.retrieve", fake.retrieve)
    monkeypatch.setattr("app.evals.audit_langfuse.flush_traces", lambda: None)
    return fake


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql://unused",
        "chunk_set_id": CHUNK_SET_ID,
        "retrieval_method": "hybrid",
        "chat_model": "fake-model",
        "chat_reasoning_effort": "low",
        "openai_base_url": None,
        "embedding_model": "bge-m3",
        "embedding_dimensions": 1024,
        "embedding_timeout_s": 1.0,
        "chat_timeout_s": 2.0,
        "audit_deadline_s": 10.0,
        "audit_claim_concurrency": 1,
        "audit_k": 8,
        "audit_max_claims": 12,
        "langfuse_public_key": None,
        "langfuse_secret_key": None,
    }
    return Settings(**(values | overrides))


def _repro(**overrides: Any) -> ChunkSetReproInfo:
    values: dict[str, Any] = {
        "snapshot_id": SNAPSHOT_ID,
        "revision": "rev",
        "chunk_set_id": CHUNK_SET_ID,
        "variant": "sections-v1",
        "config_sha256": "a" * 64,
        "state_sha256": "b" * 64,
    }
    return ChunkSetReproInfo(**(values | overrides))


def _item(item_id: str, marker: str = "") -> AuditEvalItem:
    return AuditEvalItem(
        id=item_id,
        source_question_id=f"Q-{item_id}",
        doc_ids=["doc-copy"],
        case_description=f"The lamp does not turn on. {marker}".strip(),
        resolution_note=NOTE,
        expected_note_verdict="insufficient",
        claims=[
            AuditExpectedClaim(
                id=f"{item_id}-{number}",
                excerpt=excerpt,
                expected_verdict="insufficient",
            )
            for number, excerpt in enumerate((FIRST, SECOND), 1)
        ],
    )


def _dataset(*items: AuditEvalItem, split: Split = "dev") -> LoadedAuditDataset:
    dataset = AuditDatasetFile(
        split=split,
        snapshot_id=SNAPSHOT_ID,
        label_origin="invented",
        approved_at="2026-11-28",
        items=list(items),
    )
    return LoadedAuditDataset(
        dataset=dataset, dataset_sha256=audit_dataset_sha256(dataset)
    )


async def _run(
    dataset: LoadedAuditDataset,
    *,
    model: FakeAuditModel | None = None,
    embedder: FakeEmbedder | None = None,
    settings: Settings | None = None,
    scope: AuditScope = "assigned-docs",
    **kwargs: Any,
) -> AuditRunArtifact:
    values: dict[str, Any] = {
        "searchable_docs": {"doc-copy": "doc-canonical"},
        "use_langfuse": False,
    }
    return await run_audit_eval(
        dataset=dataset,
        scope=scope,
        settings=settings or _settings(),
        repro_info=_repro(),
        chat_model=model or FakeAuditModel(),
        connect=_connect,
        embed_query_fn=embedder or FakeEmbedder(),
        **(values | kwargs),
    )


@pytest.mark.parametrize(
    ("scope", "doc_ids"),
    [("assigned-docs", ["doc-canonical"]), ("full-corpus", None)],
)
async def test_scope_sets_document_filter_without_synthetic_set(
    search: FakeSearch, scope: AuditScope, doc_ids: list[str] | None
) -> None:
    artifact = await _run(
        _dataset(_item("C1")),
        scope=scope,
        settings=_settings(include_synthetic=True),
    )

    assert len(search.calls) == 2
    for call in search.calls:
        assert call["doc_ids"] == doc_ids
        assert call["chunk_set_id"] == CHUNK_SET_ID
        assert list(call["extra_chunk_set_ids"]) == []
    case = artifact.cases[0]
    assert case.doc_ids == ["doc-copy"]
    assert case.search_doc_ids == doc_ids
    assert [hit.doc_id for call in case.retrieval_calls for hit in call.hits] == [
        "doc-canonical",
        "doc-canonical",
    ]
    assert artifact.valid
    assert artifact.invalid_reasons == []
    assert artifact.fallback_count == 0
    assert artifact.evaluation.metrics.claim_agreement.correct == 2
    assert artifact.evaluation.metrics.note_agreement.correct == 1


async def test_claim_error_is_scored_as_error_and_run_stays_valid(
    search: FakeSearch,
) -> None:
    artifact = await _run(_dataset(_item("C1", "BREAK-VERIFY"), _item("C2")))

    first = artifact.evaluation.cases[0]
    assert [claim.outcome for claim in first.claims] == ["insufficient", "error"]
    assert first.note_outcome == "error"
    assert artifact.cases[0].execution.claims[1].error is not None
    assert artifact.evaluation.metrics.errors.system_claims_with_error == 1
    assert artifact.evaluation.metrics.claim_agreement.total == 4
    assert artifact.valid


async def test_failed_and_timed_out_audits_keep_latency_and_denominator(
    search: FakeSearch,
) -> None:
    artifact = await _run(
        _dataset(_item("C1", "BREAK-EXTRACT"), _item("C2", "SLOW-AUDIT"), _item("C3")),
        settings=_settings(audit_deadline_s=0.5),
    )

    errors = [case.execution.error for case in artifact.cases]
    assert errors[0] == "RuntimeError: upstream 502"
    assert errors[1] is not None and "audit_deadline_s" in errors[1]
    assert errors[2] is None
    assert artifact.cases[1].execution.latency_ms >= 400
    metrics = artifact.evaluation.metrics
    assert metrics.errors.failed_audits == 2
    assert metrics.n_cases == 3
    assert metrics.claim_agreement.total == 6
    assert metrics.latency_median_ms is not None
    assert artifact.valid


async def test_bm25_fallback_invalidates_run_also_for_failed_audit(
    search: FakeSearch,
) -> None:
    # Audyt przekracza limit dopiero po wyszukiwaniu, więc stan grafu przepada.
    artifact = await _run(
        _dataset(_item("C1", "SLOW-VERIFY")),
        embedder=FakeEmbedder(broken=True),
        settings=_settings(audit_deadline_s=0.5),
    )

    assert artifact.cases[0].execution.error is not None
    assert artifact.fallback_count == 2
    assert not artifact.valid
    assert artifact.invalid_reasons == ["bm25_fallback"]
    assert [call["method"] for call in search.calls] == ["bm25", "bm25"]
    assert all(call["doc_ids"] == ["doc-canonical"] for call in search.calls)


@pytest.mark.parametrize("failure", ["model", "embeddings"])
async def test_failed_preflight_stops_before_any_audit(
    search: FakeSearch, failure: str
) -> None:
    model = FakeAuditModel(
        preflight_error=RuntimeError("401") if failure == "model" else None
    )
    saved: list[AuditRunArtifact] = []

    with pytest.raises(AuditPreflightError):
        await _run(
            _dataset(_item("C1")),
            model=model,
            embedder=FakeEmbedder(broken_probe=failure == "embeddings"),
            save_fn=saved.append,
        )

    assert model.calls == ["_PreflightOutput"]
    assert search.calls == []
    assert saved == []


async def test_assigned_document_without_chunks_stops_before_model(
    search: FakeSearch,
) -> None:
    model = FakeAuditModel()

    with pytest.raises(AuditPreflightError, match="C1: doc-copy"):
        await _run(_dataset(_item("C1")), model=model, searchable_docs={})

    assert model.calls == []


async def test_limit_runs_first_cases_and_marks_run_invalid(
    search: FakeSearch,
) -> None:
    model = FakeAuditModel()

    artifact = await _run(_dataset(_item("C1"), _item("C2")), model=model, limit=1)

    assert [case.execution.item_id for case in artifact.cases] == ["C1"]
    assert artifact.selected_item_ids == ["C1"]
    assert artifact.dataset_items_total == 2
    assert not artifact.valid
    assert artifact.invalid_reasons == ["limit"]
    assert model.calls.count("ExtractOutput") == 1


@pytest.mark.parametrize("limit", [None, 1])
async def test_test_split_is_rejected_before_any_model_call(
    search: FakeSearch, limit: int | None
) -> None:
    model = FakeAuditModel()
    embedder = FakeEmbedder()

    with pytest.raises(AuditGateError, match="progów"):
        await _run(
            _dataset(_item("C1"), split="test"),
            model=model,
            embedder=embedder,
            limit=limit,
        )

    assert model.calls == []
    assert embedder.queries == []
    assert search.calls == []


def test_cli_rejects_test_split_before_settings_and_model(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def forbidden(*_: Any, **__: Any) -> Any:
        raise AssertionError("przebieg testowy nie może dojść do tego miejsca")

    for name in ("Settings", "load_audit_dataset", "make_chat_model"):
        monkeypatch.setattr(cli, name, forbidden)

    code = cli.main(
        ["eval-audit", "--split", "test", "--scope", "assigned-docs", "--yes"]
    )

    assert code == 1
    assert "zamrożonych progów" in capsys.readouterr().err


async def test_run_is_saved_after_each_case_and_round_trips(
    search: FakeSearch, tmp_path: Path
) -> None:
    saved: list[AuditRunArtifact] = []

    artifact = await _run(_dataset(_item("C1"), _item("C2")), save_fn=saved.append)

    assert [len(entry.cases) for entry in saved] == [1, 2]
    assert saved[0].invalid_reasons == ["incomplete"]
    assert saved[1].valid
    path = write_audit_run(tmp_path, artifact)
    assert path.name.startswith("audit-dev-assigned-docs-")
    assert AuditRunArtifact.model_validate_json(path.read_text("utf-8")) == artifact
    assert list(tmp_path.iterdir()) == [path]


async def test_langfuse_experiment_runs_one_at_a_time_after_saving(
    search: FakeSearch,
) -> None:
    client = _FakeLangfuseClient()
    saved: list[tuple[int, int]] = []

    artifact = await _run(
        _dataset(_item("C1"), _item("C2")),
        use_langfuse=True,
        langfuse_client=cast(Langfuse, client),
        # Zapis przypadku poprzedza oceny, które Langfuse liczy dla jego wyniku.
        save_fn=lambda entry: saved.append(
            (len(entry.cases), len(client.item_evaluations))
        ),
    )

    assert saved == [(1, 0), (2, 1)]
    assert client.created_datasets == ["knowledgeops/audit-eval-dev"]
    assert client.synced_item_ids == ["audit_dev_C1", "audit_dev_C2"]
    assert client.experiment_calls[0]["max_concurrency"] == 1
    item_scores = {score.name: score.value for score in client.item_evaluations[0]}
    assert item_scores["claim_agreement"] == 1.0
    assert item_scores["note_correct"] == 1.0
    run_scores = {score.name: score.value for score in client.run_evaluations}
    assert run_scores["claim_agreement"] == 1.0
    assert run_scores["retrieval_fallback_count"] == 0
    assert run_scores["run_valid"] == 1
    assert artifact.langfuse is not None
    assert artifact.langfuse.experiment_id == "exp-test-42"
    assert artifact.valid


async def test_case_skipped_by_langfuse_makes_run_incomplete(
    search: FakeSearch,
) -> None:
    class _Dropping(_FakeLangfuseClient):
        async def _run_experiment_async(self, **kwargs: Any) -> Any:
            kwargs["data"] = kwargs["data"][:1]
            return await super()._run_experiment_async(**kwargs)

    artifact = await _run(
        _dataset(_item("C1"), _item("C2")),
        use_langfuse=True,
        langfuse_client=cast(Langfuse, _Dropping()),
    )

    assert [case.execution.item_id for case in artifact.cases] == ["C1"]
    assert artifact.invalid_reasons == ["incomplete"]


def test_config_hash_tracks_results_configuration_without_secrets() -> None:
    base = _settings(
        openai_base_url="https://user:hunter2@llm.example.test/v1?key=hunter2",
        openai_api_key=SecretStr("sk-hunter2"),
    )
    config = build_audit_run_config(base, _repro())

    assert config.chat_provider_host == "llm.example.test"
    assert "hunter2" not in config.model_dump_json()
    for changed in (
        {"audit_k": 4},
        {"chat_reasoning_effort": "high"},
        {"audit_deadline_s": 30.0},
        {"retrieval_method": "bm25"},
        {"embedding_model": "other"},
    ):
        other = build_audit_run_config(base.model_copy(update=changed), _repro())
        assert other.config_sha256() != config.config_sha256(), changed
    rebuilt = build_audit_run_config(base, _repro(state_sha256="c" * 64))
    assert rebuilt.config_sha256() != config.config_sha256()


async def test_config_hash_ignores_scope_and_dataset(search: FakeSearch) -> None:
    first = await _run(_dataset(_item("C1")))
    second = await _run(_dataset(_item("C2")), scope="full-corpus")

    assert first.dataset_sha256 != second.dataset_sha256
    assert first.config_sha256 == second.config_sha256


def test_confirmation_shows_call_estimate() -> None:
    printed: list[str] = []

    accepted = confirm_audit_eval_run(
        items=[_item("C1"), _item("C2")],
        split="dev",
        scope="assigned-docs",
        settings=_settings(),
        use_langfuse=False,
        input_fn=lambda _: "n",
        print_fn=printed.append,
    )

    assert not accepted
    assert "ok. 7 (od 3 do 27" in printed[0]
