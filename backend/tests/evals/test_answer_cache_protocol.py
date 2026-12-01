"""Podział dev, budżet, kalibracja, protokół i wznawianie na stubach.

Testy nie wywołują żadnych usług. Stubowe embeddingi i odpowiedzi sprawdzają
mechanikę; wybrane w testach progi nie są wynikami kalibracji.
"""

import json
import math
from pathlib import Path
from typing import Any

import pytest
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda

from app.answering.graph import build_answer_graph
from app.evals import answer_cache_protocol as protocol
from app.evals import answer_cache_runner as runner
from app.evals.answer_cache import CacheRequest, constraints_match, digest
from app.evals.answer_cache_dataset import AnswerCacheDataset, load_dataset
from app.evals.judge import (
    CitationJudgeOutput,
    CitationJudgeVerdict,
    ReferenceAgreementOutput,
)
from app.evals.metrics import TokenUsage
from app.evals.runner import extract_token_usage
from app.settings import Settings

DATASET = load_dataset()
STEPS = {t.step_id: t for s in DATASET.scenarios for t in s.steps}
CALIBRATION = protocol.calibration_scenarios(DATASET)
CALIBRATION_REQUESTS = sum(len(s.steps) for s in CALIBRATION)
# Hashe scenariuszy pilotażu i testu z fazy 1 (przed dodaniem kalibracji).
PHASE_1_PILOT_SHA256 = (
    "6804dd404ffd05b457b806088bc1a603eba530ba30f1fe148ef32f18cd3446ef"
)
PHASE_1_TEST_SHA256 = "94139e1a1e81cd9f314aaafe401aede024096cd6794282b3e93fee3bb53eb647"


def limits(**changes: int) -> protocol.BudgetLimits:
    values = {
        "max_chat_calls": 1000,
        "max_judge_calls": 1000,
        "max_embedding_calls": 1000,
        "max_tokens": 10_000_000,
        "token_reserve_per_call": 100,
        **changes,
    }
    return protocol.BudgetLimits.model_validate(values)


class Interrupted(BaseException):
    """Przerwanie procesu: nie łapie go ani graf, ani sędzia."""


class StubJudge(BaseChatModel):
    calls: list[str] = []
    interrupt_at: int | None = None

    @property
    def _llm_type(self) -> str:
        return "stub-judge"

    def _generate(self, *args: Any, **kwargs: Any) -> ChatResult:
        raise AssertionError("tylko with_structured_output")

    def with_structured_output(
        self, schema: Any, *, strict: bool | None = None, **kwargs: Any
    ) -> Runnable[LanguageModelInput, Any]:
        def respond(_: LanguageModelInput) -> Any:
            self.calls.append(schema.__name__)
            if len(self.calls) == self.interrupt_at:
                raise Interrupted
            if schema is CitationJudgeOutput:
                return CitationJudgeOutput(
                    verdicts=[
                        CitationJudgeVerdict(
                            claim_index=0, reasoning="stub", verdict="supported"
                        )
                    ]
                )
            return ReferenceAgreementOutput(reasoning="stub", verdict="full")

        return RunnableLambda(respond)


def backends(
    dataset: AnswerCacheDataset, judge: StubJudge | None = None
) -> runner.MeasuredBackends:
    facts = runner.stub_facts(dataset)
    return runner.MeasuredBackends(
        chat_model=lambda corpus: runner.StubChatModel(corpus=corpus, facts=facts),
        embed_fn=runner.stub_embed,
        judge_model=judge or StubJudge(calls=[]),
    )


def config(settings: Settings) -> dict[str, Any]:
    return protocol.effective_config(settings, {"corpus": "fixture"})


async def measure(
    stage: protocol.Stage,
    output: Path,
    *,
    dataset: AnswerCacheDataset = DATASET,
    budget: protocol.BudgetLimits | None = None,
    judge: StubJudge | None = None,
    resume: bool = False,
    settings: Settings | None = None,
) -> runner.MeasuredArtifact:
    active = settings or runner.stub_settings(dataset)
    return await runner.run_measured(
        stage=stage,
        dataset=dataset,
        settings=active,
        config=config(active),
        provider=runner.FixtureProvider(dataset),
        backends=backends(dataset, judge),
        limits=budget or limits(),
        output=output,
        run_id=f"{stage}-test",
        threshold=(protocol.PILOT_PROVISIONAL_THRESHOLD if stage == "pilot" else None),
        approximate_hits=stage == "pilot",
        resume=resume,
    )


# --- podział dev --------------------------------------------------------------


def without(scenario_id: str) -> AnswerCacheDataset:
    return DATASET.model_copy(
        update={
            "scenarios": [s for s in DATASET.scenarios if s.scenario_id != scenario_id]
        }
    )


def test_pilot_covers_every_category() -> None:
    assert protocol.pilot_split_problems(DATASET) == []
    # Usunięcie któregokolwiek scenariusza pilotażu gubi kategorię.
    for scenario_id in protocol.PILOT_SCENARIO_IDS:
        assert any(
            "nie pokrywa kategorii" in p
            for p in protocol.pilot_split_problems(without(scenario_id))
        )


def test_dev_partition_is_explicit_and_disjoint() -> None:
    assert protocol.calibration_split_problems(DATASET) == []
    pilot = protocol.pilot_scenarios(DATASET)
    assert [s.scenario_id for s in pilot] == list(protocol.PILOT_SCENARIO_IDS)
    assert [s.scenario_id for s in CALIBRATION] == list(
        protocol.CALIBRATION_SCENARIO_IDS
    )
    dev = {s.scenario_id for s in DATASET.scenarios if s.split == "dev"}
    assert dev == {s.scenario_id for s in [*pilot, *CALIBRATION]}
    assert all("CALIBRATION ONLY" in s.description for s in CALIBRATION)
    groups = {g.group_id: g for g in DATASET.groups}
    calibration_groups = {s.group_id for s in CALIBRATION}
    others = {g for g in groups if g not in calibration_groups}

    def collect(ids: set[str], attribute: str) -> set[str]:
        return {value for i in ids for value in getattr(groups[i], attribute)}

    for attribute in ("doc_ids", "source_question_ids"):
        assert not collect(calibration_groups, attribute) & collect(others, attribute)
    # Pytania źródłowe zachowują split dev z S-06.
    labels = json.loads(
        (Path(__file__).parents[2] / "evals" / "abstention-dataset.json").read_text(
            encoding="utf-8"
        )
    )
    splits = {item["question_id"]: item["split"] for item in labels["items"]}
    assert {splits[q] for q in collect(calibration_groups, "source_question_ids")} == {
        "dev"
    }


def test_existing_pilot_and_test_scenarios_are_unchanged() -> None:
    assert (
        protocol.scenarios_sha256(DATASET, protocol.pilot_scenarios(DATASET))
        == PHASE_1_PILOT_SHA256
    )
    assert (
        protocol.scenarios_sha256(DATASET, protocol.frozen_test_scenarios(DATASET))
        == PHASE_1_TEST_SHA256
    )


def test_calibration_has_enough_reusable_paraphrases_and_hard_pairs() -> None:
    steps = [t for s in CALIBRATION for t in s.steps]
    reusable = [t for t in steps if t.category == "paraphrase" and t.reuse.allowed]
    assert len(reusable) >= 10
    assert len({t.question for t in steps}) == len(steps)
    uncaught = set()
    for kind in ("version", "number", "product", "negation"):
        pairs = [t for t in steps if t.category == f"hard_pair_{kind}"]
        assert len(pairs) >= 3, kind
        uncaught |= {
            kind
            for t in pairs
            if t.relates_to is not None
            and constraints_match(t.question, STEPS[t.relates_to].question)
        }
    # Część par przechodzi przez heurystykę jawnych ograniczeń, więc o błędnym
    # trafieniu rozstrzyga tam sam próg.
    assert {"number", "product", "negation"} <= uncaught
    # Żadna trudna para nie wymaga faktu, który dała już wcześniejsza odpowiedź.
    for scenario in CALIBRATION:
        seen: set[str] = set()
        for step in scenario.steps:
            facts = {f.text for f in step.expected.facts}
            if step.category.startswith("hard_pair_"):
                assert not facts & seen, step.step_id
            seen |= facts


def test_broken_partition_is_reported() -> None:
    missing = protocol.calibration_split_problems(without("dev-cal-itm-limits"))
    assert any("brak scenariusza kalibracji" in p for p in missing)
    extra = CALIBRATION[0].model_copy(update={"scenario_id": "dev-unplanned"})
    unassigned = DATASET.model_copy(update={"scenarios": [*DATASET.scenarios, extra]})
    assert any(
        "bez przypisania" in p for p in protocol.calibration_split_problems(unassigned)
    )
    moved = DATASET.model_copy(
        update={
            "scenarios": [
                s.model_copy(update={"group_id": "group-dev-db2-prefetchers"})
                if s is CALIBRATION[0]
                else s
                for s in DATASET.scenarios
            ]
        }
    )
    assert any("dzielą grupy" in p for p in protocol.calibration_split_problems(moved))
    with pytest.raises(protocol.ProtocolError, match="Kalibracja niemożliwa"):
        protocol.calibrate(unassigned, [])


def test_collect_plan_counts() -> None:
    assert CALIBRATION_REQUESTS == 50
    passages = {p for s in CALIBRATION for r in s.revisions for p in r.passage_ids}
    assert protocol.usage_upper_bound(DATASET, "collect", uses_vectors=True) == {
        "requests": 50,
        "rows": 50,
        "chat_calls": 150,
        "judge_calls": 0,
        "embedding_calls": 100 + len(passages),
    }
    assert [p.arm_order for p in protocol.stage_plan(DATASET, "collect")] == [
        ["exact"]
    ] * len(CALIBRATION)


def test_collect_cli_stops_without_consent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("bez zgody nie wolno tworzyć klientów ani baz")

    monkeypatch.setattr(runner, "database_provider", forbidden)
    monkeypatch.setattr(runner, "real_backends", forbidden)
    assert runner.main(["collect"]) == 2
    assert "Nie wykonano żadnego wywołania" in capsys.readouterr().err


def test_review_can_be_limited_to_calibration(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert runner.main(["validate", "--review-set", "calibration"]) == 0
    printed = capsys.readouterr().out
    headings = [
        line.split()[1] for line in printed.splitlines() if line.startswith("=== ")
    ]
    assert headings == list(protocol.CALIBRATION_SCENARIO_IDS)


# --- budżet -------------------------------------------------------------------


def test_ledger_stops_before_a_call_over_the_limit() -> None:
    ledger = protocol.BudgetLedger(limits(max_chat_calls=2, max_judge_calls=0))
    for _ in range(2):
        ledger.authorize("chat")
        ledger.settle(None)
    with pytest.raises(protocol.BudgetExhaustedError, match="chat"):
        ledger.authorize("chat")
    with pytest.raises(protocol.BudgetExhaustedError, match="judge"):
        ledger.authorize("judge")
    assert (ledger.spend.chat_calls, ledger.spend.judge_calls) == (2, 0)
    assert (ledger.spend.tokens, ledger.spend.unmetered_calls) == (200, 2)
    assert ledger.refused is not None


def test_token_reserve_and_reported_usage() -> None:
    ledger = protocol.BudgetLedger(limits(max_tokens=250))
    ledger.authorize("chat")
    ledger.settle(TokenUsage(input_tokens=150, output_tokens=10, total_tokens=160))
    assert ledger.spend.over_reservation_calls == 1
    assert ledger.spend.max_call_tokens == 160
    # Zostało 90 tokenów, mniej niż rezerwa na wywołanie.
    with pytest.raises(protocol.BudgetExhaustedError, match="limit tokenów"):
        ledger.authorize("chat")
    assert ledger.spend.chat_calls == 1


def test_embedding_limit_and_interrupted_reservation() -> None:
    ledger = protocol.BudgetLedger(limits(max_embedding_calls=3))
    ledger.charge_corpus_embeddings(2, 10)
    with pytest.raises(protocol.BudgetExhaustedError, match="embeddingów"):
        ledger.require_embeddings(2)
    ledger.hold(chat_calls=3, embedding_calls=1)
    restored = protocol.BudgetLedger(limits(), ledger.spend, ledger.pending)
    assert restored.recovered == ledger.pending
    assert (restored.spend.chat_calls, restored.spend.embedding_calls) == (3, 3)
    assert restored.spend.tokens == 300 and restored.pending is None


@pytest.mark.parametrize(
    ("budget", "match"),
    [
        ({"max_chat_calls": 2}, "wywołań chat"),
        ({"max_judge_calls": 1}, "wywołań judge"),
        ({"max_tokens": 499}, "limit tokenów"),
    ],
)
def test_hold_refuses_a_request_without_room_for_all_its_calls(
    budget: dict[str, int], match: str
) -> None:
    ledger = protocol.BudgetLedger(limits(**budget))
    with pytest.raises(protocol.BudgetExhaustedError, match=match):
        ledger.hold(chat_calls=3, judge_calls=2)
    assert ledger.pending is None and ledger.spend == protocol.Spend()


class UsageModel(BaseChatModel):
    """Zgłasza użycie tak jak klient providera."""

    @property
    def _llm_type(self) -> str:
        return "usage-stub"

    def _generate(self, messages: list[BaseMessage], *a: Any, **k: Any) -> ChatResult:
        message = AIMessage(
            content="ok",
            usage_metadata={"input_tokens": 7, "output_tokens": 3, "total_tokens": 10},
            response_metadata={"model_name": "usage-stub"},
        )
        return ChatResult(generations=[ChatGeneration(message=message)])

    def with_structured_output(
        self, schema: Any, *, strict: bool | None = None, **kwargs: Any
    ) -> Runnable[LanguageModelInput, Any]:
        return self | RunnableLambda(lambda message: str(message.content))


@pytest.mark.anyio
async def test_budgeted_model_meters_tokens_and_keeps_outer_callbacks() -> None:
    ledger = protocol.BudgetLedger(limits(max_chat_calls=1))
    model = protocol.BudgetedChatModel(inner=UsageModel(), ledger=ledger, kind="chat")
    outer = UsageMetadataCallbackHandler()
    runnable = model.with_structured_output(str)
    result = await runnable.ainvoke(
        [HumanMessage(content="x")], config={"callbacks": [outer]}
    )
    assert result == "ok"
    assert (ledger.spend.tokens, ledger.spend.reported_tokens) == (10, 10)
    # Licznik żądania w ramieniu nadal widzi te same tokeny, raz.
    usage = extract_token_usage(outer)
    assert usage is not None and usage.total_tokens == 10
    with pytest.raises(protocol.BudgetExhaustedError):
        await runnable.ainvoke([HumanMessage(content="x")])


# --- wyłączone trafienia przybliżone -------------------------------------------


@pytest.mark.anyio
async def test_disabled_approximate_hits_spend_no_embeddings() -> None:
    scenario = DATASET.scenarios[0]
    settings = runner.stub_settings(DATASET)
    corpus = runner.FixtureCorpus(DATASET, scenario)

    async def forbidden(_: str) -> list[float]:
        raise AssertionError("wyłączone ramię nie liczy embeddingów")

    cache = runner.build_arm(
        arm="semantic",
        graph=build_answer_graph(
            chat_model=runner.StubChatModel(
                corpus=corpus, facts=runner.stub_facts(DATASET)
            ),
            pool=corpus.pool,
            settings=settings,
        ),
        corpus=corpus,
        settings=settings,
        embed_fn=forbidden,
        threshold=None,
        approximate_hits=False,
    )
    served = [
        await cache.serve(CacheRequest(t.step_id, t.question, t.session_id, "en"))
        for t in scenario.steps[:3]
    ]
    assert [(s.decision, s.reason) for s in served] == [
        ("miss", "approximate_disabled"),
        ("hit_exact", "exact_match"),
        ("miss", "approximate_disabled"),
    ]
    assert [s.store_status for s in served] == [
        "stored",
        "not_stored:cache_hit",
        "stored",
    ]
    assert all(s.usage.cache_embedding_calls == 0 for s in served)


# --- kalibracja ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("step_id", "source", "same_context", "expected"),
    [
        # Parafraza ze wskazanego źródła.
        ("dev-db2-prefetchers-03", "dev-db2-prefetchers-01", True, "safe"),
        # Parafraza z innego żądania: etykieta tego nie rozstrzyga.
        ("dev-db2-prefetchers-03", "dev-db2-prefetchers-04", True, "unclear"),
        # Trudna para trafiona z żądania, z którym ją zestawiono.
        ("dev-db2-prefetchers-05", "dev-db2-prefetchers-04", True, "confirmed_false"),
        ("dev-db2-prefetchers-05", "dev-db2-prefetchers-01", True, "unclear"),
        # Nowe pytanie: brak dozwolenia nie dowodzi, że odpowiedź jest błędna.
        ("dev-was-verbose-gc-02", "dev-was-verbose-gc-01", True, "unclear"),
        ("dev-db2-prefetchers-03", "dev-db2-prefetchers-01", False, "confirmed_false"),
    ],
)
def test_hit_classification(
    step_id: str, source: str, same_context: bool, expected: str
) -> None:
    verdict, _ = protocol.classify_hit(
        STEPS[step_id], source, STEPS, same_context=same_context
    )
    assert verdict == expected


def test_labelled_chain_is_safe() -> None:
    first = STEPS["dev-db2-prefetchers-01"]
    second = STEPS["dev-db2-prefetchers-02"]
    chained = STEPS["dev-db2-prefetchers-03"].model_copy(
        update={
            "reuse": second.reuse.model_copy(update={"source_step_id": second.step_id})
        }
    )
    verdict, _ = protocol.classify_hit(chained, first.step_id, STEPS, same_context=True)
    assert verdict == "safe"


def result(
    threshold: float, safe: int, false: int = 0, unclear: int = 0
) -> protocol.ThresholdResult:
    return protocol.ThresholdResult(
        threshold=threshold,
        safe_hits=safe,
        confirmed_false_hits=false,
        unclear_hits=unclear,
        exact_hits=0,
        hits=[],
    )


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        # Najwięcej bezpiecznych, a przy remisie najwyższy próg.
        ([result(0.8, 2), result(0.85, 2), result(0.9, 1)], 0.85),
        # Błędne i niejasne trafienia wykluczają próg mimo większej liczby trafień.
        ([result(0.8, 5, false=1), result(0.85, 4, unclear=1), result(0.9, 1)], 0.9),
        # Brak progu z dodatnią liczbą bezpiecznych trafień: wyłączenie.
        ([result(0.8, 2, false=1), result(0.99, 0)], None),
    ],
)
def test_threshold_selection(
    table: list[protocol.ThresholdResult], expected: float | None
) -> None:
    assert protocol.select_threshold(table) == expected


@pytest.mark.anyio
async def test_replay_matches_the_semantic_arm(tmp_path: Path) -> None:
    """Odtworzenie siatki z jednego przebiegu daje te same trafienia co ramię."""
    path = tmp_path / "collect.json"
    await measure("collect", path)
    calibration = runner.calibration_from_artifact(path, DATASET)
    settings = runner.stub_settings(DATASET)
    seen_hits = 0
    for threshold in (0.7, 0.8, 0.9, 0.99):
        online = [
            (row.request.request_id, row.request.source_request_id)
            for scenario in CALIBRATION
            async for row in runner.run_arm_scenario(
                run_id="replay",
                arm="semantic",
                arm_position=1,
                dataset=DATASET,
                scenario=scenario,
                settings=settings,
                backends=runner.stub_backends(DATASET),
                threshold=threshold,
            )
            if row.request.decision == "hit_semantic"
        ]
        replayed = next(r for r in calibration.table if r.threshold == threshold)
        assert [(h.request_id, h.source_request_id) for h in replayed.hits] == online
        seen_hits += len(online)
    assert seen_hits > 0


def vectors(similarities: dict[str, tuple[str, float]]) -> dict[str, list[float]]:
    """Ortogonalne wektory, a wskazane żądania z zadanym podobieństwem do innych."""
    ids = [t.step_id for s in CALIBRATION for t in s.steps]
    found = {i: [float(i == other) for other in ids] for i in ids}
    for step_id, (other, similarity) in similarities.items():
        rest = math.sqrt(1 - similarity**2)
        found[step_id] = [
            similarity * a + rest * b
            for a, b in zip(found[other], found[step_id], strict=True)
        ]
    return found


@pytest.mark.anyio
async def test_calibration_picks_threshold_below_paraphrase_and_above_false_hit(
    tmp_path: Path,
) -> None:
    path = tmp_path / "collect.json"
    artifact = await measure("collect", path)
    assert all(r.request.answer_source == "fresh" for r in artifact.rows)
    assert all(r.judge is None for r in artifact.rows)
    assert artifact.threshold_grid == list(protocol.THRESHOLD_GRID)

    prefix = "dev-cal-itm-limits"

    def paraphrase(similarity: float) -> dict[str, tuple[str, float]]:
        return {f"{prefix}-03": (f"{prefix}-01", similarity)}

    # Para minimum/maximum przechodzi przez heurystykę jawnych ograniczeń.
    antonym = {f"{prefix}-02": (f"{prefix}-01", 0.97)}

    def run(similarities: dict[str, tuple[str, float]]) -> float | None:
        found = vectors(similarities)
        changed = artifact.model_copy(
            update={
                "rows": [
                    row.model_copy(
                        update={"question_embedding": found[row.request.request_id]}
                    )
                    for row in artifact.rows
                ]
            }
        )
        target = tmp_path / "changed.json"
        target.write_text(changed.model_dump_json(), encoding="utf-8")
        first = runner.calibration_from_artifact(target, DATASET)
        # Ten sam artefakt zawsze daje ten sam wybór.
        assert runner.calibration_from_artifact(target, DATASET) == first
        assert first.approximate_hits is (first.threshold is not None)
        assert (first.recommendation_basis is None) is first.approximate_hits
        return first.threshold

    assert run(paraphrase(0.955)) == 0.95
    # Błędne trafienie powyżej parafrazy: żaden próg nie jest dopuszczalny.
    assert run({**antonym, **paraphrase(0.955)}) is None
    # Bezpieczne trafienie tylko powyżej błędnego.
    assert run({**antonym, **paraphrase(0.985)}) == 0.98
    assert run({}) is None


def test_calibration_rejects_test_rows_and_incomplete_dev() -> None:
    requests = [
        protocol.CalibrationRequest(
            request_id=t.step_id,
            scenario_id=s.scenario_id,
            split="dev",
            context_key=s.scenario_id,
            storable=False,
            answer=None,
            embedding=[1.0],
        )
        for s in CALIBRATION
        for t in s.steps
    ]
    assert protocol.calibrate(DATASET, requests).threshold is None
    with pytest.raises(protocol.ProtocolError, match="dokładnie"):
        protocol.calibrate(DATASET, requests[1:])
    leaked = requests[0].model_copy(update={"split": "test"})
    with pytest.raises(protocol.ProtocolError, match="wyłącznie artefakty dev"):
        protocol.calibrate(DATASET, [leaked, *requests[1:]])


# --- pilotaż ------------------------------------------------------------------


@pytest.mark.anyio
async def test_pilot_records_completeness_and_full_run_estimate(
    tmp_path: Path,
) -> None:
    judge = StubJudge(calls=[])
    artifact = await measure("pilot", tmp_path / "pilot.json", judge=judge)
    assert artifact.problems == []
    planned = sum(len(p.request_ids) * 3 for p in artifact.plan)
    assert len(artifact.rows) == planned == 66
    assert {p.scenario_id for p in artifact.plan} == set(protocol.PILOT_SCENARIO_IDS)
    assert artifact.completeness is not None
    for arm in ("no_cache", "exact", "semantic"):
        summary = artifact.completeness[arm]
        assert summary["rows"] == 22
        # Stuby nie zgłaszają tokenów: braki muszą być widoczne.
        assert summary["incomplete"]["rows_without_chat_tokens"] > 0
        assert summary["latency"]["all"]["n"] == 22
    assert artifact.completeness["semantic"]["cache_embedding_calls"] > 0
    assert artifact.completeness["no_cache"]["cache_embedding_calls"] == 0
    assert artifact.spend.judge_calls == len(judge.calls)
    assert artifact.spend.chat_calls == sum(
        r.request.usage.chat_calls for r in artifact.rows
    )
    assert artifact.spend.unmetered_calls == (
        artifact.spend.chat_calls + artifact.spend.judge_calls
    )
    estimate = artifact.estimate
    assert estimate is not None
    assert (estimate["test_requests_per_arm"], estimate["arms"]) == (20, 3)
    assert estimate["upper_bound"]["chat_calls"] == 180
    assert estimate["upper_bound"]["judge_calls"] == 120
    assert estimate["pilot_token_metadata_complete"] is False
    assert estimate["expected"]["cost"]["status"] == "no_rates"
    assert (
        estimate["cold_cache"]["total"]["chat_calls"]
        > estimate["expected"]["total"]["chat_calls"]
    )
    assert estimate["expected"]["total"]["judge_calls"] > 0


@pytest.mark.anyio
async def test_priced_estimate_keeps_source_and_date(tmp_path: Path) -> None:
    artifact = await measure("pilot", tmp_path / "pilot.json")
    pricing = protocol.Pricing.model_validate(
        {
            "source": "stub price list",
            "as_of": "2026-12-01",
            "currency": "USD",
            "models": {"stub-chat": {"input_per_million": 1, "output_per_million": 2}},
        }
    )
    estimate = protocol.estimate_full_run(
        DATASET, artifact.rows, artifact.config, pricing, approximate_hits=False
    )
    cost = estimate["expected"]["cost"]
    assert (cost["status"], cost["source"], cost["as_of"]) == (
        "estimated",
        "stub price list",
        "2026-12-01",
    )
    per_arm = estimate["expected"]["per_arm"]
    assert per_arm["semantic"] == per_arm["exact"]
    incomplete = protocol.estimate_full_run(
        DATASET,
        artifact.rows,
        artifact.config,
        pricing.model_copy(update={"models": {}}),
    )
    assert incomplete["expected"]["cost"]["status"] == "incomplete_rates"


# --- wznawianie ---------------------------------------------------------------


def row_ids(artifact: runner.MeasuredArtifact) -> list[str]:
    return sorted(r.row_id for r in artifact.rows)


@pytest.mark.anyio
async def test_budget_stop_makes_no_further_calls_and_resume_completes(
    tmp_path: Path,
) -> None:
    path = tmp_path / "pilot.json"
    judge = StubJudge(calls=[])
    with pytest.raises(protocol.BudgetExhaustedError):
        await measure("pilot", path, budget=limits(max_chat_calls=11), judge=judge)
    stopped = runner.load_measured(path)
    assert stopped.finished_at is None and stopped.stop_reason is not None
    # Dziesiąte wywołanie to ostatnie: na kolejne całe żądanie nie ma zapasu.
    assert stopped.spend.chat_calls == 10
    # Odmowa przed żądaniem nie zostawia niedokończonego, opłaconego wiersza.
    assert stopped.discarded_rows == [] and stopped.pending is None
    assert all(r.request.status != "failed" for r in stopped.rows)
    assert not path.with_suffix(".json.lock").exists()

    artifact = await measure("pilot", path, resume=True)
    clean = await measure("pilot", tmp_path / "clean.json")
    assert row_ids(artifact) == row_ids(clean)
    assert {r.row_id: r.request.decision for r in artifact.rows} == {
        r.row_id: r.request.decision for r in clean.rows
    }
    assert artifact.problems == [] and artifact.resumes == 1
    assert artifact.extra_usage is not None
    assert artifact.extra_usage["discarded"]["rows"] > 0
    assert artifact.spend.chat_calls > clean.spend.chat_calls
    assert artifact.extra_usage["calls_outside_observations"]["chat_calls"] == (
        artifact.spend.chat_calls - clean.spend.chat_calls
    )
    assert len(artifact.approved_limits) == 2
    with pytest.raises(protocol.ProtocolError, match="ukończony"):
        await measure("pilot", path, resume=True)


@pytest.mark.anyio
async def test_interrupted_process_charges_reservation_and_restarts_sequence(
    tmp_path: Path,
) -> None:
    path = tmp_path / "pilot.json"
    with pytest.raises(Interrupted):
        await measure("pilot", path, judge=StubJudge(calls=[], interrupt_at=6))
    stopped = runner.load_measured(path)
    assert stopped.pending is not None and stopped.pending.judge_calls == 2
    done = len(stopped.rows)

    artifact = await measure("pilot", path, resume=True)
    assert artifact.recovered_holds == [stopped.pending]
    assert len(artifact.rows) == 66
    assert len(row_ids(artifact)) == len(set(row_ids(artifact)))
    # Przerwana sekwencja zaczęła od pustego cache, a jej wiersze są w rozliczeniu.
    assert 0 < len(artifact.discarded_rows) <= done
    assert artifact.problems == []


@pytest.mark.anyio
async def test_resume_requires_the_same_configuration(tmp_path: Path) -> None:
    path = tmp_path / "pilot.json"
    with pytest.raises(protocol.BudgetExhaustedError):
        await measure("pilot", path, budget=limits(max_chat_calls=3))
    with pytest.raises(protocol.ProtocolError, match="--resume"):
        await measure("pilot", path)
    changed = runner.stub_settings(DATASET).model_copy(update={"answer_k": 4})
    with pytest.raises(protocol.ProtocolError, match="config.retrieval.k"):
        await measure("pilot", path, resume=True, settings=changed)


# --- zamrożony protokół --------------------------------------------------------


async def freeze(tmp_path: Path, **budget: int) -> tuple[Path, dict[str, Any]]:
    await measure("pilot", tmp_path / "pilot.json")
    await measure("collect", tmp_path / "collect.json")
    target = tmp_path / "protocol.json"
    frozen = runner.freeze_protocol(
        dataset=DATASET,
        config=config(runner.stub_settings(DATASET)),
        pilot_path=tmp_path / "pilot.json",
        collect_path=tmp_path / "collect.json",
        output=target,
        limits=limits(**budget),
    )
    return target, frozen


@pytest.mark.anyio
async def test_protocol_pins_inputs_and_runs_the_test_split(tmp_path: Path) -> None:
    target, frozen = await freeze(tmp_path)
    assert frozen["dataset_sha256"] == DATASET.sha256()
    assert set(frozen["split_sha256"]) == {"pilot", "calibration", "test"}
    assert frozen["decision"] == protocol.DECISION
    assert frozen["pricing"] == {"status": "no_rates"}
    assert frozen["approved_limits"]["max_chat_calls"] == 1000
    assert frozen["limits_cover_call_upper_bound"] is True
    assert frozen["config"]["prompts"]["answer"]
    assert "test-udx-source-change/r2" in frozen["test_source_versions"]
    assert {p["scenario_id"][:4] for p in frozen["run_order"]} == {"test"}
    semantic = frozen["arms"]["semantic"]
    assert semantic["threshold"] == frozen["calibration"]["threshold"]
    with pytest.raises(protocol.ProtocolError, match="nadpisać"):
        protocol.write_protocol(target, frozen)

    artifact = await runner.run_frozen(
        protocol_path=target,
        dataset=DATASET,
        settings=runner.stub_settings(DATASET),
        provider=runner.FixtureProvider(DATASET),
        backends=backends(DATASET),
        output=tmp_path / "run.json",
        run_id="run-test",
    )
    assert artifact.protocol_sha256 == frozen["protocol_sha256"]
    assert (len(artifact.rows), artifact.problems) == (60, [])
    assert {r.split for r in artifact.rows} == {"test"}
    assert artifact.semantic_threshold == semantic["threshold"]
    assert artifact.approximate_hits is semantic["approximate_hits"]
    if not semantic["approximate_hits"]:
        assert not any(r.request.usage.cache_embedding_calls for r in artifact.rows)


@pytest.mark.anyio
async def test_frozen_run_stops_at_the_approved_limit(tmp_path: Path) -> None:
    target, frozen = await freeze(tmp_path, max_chat_calls=7)
    assert frozen["limits_cover_call_upper_bound"] is False
    with pytest.raises(protocol.BudgetExhaustedError):
        await runner.run_frozen(
            protocol_path=target,
            dataset=DATASET,
            settings=runner.stub_settings(DATASET),
            provider=runner.FixtureProvider(DATASET),
            backends=backends(DATASET),
            output=tmp_path / "run.json",
            run_id="run-test",
        )
    assert runner.load_measured(tmp_path / "run.json").spend.chat_calls == 6


@pytest.mark.anyio
async def test_changed_configuration_or_protocol_blocks_before_any_call(
    tmp_path: Path,
) -> None:
    target, frozen = await freeze(tmp_path)
    judge = StubJudge(calls=[])

    def forbidden(_: Any) -> BaseChatModel:
        raise AssertionError("niezgodny protokół nie może uruchomić modelu")

    blocked = runner.MeasuredBackends(
        chat_model=forbidden, embed_fn=runner.stub_embed, judge_model=judge
    )

    async def rejected(
        match: str,
        *,
        dataset: AnswerCacheDataset = DATASET,
        **settings: Any,
    ) -> None:
        with pytest.raises(protocol.ProtocolError, match=match):
            await runner.run_frozen(
                protocol_path=target,
                dataset=dataset,
                settings=runner.stub_settings(dataset).model_copy(update=settings),
                provider=runner.FixtureProvider(dataset),
                backends=blocked,
                output=tmp_path / "run.json",
                run_id="run-test",
            )
        assert not (tmp_path / "run.json").exists() and judge.calls == []

    await rejected("config.models.chat_model", chat_model="other")
    await rejected("config.retrieval.k", answer_k=4)
    await rejected("config.models.judge_model", eval_judge_model="other-judge")
    test_scenario = protocol.frozen_test_scenarios(DATASET)[0]
    shortened = test_scenario.model_copy(update={"steps": test_scenario.steps[:-1]})
    changed = DATASET.model_copy(
        update={
            "scenarios": [
                shortened if s is test_scenario else s for s in DATASET.scenarios
            ]
        }
    )
    await rejected("split_sha256.test", dataset=changed)

    edited = {**frozen, "arms": protocol.arm_settings(0.5)}
    target.write_text(json.dumps(edited), encoding="utf-8")
    await rejected("zmieniła się po zamrożeniu")
    # Przeliczony hash nie legalizuje progu innego niż z kalibracji.
    edited["protocol_sha256"] = digest(
        {k: v for k, v in edited.items() if k != "protocol_sha256"}
    )
    target.write_text(json.dumps(edited), encoding="utf-8")
    await rejected("nie wynikają z kalibracji")
    target.unlink()
    await rejected("Brak zamrożonego protokołu")


@pytest.mark.anyio
async def test_freeze_rejects_dev_artifacts_from_another_configuration(
    tmp_path: Path,
) -> None:
    await measure("pilot", tmp_path / "pilot.json")
    await measure("collect", tmp_path / "collect.json")
    changed = runner.stub_settings(DATASET).model_copy(update={"chat_model": "x"})

    def attempt(pilot: str, settings: Settings) -> None:
        runner.freeze_protocol(
            dataset=DATASET,
            config=config(settings),
            pilot_path=tmp_path / pilot,
            collect_path=tmp_path / "collect.json",
            output=tmp_path / "protocol.json",
            limits=limits(),
        )

    with pytest.raises(protocol.ProtocolError, match="models.chat_model"):
        attempt("pilot.json", changed)
    with pytest.raises(protocol.ProtocolError, match="etapu pilot"):
        attempt("collect.json", runner.stub_settings(DATASET))
    assert not (tmp_path / "protocol.json").exists()


async def run_test_split(
    target: Path, output: Path, *, run_id: str = "run-test", **options: Any
) -> runner.MeasuredArtifact:
    return await runner.run_frozen(
        protocol_path=target,
        dataset=DATASET,
        settings=runner.stub_settings(DATASET),
        provider=runner.FixtureProvider(DATASET),
        backends=options.pop("services", backends(DATASET)),
        output=output,
        run_id=run_id,
        **options,
    )


@pytest.mark.anyio
async def test_second_run_of_a_protocol_needs_explicit_consent(
    tmp_path: Path,
) -> None:
    target, frozen = await freeze(tmp_path)
    first = await run_test_split(target, tmp_path / "run.json")
    assert first.prior_runs == []

    def forbidden(_: Any) -> BaseChatModel:
        raise AssertionError("odmowa musi poprzedzać wywołanie modelu")

    judge = StubJudge(calls=[])
    blocked = runner.MeasuredBackends(
        chat_model=forbidden, embed_fn=runner.stub_embed, judge_model=judge
    )
    # Inny identyfikator, inny katalog i ta sama nazwa po usunięciu artefaktu.
    for output, run_id in (
        (tmp_path / "other.json", "run-other"),
        (tmp_path / "elsewhere" / "run.json", "run-test"),
        (tmp_path / "run.json", "run-test"),
    ):
        saved = output.read_bytes() if output.exists() else None
        output.unlink(missing_ok=True)
        with pytest.raises(protocol.ProtocolError, match="--allow-repeat"):
            await run_test_split(target, output, run_id=run_id, services=blocked)
        assert not output.exists() and judge.calls == []
        if saved is not None:
            output.write_bytes(saved)

    again = await run_test_split(
        target, tmp_path / "again.json", run_id="run-again", allow_repeat=True
    )
    assert len(again.prior_runs) == 1
    assert again.prior_runs[0].startswith("run-test (ukończony")
    assert f"tokeny {first.spend.tokens})" in again.prior_runs[0]
    registry = json.loads(
        (tmp_path / "protocol.json.runs.json").read_text(encoding="utf-8")
    )
    runs = registry[frozen["protocol_sha256"]]
    assert [r["run_id"] for r in runs] == ["run-test", "run-again"]
    assert all(r["finished"] for r in runs)


@pytest.mark.anyio
async def test_resumed_run_keeps_its_registry_entry(tmp_path: Path) -> None:
    target, frozen = await freeze(tmp_path, max_chat_calls=7)
    for resume in (False, True):
        with pytest.raises(protocol.BudgetExhaustedError):
            await run_test_split(target, tmp_path / "run.json", resume=resume)
    registry = json.loads(
        (tmp_path / "protocol.json.runs.json").read_text(encoding="utf-8")
    )
    assert len(registry[frozen["protocol_sha256"]]) == 1


@pytest.mark.anyio
async def test_protocol_freezes_report_criteria_and_code(tmp_path: Path) -> None:
    target, frozen = await freeze(tmp_path)
    assert frozen["schema_version"] == 2
    assert frozen["report_criteria"]["primary_exact_mix"] == 0.5
    assert {
        "evals/answer_cache_report.py",
        "evals/runner.py",
        "evals/metrics.py",
        "embeddings_index.py",
    } <= set(frozen["config"]["code_sha256"])
    edited = {
        **frozen,
        "report_criteria": {**frozen["report_criteria"], "primary_exact_mix": 1.0},
    }
    edited["protocol_sha256"] = digest(
        {k: v for k, v in edited.items() if k != "protocol_sha256"}
    )
    target.write_text(json.dumps(edited), encoding="utf-8")
    with pytest.raises(protocol.ProtocolError, match="report_criteria"):
        protocol.require_protocol(
            target, dataset=DATASET, config=config(runner.stub_settings(DATASET))
        )


@pytest.mark.anyio
async def test_dev_artifact_with_measurement_problems_is_rejected(
    tmp_path: Path,
) -> None:
    path = tmp_path / "collect.json"
    artifact = await measure("collect", path)
    problem = f"{artifact.rows[0].row_id}: retrieval spadł z hybrid do bm25"
    broken = artifact.model_copy(update={"problems": [problem]})
    path.write_text(broken.model_dump_json(), encoding="utf-8")
    with pytest.raises(protocol.ProtocolError, match="retrieval spadł"):
        runner.calibration_from_artifact(path, DATASET)


def test_public_config_has_no_secrets() -> None:
    settings = runner.stub_settings(DATASET).model_copy(
        update={"openai_base_url": "https://user:secret@example.test/v1?key=secret"}
    )
    found = config(settings)
    assert found["models"]["chat_base_url"] == "https://example.test/v1"
    assert "secret" not in json.dumps(found)
