"""Testy runnera ewaluacji, kontraktu Langfuse 5.2.0 i trybu DB (Faza 3)."""

import asyncio
import inspect
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

import psycopg
import pytest
from langchain_core.callbacks import (
    CallbackManagerForLLMRun,
    UsageMetadataCallbackHandler,
)
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from langfuse import Evaluation, Langfuse
from langfuse.api.commons.errors import NotFoundError
from langfuse.experiment import ExperimentItemResult, ExperimentResult
from psycopg import AsyncConnection

from app.answering.model import JudgeModelInfo
from app.answering.schemas import (
    ClaimVerdict,
    ConflictCheckOutput,
    ConflictComparisonOutput,
    ConflictingResult,
    DraftClaim,
    DraftOutput,
    VerifyOutput,
)
from app.db import AsyncPool, create_pool
from app.evals.dataset import DatasetMetadata, EvalItem, LoadedDataset
from app.evals.judge import (
    CitationJudgeOutput,
    CitationJudgeVerdict,
    ReferenceAgreementOutput,
)
from app.evals.langfuse_eval import (
    RUN_EXPERIMENT_ASYNC_KWARGS,
    dataset_item_id,
    ensure_and_sync_dataset,
    run_langfuse_experiment,
)
from app.evals.metrics import EvalItemExecution
from app.evals.report import render_markdown_report
from app.evals.runner import (
    LangfuseNotConfiguredError,
    _extract_token_usage,
    run_abstention_eval,
)
from app.retrieval import ChunkSetReproInfo, RetrievedChunk, get_chunk_set_repro_info
from app.settings import Settings
from tests.answering.fakes import Script, ScriptedChatModel
from tests.evals.fakes import DelayedResponse, FakeJudgeChatModel
from tests.techqa.helpers import CHUNK_SET_ID, REVISION, SNAPSHOT_ID


class _UnusedPool:
    """Atrapa puli dla testów jednostkowych, gdy `retrieve` jest zamockowane."""

    def connection(self, **kwargs: Any) -> Any:
        del kwargs
        raise AssertionError("nie oczekiwano połączenia z bazą")


class _AsyncContextStub:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *args: object) -> None:
        return None


class _DummyPool:
    """Pula atrapa zwracająca puste połączenie (używana z monkeypatch `retrieve`)."""

    def connection(self, **kwargs: Any) -> _AsyncContextStub:
        del kwargs
        return _AsyncContextStub()


class _SlowDraftChatModel(BaseChatModel):
    """Model czatu, który zawiesza się na `delay_s` przy `draft` (test deadline)."""

    delay_s: float = 0.2
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "slow-fake"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise AssertionError("tylko with_structured_output")

    def with_structured_output(
        self, schema: Any, *, strict: bool | None = None, **kwargs: Any
    ) -> Runnable[LanguageModelInput, Any]:
        del schema, strict, kwargs
        model = self

        def sync_fn(messages: LanguageModelInput) -> Any:
            del messages
            raise AssertionError("oczekiwano ainvoke")

        async def async_fn(messages: LanguageModelInput) -> Any:
            del messages
            model.calls += 1
            await asyncio.sleep(model.delay_s)
            return DraftOutput(claims=[])

        return RunnableLambda(sync_fn, afunc=async_fn)


@dataclass
class _FakeDatasetItem:
    id: str
    input: Any
    expected_output: Any
    metadata: dict[str, Any] | None


@dataclass
class _FakeDataset:
    name: str
    items: list[_FakeDatasetItem]


class _FakeLangfuseClient:
    """Lekka atrapa klienta Langfuse 5.2.0 zgodna z wywołaniami `langfuse_eval.py`."""

    def __init__(
        self, *, pre_existing_items: list[_FakeDatasetItem] | None = None
    ) -> None:
        self.datasets: dict[str, dict[str, _FakeDatasetItem]] = {}
        if pre_existing_items is not None:
            self.datasets["knowledgeops/abstention-eval"] = {
                item.id: item for item in pre_existing_items
            }
        self.created_datasets: list[str] = []
        self.synced_item_ids: list[str] = []
        self.experiment_calls: list[dict[str, Any]] = []
        self.item_evaluations: list[list[Evaluation]] = []
        self.run_evaluations: list[Evaluation] = []
        self.flushed = False

    def get_dataset(self, name: str, **kwargs: Any) -> _FakeDataset:
        del kwargs
        if name not in self.datasets:
            raise NotFoundError(body={"message": "not found"})
        return _FakeDataset(name=name, items=list(self.datasets[name].values()))

    def create_dataset(
        self, *, name: str, description: str | None = None, metadata: Any = None
    ) -> None:
        del description, metadata
        self.created_datasets.append(name)
        self.datasets.setdefault(name, {})

    def create_dataset_item(
        self,
        *,
        dataset_name: str,
        id: str | None = None,
        input: Any = None,
        expected_output: Any = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> _FakeDatasetItem:
        del kwargs
        assert id is not None
        self.synced_item_ids.append(id)
        item = _FakeDatasetItem(
            id=id, input=input, expected_output=expected_output, metadata=metadata
        )
        self.datasets.setdefault(dataset_name, {})[id] = item
        return item

    async def _run_experiment_async(
        self,
        *,
        name: str,
        run_name: str,
        description: str | None,
        data: list[Any],
        task: Any,
        evaluators: list[Any],
        composite_evaluator: Any,
        run_evaluators: list[Any],
        max_concurrency: int,
        metadata: dict[str, Any] | None = None,
    ) -> ExperimentResult:
        self.experiment_calls.append(
            {
                "name": name,
                "run_name": run_name,
                "description": description,
                "data_ids": [item.id for item in data],
                "composite_evaluator": composite_evaluator,
                "max_concurrency": max_concurrency,
                "metadata": metadata,
            }
        )
        item_results: list[ExperimentItemResult] = []
        for ds_item in data:
            output = await task(item=ds_item)
            evals: list[Evaluation] = []
            for evaluator in evaluators:
                ev = evaluator(
                    input=ds_item.input,
                    output=output,
                    expected_output=ds_item.expected_output,
                    metadata=ds_item.metadata,
                )
                if inspect.isawaitable(ev):
                    ev = await ev
                if isinstance(ev, list):
                    evals.extend(ev)
                else:
                    evals.append(ev)
            self.item_evaluations.append(evals)
            item_results.append(
                ExperimentItemResult(
                    item=cast(Any, ds_item),
                    output=output,
                    evaluations=evals,
                    trace_id=f"trace-{ds_item.id}",
                    experiment_id="exp-test-42",
                )
            )

        run_evals: list[Evaluation] = []
        for run_ev in run_evaluators:
            res = run_ev(item_results=item_results)
            if inspect.isawaitable(res):
                res = await res
            if isinstance(res, list):
                run_evals.extend(res)
            else:
                run_evals.append(res)
        self.run_evaluations = run_evals

        return ExperimentResult(
            name=name,
            run_name=run_name,
            description=description,
            item_results=item_results,
            run_evaluations=run_evals,
            experiment_id="exp-test-42",
            experiment_url="https://cloud.langfuse.com/experiments/exp-test-42",
        )


def _make_settings(
    monkeypatch: pytest.MonkeyPatch, *, deadline_s: float = 5.0
) -> Settings:
    for var in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    return Settings(
        database_url="postgresql://x/y",
        chunk_set_id="techqa@rev/sections-v1",
        chat_model="gpt-5-mini",
        chat_timeout_s=5.0,
        answer_deadline_s=deadline_s,
        retrieval_method="bm25",
    )


def _sample_repro() -> ChunkSetReproInfo:
    return ChunkSetReproInfo(
        snapshot_id="techqa@rev",
        revision="rev1234567",
        chunk_set_id="techqa@rev/sections-v1",
        variant="sections-v1",
        config_sha256="a" * 64,
        state_sha256="b" * 64,
    )


def _sample_dataset(items: Sequence[EvalItem]) -> LoadedDataset:
    return LoadedDataset(
        metadata=DatasetMetadata(
            schema_version=1,
            snapshot_id="techqa@rev",
            train_json_sha256="c" * 64,
            split_seed=20261125,
            dev_ratio=0.3,
            excluded_conflict_ids=[],
            total_labeled=len(items),
            ambiguous_count=0,
            active_count=len(items),
        ),
        items=list(items),
    )


def _sample_items() -> list[EvalItem]:
    return [
        EvalItem(
            question_id="Q1",
            split="dev",
            original_is_impossible=False,
            canonical_doc_id="doc_1",
            verified_label="answerable_in_corpus",
            question="How to restart service?",
            answer="Run systemctl restart.",
            doc_ids=["doc_1"],
        ),
        EvalItem(
            question_id="Q2",
            split="dev",
            original_is_impossible=True,
            canonical_doc_id=None,
            verified_label="verified_unanswerable",
            question="What is the enterprise pricing?",
            answer="",
            doc_ids=[],
        ),
    ]


def test_langfuse_run_experiment_async_signature_contract() -> None:
    """Kontrakt sygnatury: argumenty z `langfuse_eval.py` istnieją w SDK 5.2.0."""
    sig = inspect.signature(Langfuse._run_experiment_async)
    for kwarg in RUN_EXPERIMENT_ASYNC_KWARGS:
        assert kwarg in sig.parameters, f"brak parametru {kwarg!r} w Langfuse SDK"


@pytest.mark.anyio
async def test_missing_langfuse_keys_fails_fast_before_any_llm_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _make_settings(monkeypatch)
    chat_script = Script()
    chat_model = ScriptedChatModel(script=chat_script)
    judge_model = FakeJudgeChatModel()

    with pytest.raises(LangfuseNotConfiguredError, match="--no-langfuse"):
        await run_abstention_eval(
            dataset=_sample_dataset(_sample_items()),
            settings=settings,
            pool=cast(AsyncPool, _UnusedPool()),
            split="dev",
            use_langfuse=True,
            chat_model=chat_model,
            judge_model=judge_model,
            repro_info=_sample_repro(),
        )

    assert chat_script.calls == []
    assert judge_model.calls == []


@pytest.mark.anyio
async def test_timeout_marks_item_failed_and_excludes_from_denominators(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _make_settings(monkeypatch, deadline_s=0.05)

    async def _fake_search(
        conn: Any,
        query: str,
        *,
        chunk_set_id: str,
        k: int,
        **_: Any,
    ) -> list[RetrievedChunk]:
        del conn, query, chunk_set_id, k
        return [
            RetrievedChunk(
                rank=1,
                score=1.0,
                chunk_id="c1",
                doc_id="doc_1",
                title="Doc 1",
                headings=[],
                text="Run systemctl restart to recover.",
            )
        ]

    monkeypatch.setattr("app.retrieval.retrieve", _fake_search)

    slow_model = _SlowDraftChatModel(delay_s=0.25)
    judge_model = FakeJudgeChatModel()

    artifact = await run_abstention_eval(
        dataset=_sample_dataset(_sample_items()[:1]),
        settings=settings,
        pool=cast(AsyncPool, _DummyPool()),
        split="dev",
        use_langfuse=False,
        chat_model=slow_model,
        judge_model=judge_model,
        repro_info=_sample_repro(),
    )

    assert len(artifact.items) == 1
    item = artifact.items[0]
    assert item.outcome == "failed"
    assert item.error is not None and "TimeoutError" in item.error
    assert artifact.summary.n_total == 1
    assert artifact.summary.n_failed == 1
    assert artifact.summary.n_evaluated == 0
    assert artifact.summary.false_refusal_rate is None
    assert artifact.summary.latency_p50_ms is None
    assert artifact.summary.latency_p95_ms is None
    assert judge_model.calls == []


@pytest.mark.anyio
async def test_local_and_langfuse_modes_produce_identical_metrics_and_filter_split(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _make_settings(monkeypatch)
    chunk_text = "Run systemctl restart to recover the service."

    async def _fake_search(
        conn: Any,
        query: str,
        *,
        chunk_set_id: str,
        k: int,
        **_: Any,
    ) -> list[RetrievedChunk]:
        del conn, chunk_set_id, k
        if "restart" in query.lower():
            return [
                RetrievedChunk(
                    rank=1,
                    score=2.5,
                    chunk_id="c1",
                    doc_id="doc_1",
                    title="Doc 1",
                    headings=["Ops"],
                    text=chunk_text,
                )
            ]
        return []

    monkeypatch.setattr("app.retrieval.retrieve", _fake_search)
    flushed_calls: list[bool] = []
    monkeypatch.setattr(
        "app.evals.langfuse_eval.flush_traces", lambda: flushed_calls.append(True)
    )
    monkeypatch.setattr("app.evals.runner.make_trace_handler", lambda _s: None)

    def _make_models() -> tuple[ScriptedChatModel, FakeJudgeChatModel]:
        script = Script(
            drafts=[
                DraftOutput(
                    claims=[
                        DraftClaim(
                            text="Restart with systemctl.",
                            code=None,
                            chunk_id="c1",
                            quote="Run systemctl restart",
                        )
                    ]
                )
            ],
            verifies=[
                VerifyOutput(
                    verdicts=[
                        ClaimVerdict(
                            claim_index=0,
                            reasoning="Directly stated.",
                            verdict="supported",
                        )
                    ]
                )
            ],
        )
        judge = FakeJudgeChatModel(
            responses=[
                DelayedResponse(
                    delay_s=0.0,
                    value=CitationJudgeOutput(
                        verdicts=[
                            CitationJudgeVerdict(
                                claim_index=0,
                                reasoning="Supported by quote.",
                                verdict="supported",
                            )
                        ]
                    ),
                ),
                ReferenceAgreementOutput(
                    reasoning="Matches reference.", verdict="full"
                ),
            ]
        )
        return ScriptedChatModel(script=script), judge

    items = _sample_items()
    judge_info = JudgeModelInfo(
        model="gpt-5-judge", reasoning_effort="low", is_fallback_to_chat_model=False
    )

    chat_local, judge_local = _make_models()
    local_artifact = await run_abstention_eval(
        dataset=_sample_dataset(items),
        settings=settings,
        pool=cast(AsyncPool, _DummyPool()),
        split="dev",
        concurrency=1,
        use_langfuse=False,
        chat_model=chat_local,
        judge_model=judge_local,
        judge_model_info=judge_info,
        repro_info=_sample_repro(),
    )

    assert local_artifact.langfuse_run_id is None
    assert local_artifact.langfuse_run_url is None

    # Pre-existing item z innego splitu ("test") nie może trafić do `data` eksperymentu.
    fake_lf = _FakeLangfuseClient(
        pre_existing_items=[
            _FakeDatasetItem(
                id="abstention_test_Q999",
                input={
                    "question_id": "Q999",
                    "question": "Other split",
                    "split": "test",
                },
                expected_output={},
                metadata={"split": "test"},
            )
        ]
    )
    chat_lf, judge_lf = _make_models()
    lf_artifact = await run_abstention_eval(
        dataset=_sample_dataset(items),
        settings=settings,
        pool=cast(AsyncPool, _DummyPool()),
        split="dev",
        concurrency=1,
        use_langfuse=True,
        chat_model=chat_lf,
        judge_model=judge_lf,
        judge_model_info=judge_info,
        langfuse_client=cast(Langfuse, fake_lf),
        repro_info=_sample_repro(),
    )

    assert lf_artifact.langfuse_run_id == "exp-test-42"
    assert (
        lf_artifact.langfuse_run_url
        == "https://cloud.langfuse.com/experiments/exp-test-42"
    )
    assert flushed_calls == [True]
    assert len(fake_lf.experiment_calls) == 1
    assert fake_lf.experiment_calls[0]["data_ids"] == [
        dataset_item_id(items[0]),
        dataset_item_id(items[1]),
    ]
    assert "abstention_test_Q999" not in fake_lf.experiment_calls[0]["data_ids"]

    # Porównanie metryk jakości (bez zmiennych latency_p50_ms / latency_p95_ms).
    for field_name in (
        "n_total",
        "n_evaluated",
        "n_failed",
        "n_answered",
        "n_abstained",
        "n_unanswerable_eval",
        "abstention_accuracy",
        "n_answerable_eval",
        "false_refusal_rate",
        "citation_invariants_pass_rate",
        "citation_support_claim_rate",
        "citation_support_answer_rate",
        "reference_agreement_counts",
        "reference_agreement_mean",
        "abstention_reasons",
        "n_judge_failed",
    ):
        assert getattr(lf_artifact.summary, field_name) == getattr(
            local_artifact.summary, field_name
        ), f"rozbieżność dla {field_name}"

    assert lf_artifact.summary.abstention_accuracy == 1.0
    assert lf_artifact.summary.false_refusal_rate == 0.0
    assert lf_artifact.summary.citation_invariants_pass_rate == 1.0
    assert lf_artifact.summary.citation_support_claim_rate == 1.0
    assert lf_artifact.summary.reference_agreement_mean == 1.0

    run_eval_names = {ev.name for ev in fake_lf.run_evaluations}
    assert {
        "abstention_accuracy",
        "false_refusal_rate",
        "citation_invariants_pass_rate",
        "citation_support_claim_rate",
        "reference_agreement_avg",
        "latency_p95_ms",
        "failed_count",
    }.issubset(run_eval_names)


def test_ensure_and_sync_dataset_raises_when_items_missing_after_sync() -> None:
    class _PartialSyncClient(_FakeLangfuseClient):
        def get_dataset(self, name: str, **kwargs: Any) -> _FakeDataset:
            ds = super().get_dataset(name, **kwargs)
            return _FakeDataset(name=ds.name, items=ds.items[:1])

    client = _PartialSyncClient()
    items = _sample_items()

    with pytest.raises(RuntimeError, match="brakuje 1/2"):
        ensure_and_sync_dataset(
            cast(Langfuse, client),
            dataset_name="knowledgeops/abstention-eval",
            description="test",
            items=items,
        )


@pytest.mark.anyio
async def test_run_langfuse_experiment_marks_skipped_item_as_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.evals.langfuse_eval.flush_traces", lambda: None)

    class _DroppingClient(_FakeLangfuseClient):
        async def _run_experiment_async(
            self,
            *,
            data: list[Any],
            **kwargs: Any,
        ) -> ExperimentResult:
            return await super()._run_experiment_async(data=data[:1], **kwargs)

    client = _DroppingClient()
    items = _sample_items()

    async def _exec(item: EvalItem) -> EvalItemExecution:
        return EvalItemExecution(
            question_id=item.question_id,
            split=item.split,
            verified_label=item.verified_label,
            outcome="abstained",
            abstention_reason="no_hits",
            latency_ms=10.0,
        )

    output = await run_langfuse_experiment(
        client=cast(Langfuse, client),
        dataset_name="knowledgeops/abstention-eval",
        run_name="drop-test",
        description="test",
        items=items,
        execute_fn=_exec,
        concurrency=1,
        metadata={},
    )

    assert len(output.executions) == 2
    assert output.executions[0].outcome == "abstained"
    assert output.executions[1].question_id == "Q2"
    assert output.executions[1].outcome == "failed"
    assert output.executions[1].error is not None
    failed_eval = next(ev for ev in client.run_evaluations if ev.name == "failed_count")
    assert failed_eval.value == 1


def test_extract_token_usage_aggregates_models_or_returns_none() -> None:
    empty = UsageMetadataCallbackHandler()
    assert _extract_token_usage(empty) is None

    handler = UsageMetadataCallbackHandler()
    handler.usage_metadata = {
        "gpt-5-mini": {
            "input_tokens": 120,
            "output_tokens": 30,
            "total_tokens": 150,
        },
        "gpt-5-judge": {
            "input_tokens": 80,
            "output_tokens": 20,
            "total_tokens": 100,
        },
    }
    usage = _extract_token_usage(handler)
    assert usage is not None
    assert usage.input_tokens == 200
    assert usage.output_tokens == 50
    assert usage.total_tokens == 250


@pytest.mark.db
@pytest.mark.anyio
async def test_get_chunk_set_repro_info_reads_hashes_from_db(
    async_imported_conn: AsyncConnection,
) -> None:
    repro = await get_chunk_set_repro_info(async_imported_conn, CHUNK_SET_ID)

    assert repro.snapshot_id == SNAPSHOT_ID
    assert repro.revision == REVISION
    assert repro.chunk_set_id == CHUNK_SET_ID
    assert repro.variant == "sections-v1"
    assert len(repro.config_sha256) == 64
    assert repro.state_sha256 is not None and len(repro.state_sha256) == 64

    with pytest.raises(LookupError):
        await get_chunk_set_repro_info(async_imported_conn, "nieznany/zestaw")


@pytest.mark.db
@pytest.mark.anyio
async def test_runner_executes_against_mini_snapshot_on_selector_loop(
    imported_conn: psycopg.Connection,
    temp_database: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = imported_conn.execute(
        "SELECT id, doc_id, text FROM chunks"
        " WHERE chunk_set_id = %s ORDER BY id LIMIT 1",
        (CHUNK_SET_ID,),
    ).fetchone()
    assert row is not None
    chunk_id, doc_id, chunk_text = row
    words = [
        cleaned
        for token in chunk_text.split()
        if len(cleaned := token.strip(".,:;()[]\"'")) >= 5
    ]
    assert words
    query_term = " ".join(words[:3])
    quote = chunk_text[: min(40, len(chunk_text))].strip()

    for var in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    settings = Settings(
        database_url=temp_database,
        chunk_set_id=CHUNK_SET_ID,
        chat_model="gpt-5-mini",
        answer_k=20,
        answer_deadline_s=10.0,
    )

    items = [
        EvalItem(
            question_id="DB_Q_ANS",
            split="dev",
            original_is_impossible=False,
            canonical_doc_id=doc_id,
            verified_label="answerable_in_corpus",
            question=query_term,
            answer=quote,
            doc_ids=[doc_id],
        ),
        EvalItem(
            question_id="DB_Q_UNANS",
            split="dev",
            original_is_impossible=True,
            canonical_doc_id=None,
            verified_label="verified_unanswerable",
            question="zzzzzz_nonexistent_token_99999",
            answer="",
            doc_ids=[],
        ),
    ]
    dataset = LoadedDataset(
        metadata=DatasetMetadata(
            schema_version=1,
            snapshot_id=SNAPSHOT_ID,
            train_json_sha256="d" * 64,
            split_seed=20261125,
            dev_ratio=0.3,
            excluded_conflict_ids=[],
            total_labeled=2,
            ambiguous_count=0,
            active_count=2,
        ),
        items=items,
    )

    script = Script(
        drafts=[
            DraftOutput(
                claims=[
                    DraftClaim(
                        text="Zacytowana informacja z dokumentu.",
                        code=None,
                        chunk_id=chunk_id,
                        quote=quote,
                    )
                ]
            )
        ],
        verifies=[
            VerifyOutput(
                verdicts=[
                    ClaimVerdict(
                        claim_index=0,
                        reasoning="Fragment potwierdza tezę.",
                        verdict="supported",
                    )
                ]
            )
        ],
    )
    chat_model = ScriptedChatModel(script=script)
    judge_model = FakeJudgeChatModel(
        responses=[
            CitationJudgeOutput(
                verdicts=[
                    CitationJudgeVerdict(
                        claim_index=0,
                        reasoning="Cytat wspiera tezę.",
                        verdict="supported",
                    )
                ]
            ),
            ReferenceAgreementOutput(reasoning="Zgodne.", verdict="full"),
        ]
    )

    pool = create_pool(temp_database)
    async with pool:
        artifact = await run_abstention_eval(
            dataset=dataset,
            settings=settings,
            pool=pool,
            split="dev",
            concurrency=1,
            use_langfuse=False,
            chat_model=chat_model,
            judge_model=judge_model,
        )

    assert artifact.config.repro_info.snapshot_id == SNAPSHOT_ID
    assert artifact.config.repro_info.state_sha256 is not None
    assert artifact.summary.n_total == 2
    assert artifact.summary.n_evaluated == 2
    assert artifact.summary.n_failed == 0
    assert artifact.summary.abstention_accuracy == 1.0
    assert artifact.summary.false_refusal_rate == 0.0
    assert artifact.summary.citation_invariants_pass_rate == 1.0
    assert artifact.summary.citation_support_claim_rate == 1.0
    assert artifact.summary.reference_agreement_mean == 1.0
    assert artifact.items[1].abstention_reason == "no_hits"


@pytest.mark.anyio
async def test_runner_forces_include_synthetic_false_and_handles_conflicting_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _make_settings(monkeypatch)
    assert settings.include_synthetic is True

    captured_include_synthetic: list[bool] = []

    async def _spy_resolve(
        conn: Any,
        base_chunk_set_id: str,
        *,
        include_synthetic: bool,
        synthetic_chunk_set_id: str,
    ) -> list[str]:
        del conn, synthetic_chunk_set_id
        captured_include_synthetic.append(include_synthetic)
        return [base_chunk_set_id]

    async def _fake_search(
        conn: Any,
        query: str,
        *,
        chunk_set_id: str,
        k: int,
        **_: Any,
    ) -> list[RetrievedChunk]:
        del conn, query, chunk_set_id, k
        return [
            RetrievedChunk(
                rank=1,
                score=2.0,
                chunk_id="c1",
                doc_id="doc_1",
                title="Doc 1",
                headings=[],
                text="Set timeout to 30 seconds.",
                snapshot_id="techqa@rev",
            ),
            RetrievedChunk(
                rank=2,
                score=1.8,
                chunk_id="c2",
                doc_id="doc_2",
                title="Doc 2",
                headings=[],
                text="Set timeout to 120 seconds.",
                snapshot_id="techqa@rev",
            ),
        ]

    monkeypatch.setattr(
        "app.answering.nodes.resolve_active_chunk_set_ids", _spy_resolve
    )
    monkeypatch.setattr("app.retrieval.retrieve", _fake_search)

    script = Script(
        drafts=[
            DraftOutput(
                claims=[
                    DraftClaim(
                        text="Set timeout to 30s.",
                        code=None,
                        chunk_id="c1",
                        quote="Set timeout to 30 seconds.",
                    ),
                    DraftClaim(
                        text="Set timeout to 120s.",
                        code=None,
                        chunk_id="c2",
                        quote="Set timeout to 120 seconds.",
                    ),
                ]
            )
        ],
        verifies=[
            VerifyOutput(
                verdicts=[
                    ClaimVerdict(claim_index=0, reasoning="ok", verdict="supported"),
                    ClaimVerdict(claim_index=1, reasoning="ok", verdict="supported"),
                ]
            )
        ],
        conflicts=[
            ConflictCheckOutput(
                reasoning="Two docs disagree on timeout.",
                has_conflict=True,
                scope_relation="same_scope",
                side_a_claim_indices=[0],
                side_b_claim_indices=[1],
                conflicting_doc_ids=["doc_1", "doc_2"],
                summary="Timeout values differ.",
                comparison=ConflictComparisonOutput(
                    value_label="timeout",
                    side_a_value="30s",
                    side_b_value="120s",
                ),
                refine_hint=None,
            )
        ],
    )
    judge_model = FakeJudgeChatModel()

    artifact = await run_abstention_eval(
        dataset=_sample_dataset(_sample_items()[:1]),
        settings=settings,
        pool=cast(AsyncPool, _DummyPool()),
        split="dev",
        concurrency=1,
        use_langfuse=False,
        chat_model=ScriptedChatModel(script=script),
        judge_model=judge_model,
        repro_info=_sample_repro(),
    )

    assert captured_include_synthetic == [False]
    assert len(artifact.items) == 1
    assert artifact.items[0].outcome == "conflicting"
    assert isinstance(artifact.items[0].answer, ConflictingResult)
    assert artifact.summary.n_total == 1
    assert artifact.summary.n_evaluated == 1
    assert artifact.summary.n_failed == 0
    assert judge_model.calls == []


@pytest.mark.anyio
async def test_hybrid_run_without_embeddings_records_the_bm25_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EMBEDDING_BASE_URL", raising=False)
    settings = _make_settings(monkeypatch).model_copy(
        update={"retrieval_method": "hybrid", "embedding_base_url": None}
    )
    methods: list[str] = []

    async def _fake_search(conn: Any, query: str, **kwargs: Any) -> list[Any]:
        del conn, query
        methods.append(kwargs["method"])
        return []

    monkeypatch.setattr("app.retrieval.retrieve", _fake_search)

    artifact = await run_abstention_eval(
        dataset=_sample_dataset(_sample_items()[:1]),
        settings=settings,
        pool=cast(AsyncPool, _DummyPool()),
        split="dev",
        use_langfuse=False,
        chat_model=ScriptedChatModel(script=Script()),
        judge_model=FakeJudgeChatModel(),
        repro_info=_sample_repro(),
    )

    assert methods == ["bm25"]
    assert artifact.config.retrieval_method == "hybrid"
    assert artifact.config.embedding_config_id == "bge-m3@1024"
    retrieval = artifact.items[0].retrieval
    assert retrieval is not None
    assert (retrieval.method_used, retrieval.fallback_reason) == (
        "bm25",
        "embeddings_unavailable",
    )
    report = render_markdown_report(artifact)
    assert "spadek do BM25: `1` z `1`" in report
    assert "**Spadek do BM25**" in report
