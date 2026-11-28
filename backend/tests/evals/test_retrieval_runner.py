"""Runner porównania wyszukiwania ze sztucznym retrieverem i fake'ami Langfuse:
blokada testu, kontrole przed startem, decyzja, odtwarzalność i raport."""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest
from langfuse import Langfuse
from langfuse.api.core.api_error import ApiError
from psycopg import AsyncConnection

from app.cli import main
from app.embeddings import EmbeddingConfig, EmbeddingUnavailableError
from app.embeddings_index import Coverage
from app.evals import retrieval_langfuse
from app.evals.dataset import DatasetError, Split
from app.evals.retrieval_artifact import (
    RetrievalRunArtifact,
    compare_raw_runs,
    dev_run_evidence,
    load_retrieval_run,
    write_retrieval_raw_run,
)
from app.evals.retrieval_dataset import (
    CandidateMethod,
    LoadedRetrievalDataset,
    RetrievalDecision,
    RetrievalItem,
    apply_decision_rule,
    freeze_retrieval_decision,
    load_retrieval_dataset_with_metadata,
    retrieval_dataset_sha256,
    select_candidate_method,
)
from app.evals.retrieval_report import (
    EmbeddingBuildFacts,
    RepeatRun,
    render_retrieval_report,
)
from app.evals.retrieval_runner import (
    ALL_METHODS,
    RetrievalGateError,
    RetrievalPreflightError,
    VectorIndexState,
    _run_method,
    make_retrieve_fn,
    read_vector_index_state,
    run_retrieval_eval,
)
from app.evals.runner import LangfuseNotConfiguredError
from app.retrieval import (
    DEFAULT_RETRIEVAL_PARAMS,
    ChunkSetReproInfo,
    EmbedQueryFn,
    RetrievalMethod,
    RetrievalParams,
    RetrievedChunk,
)
from tests.embedding_helpers import (
    EMBEDDING_CONFIG_ID,
    build_fake_embeddings,
    fake_settings,
    fake_vector,
)
from tests.evals.test_retrieval_dataset import _label_sample, _Prepared, _read
from tests.evals.test_runner import _FakeLangfuseClient
from tests.techqa.helpers import CHUNK_SET_ID

# Pozycja fragmentu złotego dokumentu według metody; `None` to brak trafienia.
GOLD_POSITIONS: dict[str, int | None] = {
    "bm25": 9,
    "vector": 1,
    "hybrid": 2,
    "fts_and": None,
    "fts_or": 20,
}
CONFIG_SHA = EmbeddingConfig.from_settings(fake_settings()).config_sha256()
FULL_STATE = VectorIndexState(
    coverage=Coverage(total=40, current=40, missing=0),
    registered_config_sha256=CONFIG_SHA,
)


def _repro() -> ChunkSetReproInfo:
    return ChunkSetReproInfo(
        snapshot_id="techqa@deadbeef",
        revision="deadbeef",
        chunk_set_id="techqa@deadbeef/sections-v1",
        variant="sections-v1",
        config_sha256="a" * 64,
        state_sha256="b" * 64,
    )


class _Harness:
    """Zamrożony mini-zestaw oraz sztuczne wyszukiwanie i embeddingi."""

    def __init__(self, tmp_path: Path) -> None:
        self.prepared = _Prepared(tmp_path)
        report = self.prepared.prepare()
        template = _read(report.template_json_path)
        _label_sample(template)
        report.template_json_path.write_text(json.dumps(template), encoding="utf-8")
        self.prepared.freeze(report.template_json_path)
        self.runs_dir = tmp_path / "runs"
        self.gold = {
            item.question: item.gold_doc_id
            for split in ("dev", "test")
            for item in self.load(split).items
        }
        self.retrieved: list[tuple[str, str, int]] = []
        self.embedded: list[str] = []

    def load(self, split: Split) -> LoadedRetrievalDataset:
        return load_retrieval_dataset_with_metadata(
            self.prepared.frozen,
            self.prepared.techqa_dir,
            split=split,
            manifest=self.prepared.manifest,
        )

    async def embed(self, query: str) -> list[float]:
        self.embedded.append(query)
        return [float(len(query)), 1.0]

    async def retrieve(
        self,
        query: str,
        method: RetrievalMethod,
        k: int,
        embed_query_fn: EmbedQueryFn | None,
    ) -> list[RetrievedChunk]:
        self.retrieved.append((query, method, k))
        assert (embed_query_fn is not None) == (method in {"vector", "hybrid"})
        if embed_query_fn is not None:
            assert await embed_query_fn(query) == [float(len(query)), 1.0]
        position = GOLD_POSITIONS[method]
        if position is None:
            return []
        docs = [f"other_{index}" for index in range(1, 25)]
        docs.insert(position - 1, self.gold[query])
        return [
            RetrievedChunk(
                rank=rank,
                score=1 / rank,
                chunk_id=f"set/{doc}/0",
                doc_id=doc,
                title="t",
                headings=[],
                text="chunk text",
            )
            for rank, doc in enumerate(docs[:k], start=1)
        ]

    async def run(
        self, split: Split, *, state: VectorIndexState = FULL_STATE, **kwargs: Any
    ) -> RetrievalRunArtifact:
        arguments: dict[str, Any] = {
            "dataset": self.load(split),
            "settings": fake_settings(),
            "repro_info": _repro(),
            "retrieve_fn": self.retrieve,
            "embed_query_fn": self.embed,
            "vector_state_fn": lambda: state,
            "use_langfuse": False,
        }
        arguments.update(kwargs)
        return await run_retrieval_eval(**arguments)

    def freeze_decision(
        self, dev: RetrievalRunArtifact, threshold: float = 0.8
    ) -> RetrievalDecision:
        return freeze_retrieval_decision(
            self.prepared.frozen,
            evidence=dev_run_evidence(dev),
            threshold=threshold,
        )


@pytest.fixture
def harness(tmp_path: Path) -> _Harness:
    return _Harness(tmp_path)


@pytest.fixture(autouse=True)
def _no_langfuse_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)


class _RecordingLangfuse(_FakeLangfuseClient):
    def __init__(self) -> None:
        super().__init__()
        self.run_scores: dict[str, dict[str, float]] = {}

    async def _run_experiment_async(self, **kwargs: Any) -> Any:
        result = await super()._run_experiment_async(**kwargs)
        self.run_scores[kwargs["run_name"]] = {
            evaluation.name: cast(float, evaluation.value)
            for evaluation in self.run_evaluations
        }
        return result


@pytest.mark.anyio
async def test_dev_run_scores_all_methods_on_dev_questions_only(
    harness: _Harness,
) -> None:
    artifact = await harness.run("dev")
    dev = harness.load("dev")

    assert [m.method for m in artifact.result.methods] == list(ALL_METHODS)
    assert {k for _, _, k in harness.retrieved} == {100}
    dev_questions = {item.question for item in dev.items}
    assert {query for query, _, _ in harness.retrieved} == dev_questions
    # Jeden embedding na pytanie (wspólny dla vector i hybrid) po próbie wstępnej.
    assert harness.embedded[0] == "test"
    assert sorted(harness.embedded[1:]) == sorted(dev_questions)

    bm25 = artifact.result.method_result("bm25").metrics
    assert bm25.n == dev.metadata.active_count == dev.metadata.total_items - 1
    assert bm25.invalid_excluded == 1
    assert (bm25.recall_chunks[8], bm25.recall_chunks[10]) == (0.0, 1.0)
    assert artifact.result.method_result("vector").metrics.recall_chunks[1] == 1.0
    assert artifact.result.method_result("fts_and").metrics.recall_docs[20] == 0.0
    assert artifact.result.dataset.review_sample.model_dump() == {
        "n": 5,
        "valid": 3,
        "invalid": 1,
        "unclear": 1,
    }
    assert artifact.run.embedding_latency is not None
    assert set(artifact.run.retrieval_latency) == set(ALL_METHODS)
    raw = artifact.model_dump_json()
    assert "Question about" not in raw
    assert "chunk text" not in raw


@pytest.mark.anyio
async def test_test_split_without_decision_never_retrieves(harness: _Harness) -> None:
    with pytest.raises(RetrievalGateError, match="decision"):
        await harness.run("test")

    assert harness.retrieved == []
    assert harness.embedded == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    "change",
    [
        {"params": RetrievalParams(rrf_k=10)},
        {"methods": ["bm25", "vector", "hybrid"]},
        {"repro_info": _repro().model_copy(update={"state_sha256": "c" * 64})},
    ],
)
async def test_test_split_with_other_config_never_retrieves(
    harness: _Harness, change: dict[str, Any]
) -> None:
    harness.freeze_decision(await harness.run("dev"))
    harness.retrieved.clear()
    harness.embedded.clear()

    with pytest.raises(RetrievalGateError, match="config_sha256"):
        await harness.run("test", **change)

    assert harness.retrieved == []
    assert harness.embedded == []


@pytest.mark.anyio
async def test_incomplete_decision_blocks_test_split(harness: _Harness) -> None:
    raw = _read(harness.prepared.frozen)
    raw["decision"] = {"threshold": 0.5}
    harness.prepared.frozen.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(DatasetError, match="decision"):
        await harness.run("test")
    assert harness.retrieved == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("state", "message"),
    [
        (
            VectorIndexState(Coverage(total=40, current=39, missing=1), CONFIG_SHA),
            "missing = 1",
        ),
        (
            VectorIndexState(Coverage(total=0, current=0, missing=0), CONFIG_SHA),
            "pokrycie",
        ),
        (VectorIndexState(FULL_STATE.coverage, "0" * 64), "inną konfiguracją"),
    ],
)
async def test_missing_vector_coverage_aborts_run(
    harness: _Harness, state: VectorIndexState, message: str
) -> None:
    with pytest.raises(RetrievalPreflightError, match=message):
        await harness.run("dev", state=state)

    assert harness.retrieved == []
    assert harness.embedded == []


@pytest.mark.anyio
async def test_embedding_failure_aborts_without_degradation(
    harness: _Harness,
) -> None:
    async def unavailable(_query: str) -> list[float]:
        raise EmbeddingUnavailableError("Ollama nie odpowiada")

    with pytest.raises(EmbeddingUnavailableError, match="Ollama"):
        await harness.run("dev", embed_query_fn=unavailable)

    assert harness.retrieved == []


@pytest.mark.anyio
async def test_text_only_methods_need_no_vectors(harness: _Harness) -> None:
    def no_state() -> VectorIndexState:
        raise AssertionError("bez metod wektorowych nie sprawdzamy wektorów")

    artifact = await harness.run(
        "dev", methods=["fts_or", "bm25", "bm25"], vector_state_fn=no_state
    )

    assert artifact.result.config.methods == ["bm25", "fts_or"]
    assert harness.embedded == []
    assert artifact.run.embedding_latency is None


@pytest.mark.anyio
async def test_missing_langfuse_keys_abort_before_retrieval(
    harness: _Harness,
) -> None:
    settings = fake_settings().model_copy(
        update={"langfuse_public_key": None, "langfuse_secret_key": None}
    )

    with pytest.raises(LangfuseNotConfiguredError):
        await harness.run("dev", settings=settings, use_langfuse=True)

    assert harness.retrieved == []


@pytest.mark.anyio
async def test_langfuse_gets_one_experiment_per_method(harness: _Harness) -> None:
    client = _RecordingLangfuse()

    artifact = await harness.run(
        "dev", use_langfuse=True, langfuse_client=cast(Langfuse, client)
    )

    sha = artifact.result.config_sha256
    started = datetime.fromisoformat(artifact.run.started_at)
    suffix = f"dev-{sha[:8]}-{started.strftime('%Y%m%dT%H%M%SZ')}"
    names = [f"retrieval-{method}-{suffix}" for method in ALL_METHODS]
    assert [call["run_name"] for call in client.experiment_calls] == names
    assert {call["name"] for call in client.experiment_calls} == {
        "retrieval/techqa-dev"
    }
    assert client.created_datasets == ["retrieval/techqa-dev"]
    expected_ids = {
        f"retrieval_dev_{item.question_id}" for item in harness.load("dev").items
    }
    assert set(client.synced_item_ids) == expected_ids
    metadata = client.experiment_calls[0]["metadata"]
    assert metadata["config_sha256"] == sha
    assert metadata["dataset_sha256"] == artifact.result.config.dataset_sha256
    assert metadata["embedding_config_sha256"] == CONFIG_SHA
    assert metadata["vector_search"] == "exact"
    assert (metadata["method"], metadata["n"]) == ("bm25", len(expected_ids))
    scores = {evaluation.name for evaluation in client.item_evaluations[0]}
    assert {"recall_chunks@8", "recall_docs@20", "mrr_docs"} <= scores
    assert client.run_scores[names[0]]["recall_chunks@8"] == 0.0
    assert client.run_scores[names[0]]["recall_chunks@10"] == 1.0
    assert client.run_scores[names[1]]["recall_docs@1"] == 1.0
    assert set(artifact.run.langfuse) == set(ALL_METHODS)
    assert artifact.run.langfuse["bm25"].experiment_name == names[0]


@pytest.mark.anyio
async def test_results_are_saved_before_a_failing_publication(
    harness: _Harness,
) -> None:
    class _Failing(_FakeLangfuseClient):
        async def _run_experiment_async(self, **kwargs: Any) -> Any:
            del kwargs
            raise RuntimeError("langfuse niedostępny")

    saved: list[RetrievalRunArtifact] = []

    with pytest.raises(RuntimeError, match="langfuse niedostępny"):
        await harness.run(
            "dev",
            use_langfuse=True,
            langfuse_client=cast(Langfuse, _Failing()),
            save_computed=saved.append,
        )

    assert len(saved) == 1
    assert [method.method for method in saved[0].result.methods] == list(ALL_METHODS)
    assert (saved[0].run.use_langfuse, saved[0].run.langfuse) == (False, {})


@pytest.mark.anyio
async def test_langfuse_dropping_items_is_an_error(harness: _Harness) -> None:
    class _Dropping(_FakeLangfuseClient):
        async def _run_experiment_async(self, **kwargs: Any) -> Any:
            kwargs["data"] = kwargs["data"][:1]
            return await super()._run_experiment_async(**kwargs)

    with pytest.raises(RuntimeError, match="zapisał 1/"):
        await harness.run(
            "dev", use_langfuse=True, langfuse_client=cast(Langfuse, _Dropping())
        )


@pytest.mark.anyio
async def test_decision_keeps_hash_and_two_test_runs_are_identical(
    harness: _Harness,
) -> None:
    dev = await harness.run("dev", run_name="dev-run")
    before = _read(harness.prepared.frozen)

    decision = harness.freeze_decision(dev, threshold=0.8)

    after = _read(harness.prepared.frozen)
    assert retrieval_dataset_sha256(after) == retrieval_dataset_sha256(before)
    assert {**after, "decision": None} == before
    # vector i hybrid remisują na dev: wygrywa prostsza metoda.
    assert decision.candidate_method == "vector"
    assert (decision.threshold, decision.dev_run) == (0.8, "dev-run")
    assert decision.config_sha256 == dev.result.config_sha256

    first = await harness.run("test", run_name="test-1")
    second = await harness.run("test", run_name="test-2")

    assert first.result.config_sha256 == dev.result.config_sha256
    assert {query for query, _, _ in harness.retrieved} >= {
        item.question for item in harness.load("test").items
    }
    first_path = write_retrieval_raw_run(harness.runs_dir, first)
    second_path = write_retrieval_raw_run(harness.runs_dir, second)
    comparison = compare_raw_runs(first_path, second_path)
    assert comparison.identical
    assert comparison.differences == []
    assert comparison.differing_query_vectors == 0
    assert main(["eval-compare-retrieval", str(first_path), str(second_path)]) == 0

    with pytest.raises(FileExistsError):
        write_retrieval_raw_run(harness.runs_dir, first)
    with pytest.raises(DatasetError, match="dwóch różnych"):
        compare_raw_runs(first_path, first_path)

    changed = json.loads(second_path.read_text(encoding="utf-8"))
    changed["result"]["methods"][0]["items"][0]["chunk_ids"].reverse()
    second_path.write_text(json.dumps(changed), encoding="utf-8")
    different = compare_raw_runs(first_path, second_path)
    assert not different.identical
    assert any("bm25: różne wyniki 1 pytań" in line for line in different.differences)
    assert main(["eval-compare-retrieval", str(first_path), str(second_path)]) == 1


@pytest.mark.anyio
async def test_decision_cannot_be_changed_or_frozen_from_wrong_run(
    harness: _Harness,
) -> None:
    dev = await harness.run("dev")
    evidence = dev_run_evidence(dev)
    frozen = harness.prepared.frozen
    original = frozen.read_bytes()

    def freeze(threshold: float = 0.8, **update: Any) -> None:
        freeze_retrieval_decision(
            frozen,
            evidence=evidence.model_copy(update=update),
            threshold=threshold,
        )

    for threshold in (-0.1, 80.0, float("nan")):
        with pytest.raises(DatasetError, match="ułamkiem"):
            freeze(threshold)
    with pytest.raises(DatasetError, match="tylko na przebiegu dev"):
        freeze(split="test")
    with pytest.raises(DatasetError, match="innej wersji zestawu"):
        freeze(dataset_sha256="0" * 64)
    with pytest.raises(DatasetError, match="nie ma metod: hybrid"):
        freeze(hits={k: v for k, v in evidence.hits.items() if k != "hybrid"})
    partial = dict(list(evidence.hits["bm25"].items())[1:])
    with pytest.raises(DatasetError, match="aktywnym pytaniom dev"):
        freeze(hits={**evidence.hits, "bm25": partial})
    assert frozen.read_bytes() == original

    freeze()
    decided = frozen.read_bytes()
    with pytest.raises(DatasetError, match="już zamrożoną decyzję"):
        freeze(0.5)
    assert frozen.read_bytes() == decided


@pytest.mark.anyio
async def test_freeze_decision_command_reads_dev_run_by_name(
    harness: _Harness,
) -> None:
    dev = await harness.run("dev", run_name="dev-run")
    write_retrieval_raw_run(harness.runs_dir, dev)
    arguments = [
        "eval-freeze-retrieval-decision",
        "--threshold",
        "0.75",
        "--dev-run",
        "dev-run",
        "--dataset",
        str(harness.prepared.frozen),
        "--runs-dir",
        str(harness.runs_dir),
    ]

    assert main(arguments) == 0

    decision = _read(harness.prepared.frozen)["decision"]
    assert decision["threshold"] == 0.75
    assert decision["primary_metric"] == "recall_chunks@8"
    assert decision["candidate_method"] == "vector"


def test_dataset_hash_ignores_decision_and_formatting() -> None:
    raw: dict[str, Any] = {"b": 1, "a": [1, 2], "decision": None}

    assert retrieval_dataset_sha256(raw) == retrieval_dataset_sha256(
        {"a": [1, 2], "decision": {"threshold": 1}, "b": 1}
    )
    assert retrieval_dataset_sha256(raw) != retrieval_dataset_sha256({**raw, "b": 2})


@pytest.mark.parametrize(
    ("hits", "expected"),
    [
        ({"bm25": 5, "vector": 5, "hybrid": 5}, "bm25"),
        ({"bm25": 4, "vector": 5, "hybrid": 5}, "vector"),
        ({"bm25": 4, "vector": 5, "hybrid": 6}, "hybrid"),
        # FTS to tylko punkt odniesienia.
        ({"bm25": 1, "vector": 0, "hybrid": 0, "fts_or": 9}, "bm25"),
    ],
)
def test_candidate_selection_prefers_simpler_method_on_tie(
    hits: dict[str, int], expected: str
) -> None:
    assert select_candidate_method(hits) == expected


@pytest.mark.parametrize(
    ("candidate", "value", "baseline", "default"),
    [
        ("hybrid", 0.85, 0.7, "hybrid"),
        ("hybrid", 0.8, 0.7, "hybrid"),  # równo z progiem wystarcza
        ("hybrid", 0.79, 0.7, "bm25"),  # poniżej progu
        ("vector", 0.9, 0.9, "bm25"),  # remis z bm25 to za mało
        ("vector", 0.85, 0.9, "bm25"),
        ("bm25", 0.95, 0.95, "bm25"),
    ],
)
def test_decision_rule(
    candidate: CandidateMethod, value: float, baseline: float, default: str
) -> None:
    decision = RetrievalDecision(
        candidate_method=candidate,
        threshold=0.8,
        config_sha256="a" * 64,
        dev_run="dev",
        frozen_at="2026-11-28T00:00:00+00:00",
    )

    outcome = apply_decision_rule(decision, {"bm25": baseline, candidate: value})

    assert outcome.default_method == default
    assert outcome.candidate_confirmed == (default != "bm25")


@pytest.mark.anyio
async def test_report_states_limitations_from_runs_without_techqa_text(
    harness: _Harness,
) -> None:
    dev = await harness.run("dev", run_name="dev-run")
    harness.freeze_decision(dev)
    test = await harness.run("test", run_name="test-1")
    first_path = write_retrieval_raw_run(harness.runs_dir, test)
    again = await harness.run("test", run_name="test-2")
    second_path = write_retrieval_raw_run(harness.runs_dir, again)

    report = render_retrieval_report(
        dev=dev,
        test=load_retrieval_run(first_path),
        build=EmbeddingBuildFacts(chunks=7, seconds=1.5, hardware="GPU testowe"),
        repeat=RepeatRun("test-2", compare_raw_runs(first_path, second_path)),
        notes=["uwaga operatora"],
    )

    assert "Etykiety próbki dodano automatycznie." in report
    assert "`valid` 3/5 (60.0%)" in report
    assert "`invalid` 1/5 (20.0%)" in report
    assert "może zawyżać udział etykiet `valid`" in report
    assert "nie przeszła żadnej weryfikacji" in report
    assert "jeden złoty dokument" in report
    assert "podaje 19" in report
    assert "obu surowych zapisów są identyczne" in report
    assert test.result.config_sha256 in report
    assert "1.5 s" in report and "GPU testowe" in report
    assert "nie podano" in report  # brak rozmiaru paczki
    assert "uwaga operatora" in report
    assert "| Domyślna metoda według reguły | `vector` |" in report
    assert "`--no-langfuse`" in report
    for forbidden in ("Question about", "Restart the message broker", "chunk text"):
        assert forbidden not in report

    without_repeat = render_retrieval_report(dev=dev, test=test)
    assert "nie potwierdza odtwarzalności" in without_repeat

    other_dev = await harness.run("dev", run_name="other-dev")
    with pytest.raises(DatasetError, match="Decyzja wskazuje przebieg dev"):
        render_retrieval_report(dev=other_dev, test=test)
    with pytest.raises(DatasetError, match="przebiegu dev i przebiegu test"):
        render_retrieval_report(dev=test, test=test)

    # Polecenie czyta oba przebiegi po nazwie; dev bierze z decyzji.
    write_retrieval_raw_run(harness.runs_dir, dev)
    out = harness.runs_dir / "report.md"
    arguments = [
        "eval-report-retrieval",
        "--test-run",
        "test-1",
        "--repeat-run",
        "test-2",
        "--runs-dir",
        str(harness.runs_dir),
        "--out",
        str(out),
    ]
    assert main(arguments) == 0
    assert "## Ograniczenia" in out.read_text(encoding="utf-8")


@pytest.mark.db
@pytest.mark.anyio
async def test_vector_state_and_retrieve_fn_on_database(
    imported_conn: psycopg.Connection, async_imported_conn: AsyncConnection
) -> None:
    def state() -> VectorIndexState:
        return read_vector_index_state(
            imported_conn,
            embedding_config_id=EMBEDDING_CONFIG_ID,
            chunk_set_id=CHUNK_SET_ID,
        )

    before = state()
    assert before.registered_config_sha256 is None
    assert before.coverage.missing == before.coverage.total > 0

    build_fake_embeddings(imported_conn, [CHUNK_SET_ID])

    after = state()
    assert after.registered_config_sha256 == CONFIG_SHA
    assert after.coverage.missing == 0

    run = make_retrieve_fn(
        async_imported_conn,
        chunk_set_id=CHUNK_SET_ID,
        params=DEFAULT_RETRIEVAL_PARAMS,
        embedding_config_id=EMBEDDING_CONFIG_ID,
    )

    async def embed(query: str) -> list[float]:
        return fake_vector(query)

    methods: tuple[RetrievalMethod, ...] = ("vector", "hybrid")
    for method in methods:
        full = await run("restart server", method, 100, embed)
        top = await run("restart server", method, 8, embed)
        # Lista 8 fragmentów to początek listy 100: miary dotyczą tego samego.
        assert [c.chunk_id for c in top] == [c.chunk_id for c in full[:8]]


def test_too_complex_query_is_a_miss_only_for_fts_and() -> None:
    async def failing(*_args: Any) -> list[Any]:
        raise psycopg.errors.ProgramLimitExceeded("tsquery is too complex")

    items = [
        RetrievalItem(
            question_id="Q1",
            split="dev",
            gold_doc_id="doc",
            question="long",
            answer="a",
        )
    ]

    def run(method: RetrievalMethod) -> Any:
        return asyncio.run(
            _run_method(
                method,
                items,
                vectors={},
                retrieve_fn=failing,
                depth=20,
                invalid_excluded=0,
            )
        )

    result, _ = run("fts_and")
    assert (result.metrics.n, result.metrics.query_errors) == (1, 1)
    assert result.metrics.recall_chunks[20] == 0.0
    assert result.items[0].query_error == "tsquery_too_complex"
    with pytest.raises(psycopg.errors.ProgramLimitExceeded):
        run("fts_or")


def test_rate_limited_langfuse_call_is_retried_only_for_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delays: list[float] = []
    monkeypatch.setattr("app.evals.retrieval_langfuse.time.sleep", delays.append)
    outcomes = [429, 429, None]

    def call() -> str:
        status = outcomes.pop(0)
        if status is not None:
            raise ApiError(status_code=status, body={})
        return "ok"

    assert retrieval_langfuse._retry_rate_limited(call) == "ok"
    assert delays == [1.0, 2.0]

    def failing(status: int) -> None:
        raise ApiError(status_code=status, body={})

    delays.clear()
    with pytest.raises(ApiError):
        retrieval_langfuse._retry_rate_limited(lambda: failing(500))
    assert delays == []
    with pytest.raises(ApiError):
        retrieval_langfuse._retry_rate_limited(lambda: failing(429))
    assert len(delays) == len(retrieval_langfuse._RATE_LIMIT_DELAYS_S)
