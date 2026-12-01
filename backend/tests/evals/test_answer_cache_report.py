"""Raport cache odpowiedzi: kontrole, błędne użycia, przegląd i próg opłacalności.

Przebieg testowy powstaje na stubach. Czasy, tokeny i oceny wpisane w testach
sprawdzają rachunek narzędzia i nie są wynikami ewaluacji.
"""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.answering.schemas import AnsweredResult
from app.evals import answer_cache_protocol as protocol
from app.evals import answer_cache_report as report
from app.evals import answer_cache_runner as runner
from app.evals.answer_cache import digest
from app.evals.metrics import TokenUsage
from tests.evals.test_answer_cache_protocol import DATASET, backends, limits

EXACT_HIT = "run-test/exact/test-itcam-refused-02"
SESSION_CHANGE = "run-test/exact/test-itcam-refused-06"
PRICING = protocol.Pricing.model_validate(
    {
        "source": "stub price list",
        "as_of": "2026-12-01",
        "currency": "USD",
        "models": {"stub-chat": {"input_per_million": 1, "output_per_million": 2}},
    }
)


async def _frozen_run(directory: Path) -> None:
    settings = runner.stub_settings(DATASET)
    for stage in ("pilot", "collect"):
        await runner.run_measured(
            stage=stage,
            dataset=DATASET,
            settings=settings,
            config=protocol.effective_config(settings, {"corpus": "fixture"}),
            provider=runner.FixtureProvider(DATASET),
            backends=backends(DATASET),
            limits=limits(),
            output=directory / f"{stage}.json",
            run_id=f"{stage}-test",
            threshold=(
                protocol.PILOT_PROVISIONAL_THRESHOLD if stage == "pilot" else None
            ),
            approximate_hits=stage == "pilot",
        )
    runner.freeze_protocol(
        dataset=DATASET,
        config=protocol.effective_config(settings, {"corpus": "fixture"}),
        pilot_path=directory / "pilot.json",
        collect_path=directory / "collect.json",
        output=directory / "protocol.json",
        limits=limits(),
        pricing=PRICING,
    )
    await runner.run_frozen(
        protocol_path=directory / "protocol.json",
        dataset=DATASET,
        settings=settings,
        provider=runner.FixtureProvider(DATASET),
        backends=backends(DATASET),
        output=directory / "run.json",
        run_id="run-test",
    )


@pytest.fixture(scope="module")
def frozen(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("answer-cache-report")
    asyncio.run(_frozen_run(directory))
    return directory


@pytest.fixture(scope="module")
def inputs(frozen: Path) -> report.RunInputs:
    return report.load_inputs(frozen / "run.json", frozen / "protocol.json")


def metered(row: protocol.MeasurementRow) -> protocol.MeasurementRow:
    """Nadaje wierszowi stałe czasy i tokeny (stuby ich nie zgłaszają)."""
    served = row.request
    hit = served.answer_source == "cache"
    calls = served.usage.chat_calls
    usage = served.usage.model_copy(
        update={
            "chat_tokens": TokenUsage(
                input_tokens=1000, output_tokens=100, total_tokens=1100
            )
            if calls
            else None
        }
    )
    judge = row.judge
    if judge is not None:
        judge = judge.model_copy(
            update={
                "metadata_complete": True,
                "tokens": TokenUsage(
                    input_tokens=500, output_tokens=50, total_tokens=550
                ),
            }
        )
    return row.model_copy(
        update={
            "judge": judge,
            "request": served.model_copy(
                update={"latency_ms": 10.0 if hit else 1000.0, "usage": usage}
            ),
        }
    )


def changed(
    inputs: report.RunInputs,
    change: Callable[[protocol.MeasurementRow], protocol.MeasurementRow] = metered,
    **artifact: Any,
) -> report.RunInputs:
    spend = inputs.artifact.spend.model_copy(update={"unmetered_calls": 0})
    updated = inputs.artifact.model_copy(
        update={
            "rows": [change(r) for r in inputs.artifact.rows],
            "spend": spend,
            **artifact,
        }
    )
    return report.RunInputs(
        inputs.dataset, inputs.protocol, updated, inputs.artifact_sha256
    )


def only(
    row_id: str, change: Callable[[protocol.MeasurementRow], protocol.MeasurementRow]
) -> Callable[[protocol.MeasurementRow], protocol.MeasurementRow]:
    return lambda row: change(metered(row)) if row.row_id == row_id else metered(row)


def verdict(
    case_id: str,
    row: protocol.MeasurementRow,
    answer: report.AnswerVerdict = "correct",
) -> report.ReviewVerdict:
    answered = row.request.status in ("answered", "conflicting")
    return report.ReviewVerdict(
        case_id=case_id,
        answer=answer,
        citations="supported" if answered else "not_applicable",
        justification="ocena testowa",
    )


def all_correct(inputs: report.RunInputs) -> report.Reviews:
    cases = report.build_cases(inputs)
    agent = {k: verdict(k, c.row) for k, c in cases.items() if c.needs_review}
    return report.Reviews(
        agent=agent,
        blind={
            row.row_id: verdict(case_id, row)
            for case_id, row in report.blind_sample(inputs).items()
        },
        disputed={
            k: verdict(k, c.row)
            for k, c in cases.items()
            if report.operator_required(c, agent.get(k))
        },
    )


def found_for(evaluation: report.Evaluation, arm: str) -> report.ArmRecommendation:
    return next(r for r in evaluation.recommendations if r.arm == arm)


# --- weryfikacja --------------------------------------------------------------


def test_complete_frozen_run_verifies(inputs: report.RunInputs) -> None:
    found = report.verify(inputs)
    assert found.blockers == []
    # Stuby nie zgłaszają tokenów: braki muszą być widoczne.
    assert any("bez metadanych tokenów" in w for w in found.warnings)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("protocol_sha256", "0" * 64, "inny protokół"),
        ("mode", "pilot", "nie przebieg testowy"),
        ("manifest_sha256", "0" * 64, "manifest przebiegu"),
        ("approximate_hits", True, "ramienia semantic"),
        ("config", {}, "konfiguracja przebiegu"),
        ("run_sha256", "0" * 64, "hash przebiegu"),
    ],
)
def test_artifact_from_other_inputs_is_rejected(
    frozen: Path, tmp_path: Path, field: str, value: Any, message: str
) -> None:
    raw = json.loads((frozen / "run.json").read_text(encoding="utf-8"))
    raw[field] = value
    target = tmp_path / "run.json"
    target.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(report.ReportError, match=message):
        report.load_inputs(target, frozen / "protocol.json")


def test_edited_protocol_is_rejected(frozen: Path, tmp_path: Path) -> None:
    raw = json.loads((frozen / "protocol.json").read_text(encoding="utf-8"))
    raw["approved_limits"]["max_chat_calls"] += 1
    target = tmp_path / "protocol.json"
    target.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(report.ReportError, match="hashem"):
        report.load_inputs(frozen / "run.json", target)


def test_missing_pair_blocks_review_and_recommendation(
    inputs: report.RunInputs, tmp_path: Path
) -> None:
    rows = [r for r in inputs.artifact.rows if r.row_id != EXACT_HIT]
    broken = changed(inputs, lambda r: r, rows=rows)
    assert any(
        "exact/test-itcam-refused-02: wierszy 0" in p
        for p in report.verify(broken).completeness
    )
    with pytest.raises(report.ReportError, match="ukończonego przebiegu"):
        report.write_evidence_packet(broken, tmp_path)
    evaluation = report.evaluate(broken)
    assert evaluation.overall == "keep_rag_without_cache"
    assert "Kompletność par" in report.render_report(broken, evaluation)


def test_report_of_a_run_without_rows_shows_no_observations(
    inputs: report.RunInputs,
) -> None:
    empty = changed(
        inputs, lambda r: r, rows=[], finished_at=None, stop_reason="budżet"
    )
    evaluation = report.evaluate(empty)
    assert evaluation.overall == "keep_rag_without_cache"
    assert evaluation.metrics["exact"]["usage"] is None
    assert "przebieg nieukończony" in report.render_report(empty, evaluation)


def test_limits_are_checked(inputs: report.RunInputs) -> None:
    spend = inputs.artifact.spend.model_copy(update={"tokens": 10_000_001})
    assert any(
        "przekroczony limit: tokeny" in p
        for p in report.limit_problems(changed(inputs, spend=spend))
    )
    other = changed(inputs, approved_limits=[limits(max_chat_calls=2000)])
    assert any("limitów innych" in p for p in report.limit_problems(other))
    less = inputs.artifact.spend.model_copy(update={"chat_calls": 1})
    assert any(
        "więcej wywołań modelu" in p
        for p in report.limit_problems(changed(inputs, spend=less))
    )


# --- mianowniki i brak danych -------------------------------------------------


def test_zero_denominators_are_reported_as_no_observation() -> None:
    assert report.ratio(0, 0) == "brak obserwacji (0/0)"
    assert report.ratio(0, 4) == "0/4 (0.0%)"
    assert report.wilson(0, 0) is None
    interval = report.wilson(2, 2)
    assert interval is not None
    # Dwa na dwa to nadal szeroki przedział.
    assert interval[0] == pytest.approx(0.342, abs=0.001) and interval[1] == 1.0
    assert report.bootstrap_mean([]) is None


def test_arm_denominators(inputs: report.RunInputs) -> None:
    evaluation = report.evaluate(changed(inputs))
    exact = evaluation.metrics["exact"]
    cases = [c for c in evaluation.cases.values() if c.row.arm == "exact"]
    assert exact["requests"] == len(cases) == 20
    assert exact["hits"] == sum(c.row.request.answer_source == "cache" for c in cases)
    assert exact["incompatible_requests"] == sum(
        not c.step.reuse.allowed for c in cases
    )
    assert exact["allowed_requests"] == 20 - exact["incompatible_requests"]
    assert sum(exact["fallback_reasons"].values()) == 20 - exact["hits"]
    # Bez ocen każde trafienie jest nierozstrzygnięte, a nie poprawne.
    assert exact["unresolved_hits"] == exact["hits"] > 0
    assert exact["false_hits"] == exact["correct_hits"] == 0
    assert evaluation.metrics["no_cache"]["hits"] == 0
    assert exact["warmup"]["fills"] > exact["warmup"]["fills_never_reused"] >= 0
    # Stubowy sędzia ma tokeny tylko dzięki `metered`; koszt wynika ze stawek.
    chat = exact["usage"]["chat_calls"]
    assert chat > 0 and exact["chat_cost"]["rows_without_cost"] == 0
    assert exact["chat_cost"]["known_sum"] == pytest.approx(
        sum(c.row.request.usage.chat_calls > 0 for c in cases) * 1200 / 1e6
    )
    assert evaluation.overall == "keep_rag_without_cache"
    text = report.render_report(changed(inputs), evaluation)
    assert "Raport roboczy" in text


def test_arm_without_hits_shows_no_observations(inputs: report.RunInputs) -> None:
    rows = [
        metered(r) for r in inputs.artifact.rows if r.request.answer_source == "fresh"
    ]
    without_hits = changed(inputs, lambda r: r, rows=rows)
    evaluation = report.evaluate(without_hits)
    assert evaluation.metrics["exact"]["hits"] == 0
    assert (
        "| potwierdzone błędne / trafienia | brak obserwacji (0/0) |"
        in report.render_report(without_hits, evaluation)
    )


def test_missing_tokens_are_not_imputed(inputs: report.RunInputs) -> None:
    evaluation = report.evaluate(inputs, all_correct(inputs))
    exact = evaluation.metrics["exact"]
    assert exact["chat_cost"]["rows_without_cost"] > 0
    model = evaluation.models["exact"]
    assert model.cost is None and model.cost_note is not None


# --- błędne ponowne użycie ----------------------------------------------------


def test_broken_citation_makes_a_hit_false(inputs: report.RunInputs) -> None:
    def broken(row: protocol.MeasurementRow) -> protocol.MeasurementRow:
        raw = row.request.model_dump(mode="json")
        raw["answer"]["citations"][0]["claims"][0]["quote_start"] += 1
        return row.model_copy(update={"request": type(row.request).model_validate(raw)})

    edited = changed(inputs, only(EXACT_HIT, broken))
    # Zgodna ocena recenzentów nie uchyla błędu deterministycznego.
    evaluation = report.evaluate(edited, all_correct(edited))
    assert evaluation.resolutions[EXACT_HIT].outcome == "incorrect"
    assert evaluation.metrics["exact"]["invalid_citation_hits"] == 1
    assert evaluation.metrics["exact"]["false_hits"] == 1
    assert found_for(evaluation, "exact").decision in (
        "blocked",
        "excluded_isolation_violation",
    )


def test_hit_across_sessions_excludes_the_variant(
    inputs: report.RunInputs,
) -> None:
    source = inputs.rows["run-test/exact/test-itcam-refused-01"]

    def leaked(row: protocol.MeasurementRow) -> protocol.MeasurementRow:
        return row.model_copy(
            update={
                "judge": metered(source).judge,
                "request": row.request.model_copy(
                    update={
                        "answer_source": "cache",
                        "decision": "hit_exact",
                        "source_request_id": source.request.request_id,
                        "context_key": source.request.context_key,
                        "answer": source.request.answer,
                        "latency_ms": 10.0,
                        "retrieved_sha256": None,
                    }
                ),
            }
        )

    edited = changed(inputs, only(SESSION_CHANGE, leaked))
    evaluation = report.evaluate(edited, all_correct(edited))
    case = evaluation.cases[SESSION_CHANGE]
    assert "etykieta: context_differs" in case.false_hit_reasons
    assert case.invariant_violations
    exact = evaluation.metrics["exact"]
    assert exact["isolation_violations"] == 1
    assert (exact["false_hits_on_incompatible"], exact["false_hits"]) == (1, 1)
    assert found_for(evaluation, "exact").decision == "excluded_isolation_violation"
    assert found_for(evaluation, "semantic").decision == (
        "no_basis_to_recommend_semantic"
    )
    # Naruszenie ramienia nie jest problemem pomiaru pozostałych ramion.
    assert evaluation.verification.measurement == []
    assert evaluation.overall == "keep_rag_without_cache"


def test_hit_is_false_even_when_the_fresh_rag_also_failed(
    inputs: report.RunInputs,
) -> None:
    """Trudna para trafiona z cache jest błędna niezależnie od wyniku bazy."""
    row_id = "run-test/exact/test-itcam-refused-05"
    source = inputs.rows["run-test/exact/test-itcam-refused-04"]
    baseline = "run-test/no_cache/test-itcam-refused-05"

    def change(row: protocol.MeasurementRow) -> protocol.MeasurementRow:
        row = metered(row)
        if row.row_id == baseline:
            return row.model_copy(
                update={
                    "judge": metered(source).judge,
                    "request": row.request.model_copy(
                        update={"answer": source.request.answer}
                    ),
                }
            )
        if row.row_id != row_id:
            return row
        return row.model_copy(
            update={
                "judge": metered(source).judge,
                "request": row.request.model_copy(
                    update={
                        "answer_source": "cache",
                        "decision": "hit_exact",
                        "source_request_id": source.request.request_id,
                        "answer": source.request.answer,
                        "context_key": source.request.context_key,
                    }
                ),
            }
        )

    case = report.build_cases(changed(inputs, change))[row_id]
    assert "etykieta: contrasted_pair:hard_pair_version" in case.false_hit_reasons


def test_approximate_hit_with_disabled_arm_is_a_violation(
    inputs: report.RunInputs,
) -> None:
    row_id = "run-test/semantic/test-itcam-refused-02"

    def semantic(row: protocol.MeasurementRow) -> protocol.MeasurementRow:
        return row.model_copy(
            update={
                "request": row.request.model_copy(update={"decision": "hit_semantic"})
            }
        )

    case = report.build_cases(changed(inputs, only(row_id, semantic)))[row_id]
    assert any("wbrew konfiguracji" in v for v in case.invariant_violations)


# --- rozstrzyganie ocen -------------------------------------------------------


def test_review_resolution(inputs: report.RunInputs) -> None:
    case = report.build_cases(changed(inputs))[EXACT_HIT]
    assert case.hit and not case.flags and not case.false_hit_reasons
    ok = verdict(EXACT_HIT, case.row)
    bad = verdict(EXACT_HIT, case.row, "incorrect")
    unsure = verdict(EXACT_HIT, case.row, "unresolved")

    def outcome(**found: report.ReviewVerdict) -> str:
        reviews = report.Reviews(**{k: {EXACT_HIT: v} for k, v in found.items()})
        return report.resolve(case, reviews).outcome

    assert outcome() == "unresolved"
    assert outcome(blind=ok) == "unresolved"  # brak agenta
    assert outcome(agent=ok) == "correct"
    # Błędne i sporne trafienie czeka na operatora.
    assert outcome(agent=bad) == "unresolved"
    assert outcome(agent=unsure) == "unresolved"
    assert outcome(agent=bad, disputed=bad) == "incorrect"
    assert outcome(agent=bad, disputed=ok) == "correct"
    assert outcome(agent=ok, blind=ok, disputed=bad) == "unresolved"
    assert outcome(agent=ok, disputed=unsure) == "unresolved"


@pytest.mark.parametrize(
    ("changed_metric", "expected"),
    [
        (None, "may_be_considered"),
        ("false_hits", "blocked"),
        ("invalid_citation_hits", "blocked"),
        ("unresolved_hits", "insufficient_evidence"),
        ("isolation_violations", "excluded_isolation_violation"),
    ],
)
def test_each_reason_alone_decides_the_arm(
    changed_metric: str | None, expected: str
) -> None:
    metrics = {
        "false_hits": 0,
        "invalid_citation_hits": 0,
        "unresolved_hits": 0,
        "unresolved_cases": 0,
        "isolation_violations": 0,
    }
    if changed_metric is not None:
        metrics[changed_metric] = 1
    found = report.recommend_arm(
        "exact", metrics, approximate_hits=False, benefit=True, run_blockers=[]
    )
    assert found.decision == expected


def test_unresolved_case_withholds_a_positive_recommendation(
    inputs: report.RunInputs,
) -> None:
    edited = changed(inputs)
    complete = report.evaluate(edited, all_correct(edited))
    assert complete.review_gaps == []
    exact = found_for(complete, "exact")
    assert (exact.decision, exact.reasons) == ("may_be_considered", [])
    # Zero trafień parafraz z konfiguracji nie daje rekomendacji semantic.
    assert found_for(complete, "semantic").decision == (
        "no_basis_to_recommend_semantic"
    )
    assert complete.overall == "consider_cache:exact"

    reviews = all_correct(edited)
    unsure = report.Reviews(
        agent={
            **reviews.agent,
            EXACT_HIT: verdict(EXACT_HIT, edited.rows[EXACT_HIT], "unresolved"),
        },
        blind=reviews.blind,
        disputed={
            **reviews.disputed,
            EXACT_HIT: verdict(EXACT_HIT, edited.rows[EXACT_HIT], "unresolved"),
        },
    )
    held = report.evaluate(edited, unsure)
    assert held.metrics["exact"]["unresolved_hits"] == 1
    assert found_for(held, "exact").decision == "insufficient_evidence"
    assert held.overall == "keep_rag_without_cache"

    no_blind = report.evaluate(
        edited, report.Reviews(agent=reviews.agent, disputed=reviews.disputed)
    )
    assert any("ślepa próbka" in g for g in no_blind.review_gaps)
    assert no_blind.overall == "keep_rag_without_cache"


def test_pairs_keep_incomplete_observations() -> None:
    assert [
        report.pair_kind(a, b)
        for a, b in ((False, True), (True, False), (True, True), (False, False))
    ] == ["improvement", "regression", "both_good", "both_bad"]
    assert report.pair_kind(None, True) == "incomplete"
    assert report.pair_kind(True, None) == "incomplete"


def test_pair_reviewed_by_operator_on_one_side_only_is_incomplete(
    inputs: report.RunInputs,
) -> None:
    cases = report.build_cases(changed(inputs))
    base_id = "run-test/no_cache/test-itcam-refused-01"
    own_id = "run-test/exact/test-itcam-refused-01"
    base, own = cases[base_id], cases[own_id]
    # Różne odpowiedzi na to samo żądanie.
    served = own.row.request
    answer = served.answer
    assert isinstance(answer, AnsweredResult)
    claim = answer.claims[0].model_copy(update={"text": "inna teza"})
    other = answer.model_copy(update={"claims": [claim, *answer.claims[1:]]})
    own.row = own.row.model_copy(
        update={"request": served.model_copy(update={"answer": other})}
    )

    def kind(first: Any, second: Any, first_basis: str, second_basis: str) -> str:
        resolutions = {
            base_id: report.Resolution(first, first_basis),
            own_id: report.Resolution(second, second_basis),
        }
        goods = {k: r.good for k, r in resolutions.items()}
        found = report.paired({base_id: base, own_id: own}, goods, "exact", resolutions)
        return next(name for name, ids in found.items() if ids)

    judged = "etykiety i sędzia"
    assert kind("incorrect", "correct", "operator", judged) == "incomplete"
    assert kind("correct", "incorrect", "agent", "operator") == "incomplete"
    assert kind("incorrect", "correct", "operator", "operator") == "improvement"
    assert kind("incorrect", "correct", judged, "agent") == "improvement"
    assert kind("correct", "correct", "operator", judged) == "both_good"
    own.false_hit_reasons.append("inwariant: stub")
    assert (
        kind("correct", "incorrect", "operator", "deterministycznie błędne trafienie")
        == "regression"
    )


def test_old_protocol_warns_and_changed_report_criteria_are_rejected(
    frozen: Path, tmp_path: Path
) -> None:
    def reload(edit: Callable[[dict[str, Any]], object]) -> report.RunInputs:
        found = json.loads((frozen / "protocol.json").read_text(encoding="utf-8"))
        edit(found)
        found["protocol_sha256"] = digest(
            {k: v for k, v in found.items() if k != "protocol_sha256"}
        )
        raw = json.loads((frozen / "run.json").read_text(encoding="utf-8"))
        raw["protocol_sha256"] = found["protocol_sha256"]
        raw["run_sha256"] = digest(
            {
                "stage": "run",
                "config": raw["config"],
                "plan": raw["plan"],
                "scenarios_sha256": raw["scenarios_sha256"],
                "protocol_sha256": found["protocol_sha256"],
                "threshold": raw["semantic_threshold"],
                "approximate_hits": raw["approximate_hits"],
                "grid": None,
            }
        )
        (tmp_path / "protocol.json").write_text(json.dumps(found), encoding="utf-8")
        (tmp_path / "run.json").write_text(json.dumps(raw), encoding="utf-8")
        return report.load_inputs(tmp_path / "run.json", tmp_path / "protocol.json")

    old = reload(lambda found: found.pop("report_criteria"))
    assert any("nie zamraża kryteriów" in w for w in report.verify(old).warnings)
    text = report.render_report(old, report.evaluate(old))
    assert "Regułę dodano po przebiegu" in text
    assert "nie ma w protokole" in text
    with pytest.raises(report.ReportError, match="kryteria raportu"):
        reload(lambda found: found["report_criteria"].update(blind_seed="inne"))

    repeated = changed(old, prior_runs=["run-stub (ukończony)"])
    assert any("run-stub" in w for w in report.verify(repeated).warnings)


# --- próg opłacalności --------------------------------------------------------


def test_break_even_is_the_smallest_share_below_baseline() -> None:
    # E(r) = 110 - r * 1 * 100 < 100 dopiero dla r > 10%.
    assert report.break_even(100, 110, 10, 1.0) == 0.11
    assert report.break_even(100, 110, 10, 0.5) == 0.21
    assert report.break_even(100, 100, 10, 1.0) == 0.01
    # Brak progu: narzut większy niż oszczędność, brak trafień albo brak danych.
    # E(1) = 200 - 0,5 * 190 = 105, więc nawet przy 100% jest powyżej bazy.
    assert report.break_even(100, 200, 10, 0.5) is None
    assert report.break_even(100, 110, 10, 0.0) is None
    assert report.break_even(100, 110, 120, 1.0) is None
    assert report.break_even(100, 100, None, 0.0) is None
    assert report.break_even(100, 110, 10, None) is None
    assert report.expected_value(110, 10, 1.0, 0.5) == 60
    assert report.expected_value(110, None, 0.0, 0.5) == 110
    assert report.expected_value(110, None, 1.0, 0.5) is None


def test_mix_and_disabled_paraphrases() -> None:
    exact = report.HitRate(2, 2)
    disabled = report.HitRate(0, 1, disabled=True)
    assert report.mixed_rate(exact.point, disabled.point, 0.5) == 0.5
    assert report.mixed_rate(exact.point, disabled.point, 0.0) == 0.0
    assert report.mixed_rate(1.0, None, 1.0) == 1.0
    assert report.mixed_rate(1.0, None, 0.5) is None
    # Zero z konfiguracji nie dostaje przedziału z próby.
    assert disabled.bound(upper=True) == 0.0
    assert report.HitRate(0, 1).bound(upper=True) != 0.0
    metric = report.MetricModel(100, [-30.0, -10.0], [10.0, 20.0])
    assert metric.overhead == 0.0
    assert report.metric_break_even(metric, exact, disabled, 0.0) is None
    assert report.metric_break_even(metric, exact, disabled, 1.0) == 0.01
    slow = report.MetricModel(100, [0.0, 60.0], [10.0, 20.0])
    point = report.metric_break_even(slow, exact, disabled, 1.0)
    pessimistic = report.metric_break_even(slow, exact, disabled, 1.0, "pessimistic")
    optimistic = report.metric_break_even(slow, exact, disabled, 1.0, "optimistic")
    assert point is not None and pessimistic is None and optimistic is not None
    assert optimistic <= point
    assert report.metric_break_even(None, exact, disabled, 1.0) is None


def test_arm_model_uses_only_correct_hits(inputs: report.RunInputs) -> None:
    edited = changed(inputs)
    unreviewed = report.evaluate(edited).models["exact"]
    assert unreviewed.exact.hits == 0 and unreviewed.time is not None
    assert unreviewed.time.hit_values == []
    assert not report.demonstrated_benefit(unreviewed)
    model = report.evaluate(edited, all_correct(edited)).models["exact"]
    assert (model.exact.hits, model.exact.eligible) == (2, 2)
    assert (model.paraphrase.disabled, model.paraphrase.eligible) == (True, 1)
    assert model.time is not None and model.cost is not None
    assert model.time.baseline == 1000.0 and model.time.overhead == 0.0
    assert model.cost.hit_values and max(model.cost.hit_values) == 0.0
    assert report.demonstrated_benefit(model)


# --- ślepa próbka i CLI -------------------------------------------------------


def test_blind_sample_is_fixed_balanced_and_independent_of_results(
    inputs: report.RunInputs,
) -> None:
    sample = report.blind_sample(inputs)
    assert list(sample) == [f"B{i:02d}" for i in range(1, 13)]
    assert len({r.request.request_id for r in sample.values()}) == 12
    arms = [r.arm for r in sample.values()]
    assert {arm: arms.count(arm) for arm in set(arms)} == {
        "no_cache": 4,
        "exact": 4,
        "semantic": 4,
    }
    reordered = changed(inputs, rows=list(reversed(inputs.artifact.rows)))
    assert {k: r.row_id for k, r in report.blind_sample(reordered).items()} == {
        k: r.row_id for k, r in sample.items()
    }


def test_cli_review_flow(
    frozen: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    common = [
        "--run",
        str(frozen / "run.json"),
        "--protocol",
        str(frozen / "protocol.json"),
    ]
    review = ["--review-dir", str(tmp_path / "review")]
    assert report.main(["verify", *common]) == 0
    assert "Kompletność par: 0" in capsys.readouterr().out
    assert report.main(["packet", *common, *review]) == 0
    assert report.main(["blind", *common, *review]) == 0
    directory = tmp_path / "review"
    blind_text = (directory / "operator-blind.md").read_text(encoding="utf-8")
    for hidden in ("run-test/", "no_cache", "hit_exact", "Ramię:", "Sędzia"):
        assert hidden not in blind_text
    key = json.loads((directory / "blind-key.json").read_text(encoding="utf-8"))
    assert key["seed"] == protocol.BLIND_SEED and len(key["cases"]) == 12
    # Ponowne wywołanie nie nadpisuje wypełnianych plików.
    assert report.main(["blind", *common, *review]) == 1

    disputed = [
        "disputed",
        *common,
        *review,
        "--agent",
        str(directory / "agent-verdicts.json"),
        "--operator-blind",
        str(directory / "operator-blind-verdicts.json"),
    ]
    assert report.main(disputed) == 1
    assert "brak ocen agenta" in capsys.readouterr().err

    def fill(name: str) -> None:
        path = directory / name
        raw = json.loads(path.read_text(encoding="utf-8"))
        for item in raw["verdicts"]:
            item["answer"] = "correct"
            item["citations"] = item["citations"] or "supported"
            item["justification"] = "ocena testowa"
        path.write_text(json.dumps(raw), encoding="utf-8")

    fill("agent-verdicts.json")
    assert report.main(disputed) == 1
    assert "ślepą próbkę" in capsys.readouterr().err
    fill("operator-blind-verdicts.json")
    assert report.main(disputed) == 0
    fill("operator-disputed-verdicts.json")
    outputs = [
        "--output",
        str(tmp_path / "eval-report.md"),
        "--evidence-review",
        str(tmp_path / "evidence-review.md"),
    ]
    full = [
        "report",
        *common,
        *outputs,
        "--agent",
        str(directory / "agent-verdicts.json"),
        "--operator-blind",
        str(directory / "operator-blind-verdicts.json"),
        "--operator-disputed",
        str(directory / "operator-disputed-verdicts.json"),
    ]
    capsys.readouterr()
    assert report.main(full) == 0
    assert "Brak w przeglądzie" not in capsys.readouterr().out
    text = (tmp_path / "eval-report.md").read_text(encoding="utf-8")
    assert "Raport roboczy" not in text
    for heading in (
        "## Weryfikacja przebiegu",
        "## Scenariusze",
        "## Kategorie przypadków",
        "## Model opłacalności",
        "## Ograniczenia",
    ):
        assert heading in text
    assert "z konfiguracji" in text
    evidence = (tmp_path / "evidence-review.md").read_text(encoding="utf-8")
    assert EXACT_HIT in evidence and "ocena testowa" in evidence

    draft = ["report", *common, *outputs]
    paths = (tmp_path / "eval-report.md", tmp_path / "evidence-review.md")
    noted = text + "\nręczna uwaga\n"
    paths[0].write_text(noted, encoding="utf-8", newline="\n")
    assert report.main(draft) == 1
    assert "--force" in capsys.readouterr().err
    assert paths[0].read_text(encoding="utf-8") == noted
    assert paths[1].read_text(encoding="utf-8") == evidence

    # Jeden istniejący plik też blokuje zapis obu.
    paths[0].unlink()
    assert report.main(draft) == 1
    assert not paths[0].exists()
    assert paths[1].read_text(encoding="utf-8") == evidence

    capsys.readouterr()
    assert report.main([*draft, "--force"]) == 0
    assert "Rekomendacja: keep_rag_without_cache" in capsys.readouterr().out
    assert paths[1].read_text(encoding="utf-8") != evidence


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"artifact_sha256": "0" * 64}, "innego przebiegu"),
        ({"section": "blind"}, "oczekiwana sekcja"),
        ({"case": {"case_id": "run-test/exact/unknown"}}, "nieznany przypadek"),
        ({"case": {"justification": " "}}, "brak uzasadnienia"),
        ({"case": {"citations": "not_applicable"}}, "citations"),
    ],
)
def test_invalid_verdict_files_are_rejected(
    inputs: report.RunInputs,
    tmp_path: Path,
    change: dict[str, Any],
    message: str,
) -> None:
    row = inputs.rows[EXACT_HIT]
    raw = report.review_template(inputs, "evidence", {EXACT_HIT: row})
    raw["verdicts"] = [verdict(EXACT_HIT, row).model_dump(mode="json")]
    raw["verdicts"][0].update(change.get("case", {}))
    raw.update({k: v for k, v in change.items() if k != "case"})
    path = tmp_path / "verdicts.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(report.ReportError, match=message):
        report.load_review(path, "evidence", inputs, {EXACT_HIT: row})
