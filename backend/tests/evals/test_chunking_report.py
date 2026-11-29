"""Metryki i raport S-12 na sztucznych przebiegach, bez sieci."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import psycopg
import pytest

from app.answering.model import JudgeModelInfo
from app.answering.schemas import RetrievalInfo
from app.cli import main
from app.evals import chunking_report
from app.evals.chunking_decision import ChunkingDecision
from app.evals.chunking_report import (
    ModelPrice,
    SetStats,
    budget_hit,
    cost,
    freeze_from_runs,
    mcnemar,
    question_usage,
    read_set_stats,
    render_report,
)
from app.evals.dataset import DatasetMetadata
from app.evals.judge import CitationJudgeResult, CitationJudgeVerdict
from app.evals.metrics import EvalItemExecution, TokenUsage, aggregate_run
from app.evals.retrieval_artifact import (
    RetrievalRunArtifact,
    write_retrieval_raw_run,
)
from app.evals.retrieval_runner import RetrievalGateError
from app.evals.runner import EvalRunArtifact, EvalRunConfig
from app.retrieval import ChunkSetReproInfo, RetrievedChunk
from tests.evals.test_retrieval_runner import _Harness, _repro
from tests.techqa.helpers import CHUNK_SET_ID

SUBSET_SHA = "5" * 64
# Pozycja złotego dokumentu w `hybrid`: punkt odniesienia chybia przy k=8.
HYBRID_POSITION = {"sections-v1": 9, "chars-v1": 2, "separators-v1": 9}


def test_budget_includes_oversized_first_but_stops_at_next() -> None:
    lengths = {"a": 12001, "b": 1}
    assert budget_hit(["a", "b"], ["gold", "other"], "gold", lengths)
    assert not budget_hit(["a", "b"], ["other", "gold"], "gold", lengths)


def test_budget_boundary_is_inclusive() -> None:
    chunks, docs = ["a", "b"], ["other", "gold"]
    assert budget_hit(chunks, docs, "gold", {"a": 11999, "b": 1})
    assert not budget_hit(chunks, docs, "gold", {"a": 11999, "b": 2})


def test_budget_does_not_skip_over_a_chunk_that_does_not_fit() -> None:
    lengths = {"a": 11000, "b": 2000, "c": 10}
    assert not budget_hit(["a", "b", "c"], ["x", "y", "gold"], "gold", lengths)


def test_missing_price_is_unknown() -> None:
    assert cost(TokenUsage(input_tokens=10), "unknown", {}) is None


def _item(**fields: Any) -> EvalItemExecution:
    values: dict[str, Any] = {
        "question_id": "q",
        "split": "dev",
        "verified_label": "answerable_in_corpus",
        "outcome": "answered",
        "latency_ms": 1.0,
        "retrieval": RetrievalInfo(
            method_configured="hybrid", method_used="hybrid", fallback_reason=None
        ),
    }
    return EvalItemExecution(**(values | fields))


def test_question_usage_tells_zero_from_unknown() -> None:
    no_hits = _item(outcome="abstained", abstention_reason="no_hits")
    assert question_usage(no_hits) == (TokenUsage(), TokenUsage())
    assert question_usage(_item(outcome="failed")) == (None, TokenUsage())
    usage = TokenUsage(input_tokens=1, total_tokens=1)
    # Odpowiedź bez danych sędziego: koszt sędziego jest nieznany, nie zerowy.
    assert question_usage(_item(chat_usage=usage)) == (usage, None)


def test_mcnemar_uses_only_discordant_questions() -> None:
    baseline = {"a": True, "b": False, "c": False, "d": False, "e": True}
    winner = {"a": True, "b": True, "c": True, "d": True, "e": False}
    assert mcnemar(baseline, winner) == {
        "n": 5,
        "baseline_only": 1,
        "winner_only": 3,
        "p": 0.625,
    }
    assert mcnemar(baseline, baseline)["p"] == 1.0
    with pytest.raises(ValueError, match="pytania"):
        mcnemar(baseline, {"a": True})


def _variant(name: str) -> ChunkSetReproInfo:
    digit = str(list(HYBRID_POSITION).index(name))
    return _repro().model_copy(
        update={
            "chunk_set_id": f"techqa@deadbeef/{name}",
            "variant": name,
            "config_sha256": digit * 64,
            "state_sha256": digit * 64,
        }
    )


def _retriever(
    harness: _Harness, name: str
) -> Callable[..., Awaitable[list[RetrievedChunk]]]:
    async def retrieve(
        query: str, method: str, k: int, embed_query_fn: Any
    ) -> list[RetrievedChunk]:
        if embed_query_fn is not None:
            await embed_query_fn(query)
        docs = [f"other_{index}" for index in range(1, 25)]
        docs.insert(HYBRID_POSITION[name] - 1, harness.gold[query])
        return [
            RetrievedChunk(
                rank=rank,
                score=1 / rank,
                chunk_id=f"{name}/{doc}/0",
                doc_id=doc,
                title="t",
                headings=[],
                text="chunk text",
            )
            for rank, doc in enumerate(docs[:k], start=1)
        ]

    return retrieve


def _answer_run(
    name: str,
    *,
    limit: int | None = None,
    fallback: bool = False,
) -> EvalRunArtifact:
    items = [
        _item(
            question_id="a1",
            chat_usage=TokenUsage(
                input_tokens=1000, output_tokens=100, total_tokens=1100
            ),
            judge_usage=TokenUsage(
                input_tokens=2000, output_tokens=200, total_tokens=2200
            ),
            citation_judge=CitationJudgeResult(
                verdicts=[
                    CitationJudgeVerdict(
                        claim_index=0, reasoning="ok", verdict="supported"
                    )
                ]
            ),
            retrieval=RetrievalInfo(
                method_configured="hybrid",
                method_used="bm25" if fallback else "hybrid",
                fallback_reason="embeddings_unavailable" if fallback else None,
            ),
        ),
        _item(question_id="a2", outcome="abstained", abstention_reason="no_hits"),
    ]
    repro = _variant(name)
    return EvalRunArtifact(
        config=EvalRunConfig(
            split="dev",
            limit=limit,
            run_name=f"answer-{name}",
            repro_info=repro,
            chat_model="chat-model",
            chat_reasoning_effort="low",
            k=8,
            retrieval_method="hybrid",
            embedding_config_id="embedding",
            answer_prompt_versions={},
            judge_model_info=JudgeModelInfo(
                model="judge-model",
                reasoning_effort="low",
                is_fallback_to_chat_model=False,
            ),
            judge_prompt_versions={},
            config_sha256="f" * 64,
        ),
        dataset=DatasetMetadata(
            schema_version=1,
            snapshot_id="techqa@deadbeef",
            train_json_sha256="d" * 64,
            split_seed=1,
            dev_ratio=0.3,
            excluded_conflict_ids=[],
            total_labeled=2,
            ambiguous_count=0,
            active_count=2,
        ),
        summary=aggregate_run(items),
        items=items,
        started_at="2026-11-29T00:00:00+00:00",
        finished_at="2026-11-29T00:00:01+00:00",
    )


@dataclass
class _Experiment:
    harness: _Harness
    root: Path
    retrieval_paths: list[Path]
    answer_paths: list[Path]

    @property
    def databases(self) -> dict[str, str]:
        return {_variant(name).chunk_set_id: name for name in HYBRID_POSITION}

    def freeze(self) -> ChunkingDecision:
        return freeze_from_runs(
            self.root / "decision.json",
            retrieval_paths=self.retrieval_paths,
            answer_paths=self.answer_paths,
            databases=self.databases,
            subset_path=self.root / "subset.json",
        )

    async def test_run(
        self, name: str, decision: ChunkingDecision
    ) -> RetrievalRunArtifact:
        return await self.harness.run(
            "test",
            repro_info=_variant(name),
            retrieve_fn=_retriever(self.harness, name),
            chunking_decision=decision,
        )

    def render(
        self, prices: dict[str, Any], test_paths: list[Path] | None = None
    ) -> tuple[str, dict[str, Any]]:
        prices_path = self.root / "prices.json"
        prices_path.write_text(json.dumps(prices), encoding="utf-8")
        out = self.root / "report.md"
        render_report(
            self.root / "decision.json",
            databases=self.databases,
            prices_path=prices_path,
            out=out,
            test_paths=test_paths or [],
        )
        return (
            out.read_text(encoding="utf-8"),
            json.loads(out.with_suffix(".json").read_text(encoding="utf-8")),
        )


@pytest.fixture
async def experiment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Experiment:
    for key in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(key, raising=False)

    def stats(url: str, run: RetrievalRunArtifact) -> SetStats:
        lengths = {
            chunk_id: 100
            for item in run.result.method_result("hybrid").items
            for chunk_id in item.chunk_ids
        }
        return SetStats(
            lengths=lengths, chunk_count=40, median_length=100, subset_sha256=SUBSET_SHA
        )

    subset = SimpleNamespace(
        subset_sha256=SUBSET_SHA,
        to_snapshot_subset=lambda: SimpleNamespace(snapshot_id="techqa@deadbeef"),
    )
    monkeypatch.setattr(chunking_report, "read_set_stats", stats)
    monkeypatch.setattr(chunking_report, "load_subset", lambda path: subset)

    harness = _Harness(tmp_path)
    retrieval_paths: list[Path] = []
    answer_paths: list[Path] = []
    for name in ("sections-v1", "chars-v1"):
        run = await harness.run(
            "dev", repro_info=_variant(name), retrieve_fn=_retriever(harness, name)
        )
        retrieval_paths.append(write_retrieval_raw_run(tmp_path / "runs", run))
        answer_path = tmp_path / f"answer-{name}.json"
        answer_path.write_text(_answer_run(name).model_dump_json(), encoding="utf-8")
        answer_paths.append(answer_path)
    return _Experiment(harness, tmp_path, retrieval_paths, answer_paths)


@pytest.mark.anyio
async def test_freeze_takes_evidence_from_runs_once(experiment: _Experiment) -> None:
    decision = experiment.freeze()

    assert decision.winner_chunk_set_id.endswith("/chars-v1")
    assert decision.baseline_chunk_set_id.endswith("/sections-v1")
    assert len(decision.allowed_config_sha256) == 2
    baseline, winner = decision.dev_runs
    assert (baseline.hits, winner.hits) == (0, winner.n)
    # Tylko tokeny odpowiedzi; pytanie bez trafień liczy się jako zero.
    assert winner.mean_tokens == 550
    assert winner.citation_support == 1.0
    with pytest.raises(FileExistsError, match="zamrożona"):
        experiment.freeze()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("change", "message"),
    [({"limit": 2}, "--limit"), ({"fallback": True}, "BM25")],
)
async def test_freeze_rejects_unusable_answer_run(
    experiment: _Experiment, change: dict[str, Any], message: str
) -> None:
    experiment.answer_paths[1].write_text(
        _answer_run("chars-v1", **change).model_dump_json(), encoding="utf-8"
    )

    with pytest.raises(ValueError, match=message):
        experiment.freeze()

    assert not (experiment.root / "decision.json").exists()


@pytest.mark.anyio
async def test_s12_gate_allows_only_winner_and_baseline(
    experiment: _Experiment,
) -> None:
    decision = experiment.freeze()
    for name in ("sections-v1", "chars-v1"):
        artifact = await experiment.test_run(name, decision)
        assert artifact.result.split == "test"

    experiment.harness.embedded.clear()
    with pytest.raises(RetrievalGateError, match="S-12"):
        await experiment.test_run("separators-v1", decision)
    assert experiment.harness.embedded == []


@pytest.mark.anyio
async def test_report_marks_missing_price_instead_of_zero(
    experiment: _Experiment,
) -> None:
    experiment.freeze()

    report, payload = experiment.render({})

    assert "brak ceny (n=2)" in report
    assert "$0.000000" not in report
    assert "$0 (bez LLM, n=0 wywołań)" in report
    assert "nie uruchomiono" in report
    assert "McNemar" not in report
    assert "None" not in report
    assert payload["rows"][0]["question_cost"]["chat"]["usd"] is None
    assert payload["rows"][0]["dev"]["lengths"]


@pytest.mark.anyio
async def test_report_prices_answer_and_judge_separately_with_test_runs(
    experiment: _Experiment,
) -> None:
    decision = experiment.freeze()
    paths = [
        write_retrieval_raw_run(
            experiment.root / "runs", await experiment.test_run(name, decision)
        )
        for name in ("sections-v1", "chars-v1")
    ]
    price = {
        "input_usd_per_1m": 1.0,
        "output_usd_per_1m": 10.0,
        "source_url": "https://example.com/prices",
        "checked_at": "2026-11-29",
    }

    report, payload = experiment.render(
        {"chat-model": price, "judge-model": price}, paths
    )

    row = payload["rows"][1]
    # Odpowiedź: (1000 + 100*10) / 1M na jedno z dwóch pytań.
    assert row["question_cost"]["chat"]["usd"] == pytest.approx(0.001)
    assert row["question_cost"]["judge"]["usd"] == pytest.approx(0.002)
    assert row["tokens"]["judge"] == {
        "n": 2,
        "missing": 0,
        "total": 2200,
        "mean": 1100,
        "median": 1100,
    }
    assert row["test"]["recall_docs"] == 1.0
    assert payload["mcnemar_test"]["baseline_only"] == 0
    assert payload["mcnemar_test"]["winner_only"] == row["test"]["n"]
    assert "McNemar" in report
    assert "https://example.com/prices" in report


@pytest.mark.anyio
async def test_report_rejects_dev_run_as_test_run(experiment: _Experiment) -> None:
    experiment.freeze()

    with pytest.raises(ValueError, match="Niedozwolony przebieg testowy"):
        experiment.render({}, [experiment.retrieval_paths[0]])


@pytest.mark.parametrize(
    ("price", "without_usage", "usd", "reason"),
    [
        (True, 0, 0.003, None),
        (False, 0, None, "brak ceny"),
        (True, 1, None, "brak danych"),
    ],
)
def test_llm_build_cost_comes_from_usage_file(
    tmp_path: Path,
    price: bool,
    without_usage: int,
    usd: float | None,
    reason: str | None,
) -> None:
    usage_path = tmp_path / "build-usage.json"
    usage_path.write_text(
        json.dumps(
            {
                "c" * 64: {
                    "llm_model": "build-model",
                    "totals": {
                        "calls": 7,
                        "input_tokens": 1000,
                        "output_tokens": 200,
                        "calls_without_usage": without_usage,
                    },
                    "runs": [
                        {"completed": True, "fallbacks": 3},
                        {"completed": False, "fallbacks": 0},
                    ],
                }
            }
        ),
        encoding="utf-8",
    )
    prices = {
        "build-model": ModelPrice.model_validate(
            {
                "input_usd_per_1m": 1,
                "output_usd_per_1m": 10,
                "source_url": "https://example.com",
                "checked_at": "2026-11-29",
            }
        )
    }

    row = chunking_report._build_row(
        "snapshot/context-v1",
        "c" * 64,
        chunking_report.BuildFacts(usage_path=usage_path),
        prices if price else {},
    )

    assert row["usd"] == (None if usd is None else pytest.approx(usd))
    assert row["reason"] == reason
    assert (row["calls"], row["fallbacks"]) == (7, 3)


def test_cli_refuses_to_replace_frozen_decision(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    decision = tmp_path / "decision.json"
    decision.write_text("{}", encoding="utf-8")
    databases = tmp_path / "databases.json"
    databases.write_text("{}", encoding="utf-8")

    code = main(
        [
            "eval-freeze-chunking-decision",
            "--dev-run",
            "dev.json",
            "--answer-run",
            "answer.json",
            "--databases",
            str(databases),
            "--out",
            str(decision),
        ]
    )

    assert code == 1
    assert "zamrożona" in capsys.readouterr().err
    assert decision.read_text(encoding="utf-8") == "{}"


@pytest.mark.db
def test_set_stats_come_from_the_run_chunk_set(
    imported_conn: psycopg.Connection, temp_database: str
) -> None:
    rows = imported_conn.execute(
        "SELECT id, length(text) FROM chunks WHERE chunk_set_id = %s ORDER BY id",
        (CHUNK_SET_ID,),
    ).fetchall()
    stored = imported_conn.execute(
        "SELECT snapshot_id, state_sha256 FROM chunk_sets WHERE id = %s",
        (CHUNK_SET_ID,),
    ).fetchone()
    assert stored is not None

    def run(state: str, chunk_ids: list[str]) -> RetrievalRunArtifact:
        config = SimpleNamespace(
            chunk_set_id=CHUNK_SET_ID,
            chunk_set_state_sha256=state,
            snapshot_id=stored[0],
        )
        method = SimpleNamespace(items=[SimpleNamespace(chunk_ids=chunk_ids)])
        result = SimpleNamespace(config=config, method_result=lambda name: method)
        return cast(RetrievalRunArtifact, SimpleNamespace(result=result))

    wanted = [rows[0][0], rows[1][0]]
    stats = read_set_stats(temp_database, run(stored[1], wanted))

    assert stats.lengths == dict(rows[:2])
    assert stats.chunk_count == len(rows)
    assert stats.median_length > 0
    assert stats.subset_sha256 is None
    with pytest.raises(ValueError, match="różni się"):
        read_set_stats(temp_database, run("0" * 64, wanted))
    with pytest.raises(ValueError, match="wszystkich fragmentów"):
        read_set_stats(temp_database, run(stored[1], [*wanted, "brak"]))
