"""Raport eksperymentu cache odpowiedzi (S-14): kontrole, przegląd i rekomendacja.

`python -m app.evals.answer_cache_report` czyta ukończony przebieg testowy
i zamrożony protokół. Nie wywołuje modeli, sędziego, embeddingów ani bazy i nie
zmienia przebiegu.

Kryteria raportu (ziarno i rozmiar ślepej próbki, mieszanka klas powtórzeń,
parametry przedziałów) definiuje moduł protokołu. Od wersji 2 protokół zamraża je
razem z hashem tego pliku; wcześniejsze protokoły ich nie obejmują, o czym
ostrzega weryfikacja.
"""

import argparse
import hashlib
import json
import math
import random
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from app.answering.schemas import AnsweredResult, ConflictingResult
from app.evals.answer_cache import ARMS, Arm, digest
from app.evals.answer_cache_dataset import (
    CATEGORIES,
    DEFAULT_MANIFEST_PATH,
    AnswerCacheDataset,
    Scenario,
    Step,
    load_dataset,
)
from app.evals.answer_cache_protocol import (
    BLIND_SAMPLE_SIZE,
    BLIND_SEED,
    BOOTSTRAP_SAMPLES,
    BOOTSTRAP_SEED,
    EXACT_MIXES,
    INTERVAL_Z,
    PRIMARY_EXACT_MIX,
    REPEAT_SHARES,
    REPORT_CRITERIA,
    BudgetLimits,
    MeasurementRow,
    Pricing,
    ProtocolError,
    classify_hit,
    code_sha256,
    frozen_test_scenarios,
    measurement_summary,
    row_usage,
    scenarios_sha256,
    stage_plan,
)
from app.evals.answer_cache_runner import (
    DEFAULT_OUTPUT_DIR,
    MeasuredArtifact,
    check_rows,
    load_measured,
)
from app.evals.dataset import DatasetError
from app.evals.metrics import TokenUsage, check_citation_invariants

# --- stałe raportu ------------------------------------------------------------

BASELINE: Arm = "no_cache"
CACHE_ARMS: tuple[Arm, ...] = tuple(a for a in ARMS if a != BASELINE)
CHANGE_DIR = (
    Path(__file__).resolve().parents[3] / "context/changes/answer-cache-experiment"
)
NO_DATA = "brak obserwacji"
_CONTEXT_DIFFERS = "etykieta: context_differs"


class ReportError(ValueError):
    """Przebieg, protokół albo plik ocen nie pozwala zbudować raportu."""


# --- wejście i weryfikacja ----------------------------------------------------


@dataclass(frozen=True)
class RunInputs:
    dataset: AnswerCacheDataset
    protocol: dict[str, Any]
    artifact: MeasuredArtifact
    artifact_sha256: str

    @property
    def steps(self) -> dict[str, Step]:
        return {t.step_id: t for s in self.dataset.scenarios for t in s.steps}

    @property
    def scenarios(self) -> dict[str, Scenario]:
        return {s.scenario_id: s for s in self.dataset.scenarios}

    @property
    def rows(self) -> dict[str, MeasurementRow]:
        return {r.row_id: r for r in self.artifact.rows}


def _integrity_problems(
    dataset: AnswerCacheDataset,
    protocol: Mapping[str, Any],
    artifact: MeasuredArtifact,
) -> list[str]:
    """Niezgodności, przy których liczb z przebiegu nie wolno raportować."""
    body = {k: v for k, v in protocol.items() if k != "protocol_sha256"}
    if protocol.get("protocol_sha256") != digest(body):
        return ["treść protokołu nie zgadza się z jego hashem"]
    problems: list[str] = []
    frozen_criteria = protocol.get("report_criteria")
    if frozen_criteria is not None and frozen_criteria != json.loads(
        json.dumps(REPORT_CRITERIA)
    ):
        problems.append("kryteria raportu różnią się od zamrożonych w protokole")
    if artifact.mode != "run":
        problems.append(f"artefakt etapu {artifact.mode}, a nie przebieg testowy")
    if artifact.protocol_sha256 != protocol["protocol_sha256"]:
        problems.append("przebieg wskazuje inny protokół")
    expected_plan = protocol["run_order"]
    plan = [p.model_dump(mode="json") for p in artifact.plan]
    semantic = protocol["arms"]["semantic"]
    test = frozen_test_scenarios(dataset)
    checks = {
        "manifest różni się od protokołu": dataset.sha256()
        == protocol["dataset_sha256"],
        "manifest przebiegu różni się od protokołu": artifact.manifest_sha256
        == protocol["dataset_sha256"],
        "scenariusze testu różnią się od protokołu": (
            artifact.scenarios_sha256
            == protocol["split_sha256"]["test"]
            == scenarios_sha256(dataset, test)
        ),
        "plan przebiegu różni się od kolejności z protokołu": plan == expected_plan
        and expected_plan
        == [p.model_dump(mode="json") for p in stage_plan(dataset, "run")],
        "konfiguracja przebiegu różni się od protokołu": artifact.config
        == protocol["config"],
        "ustawienia ramienia semantic różnią się od protokołu": (
            artifact.semantic_threshold == semantic["threshold"]
            and artifact.approximate_hits == semantic["approximate_hits"]
        ),
        "hash przebiegu nie wynika z jego wejść": artifact.run_sha256
        == digest(
            {
                "stage": "run",
                "config": artifact.config,
                "plan": plan,
                "scenarios_sha256": artifact.scenarios_sha256,
                "protocol_sha256": artifact.protocol_sha256,
                "threshold": artifact.semantic_threshold,
                "approximate_hits": artifact.approximate_hits,
                "grid": None,
            }
        ),
    }
    problems += [message for message, passed in checks.items() if not passed]
    known = {t.step_id: s for s in test for t in s.steps}
    for row in [*artifact.rows, *artifact.discarded_rows]:
        scenario = known.get(row.request.request_id)
        if (
            scenario is None
            or scenario.scenario_id != row.scenario_id
            or row.split != "test"
            or row.arm != row.request.arm
            or row.run_id != artifact.run_id
            or row.row_id != f"{row.run_id}/{row.arm}/{row.request.request_id}"
        ):
            problems.append(f"wiersz spoza przebiegu testowego: {row.row_id}")
    return problems


def load_inputs(
    run_path: Path, protocol_path: Path, manifest_path: Path = DEFAULT_MANIFEST_PATH
) -> RunInputs:
    dataset = load_dataset(manifest_path)
    try:
        protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ReportError(f"nie można odczytać protokołu {protocol_path}: {exc}") from (
            exc
        )
    artifact = load_measured(run_path)
    try:
        problems = _integrity_problems(dataset, protocol, artifact)
    except (AttributeError, KeyError, TypeError) as exc:
        raise ReportError(f"niepełny albo nieprawidłowy protokół: {exc}") from exc
    if problems:
        raise ReportError("niezgodność z protokołem: " + "; ".join(problems))
    return RunInputs(
        dataset=dataset,
        protocol=protocol,
        artifact=artifact,
        artifact_sha256=hashlib.sha256(run_path.read_bytes()).hexdigest(),
    )


def missing_pairs(inputs: RunInputs) -> list[str]:
    """Każde żądanie planu w każdym ramieniu dokładnie raz."""
    found: dict[tuple[str, str], int] = {}
    for row in inputs.artifact.rows:
        key = (row.arm, row.request.request_id)
        found[key] = found.get(key, 0) + 1
    problems = []
    for planned in inputs.artifact.plan:
        for request_id in planned.request_ids:
            for arm in ARMS:
                count = found.get((arm, request_id), 0)
                if count != 1:
                    problems.append(
                        f"{arm}/{request_id}: wierszy {count}, oczekiwany 1"
                    )
    return problems


def limit_problems(inputs: RunInputs) -> list[str]:
    artifact = inputs.artifact
    limits = BudgetLimits.model_validate(inputs.protocol["approved_limits"])
    spend = artifact.spend
    problems = []
    if not artifact.approved_limits or any(
        found != limits for found in artifact.approved_limits
    ):
        problems.append("przebieg używał limitów innych niż zatwierdzone w protokole")
    for name, used, allowed in (
        ("wywołania modelu", spend.chat_calls, limits.max_chat_calls),
        ("wywołania sędziego", spend.judge_calls, limits.max_judge_calls),
        ("wywołania embeddingów", spend.embedding_calls, limits.max_embedding_calls),
        ("tokeny", spend.tokens, limits.max_tokens),
    ):
        if used > allowed:
            problems.append(f"przekroczony limit: {name} {used} > {allowed}")
    observed = row_usage([*artifact.rows, *artifact.discarded_rows])
    for name, recorded, spent in (
        ("wywołań modelu", observed["chat_calls"], spend.chat_calls),
        ("wywołań sędziego", observed["judge_calls"], spend.judge_calls),
        (
            "wywołań embeddingów",
            observed["retrieval_embedding_calls"]
            + observed["cache_embedding_calls"]
            + artifact.corpus_embedding_calls,
            spend.embedding_calls,
        ),
    ):
        if recorded > spent:
            problems.append(
                f"wiersze wykazują więcej {name} ({recorded}) niż rozliczenie ({spent})"
            )
    return problems


def _is_hit(row: MeasurementRow) -> bool:
    return row.request.answer_source == "cache"


def measurement_problems(inputs: RunInputs) -> tuple[list[str], dict[str, list[str]]]:
    """(problemy pomiaru, naruszenia inwariantów cache według id wiersza trafienia)."""
    artifact = inputs.artifact
    recomputed = check_rows(artifact.plan, artifact.rows, inputs.dataset)
    hit_ids = {r.row_id for r in artifact.rows if _is_hit(r)}
    general: list[str] = []
    violations: dict[str, list[str]] = {}
    for problem in dict.fromkeys([*artifact.problems, *recomputed]):
        row_id, _, message = problem.partition(": ")
        if row_id in hit_ids:
            violations.setdefault(row_id, []).append(message)
        else:
            general.append(problem)
    return general, violations


@dataclass(frozen=True)
class Verification:
    completeness: list[str]
    limits: list[str]
    measurement: list[str]
    warnings: list[str]

    @property
    def blockers(self) -> list[str]:
        return [*self.completeness, *self.limits, *self.measurement]


def verify(inputs: RunInputs) -> Verification:
    artifact = inputs.artifact
    completeness = missing_pairs(inputs)
    if artifact.finished_at is None:
        completeness.insert(
            0, f"przebieg nieukończony (stop_reason: {artifact.stop_reason})"
        )
    if artifact.pending is not None:
        completeness.append("przebieg ma nierozliczoną rezerwę żądania w toku")
    general, _ = measurement_problems(inputs)
    warnings = []
    if "report_criteria" not in inputs.protocol:
        warnings.append(
            "protokół nie zamraża kryteriów raportu ani kodu raportu; można je było"
            " zmienić po wynikach"
        )
    if artifact.prior_runs:
        warnings.append(
            "inne przebiegi tego protokołu: " + "; ".join(artifact.prior_runs)
        )
    current = code_sha256()
    drift = sorted(
        name
        for name, sha in inputs.protocol["config"]["code_sha256"].items()
        if current.get(name) != sha
    )
    if drift:
        warnings.append(
            "bieżący kod różni się od zamrożonego (przebieg zapisał hashe z"
            f" protokołu): {', '.join(drift)}"
        )
    spend = artifact.spend
    if spend.unmetered_calls:
        warnings.append(
            f"wywołania bez metadanych tokenów: {spend.unmetered_calls};"
            " koszt z tokenów jest zaniżony"
        )
    if spend.over_reservation_calls:
        warnings.append(
            f"wywołania większe niż rezerwa tokenów: {spend.over_reservation_calls}"
        )
    if artifact.resumes or artifact.discarded_rows or artifact.recovered_holds:
        warnings.append(
            f"wznowienia: {artifact.resumes}, porzucone wiersze:"
            f" {len(artifact.discarded_rows)}, niepotwierdzone rezerwy:"
            f" {len(artifact.recovered_holds)}"
        )
    return Verification(completeness, limit_problems(inputs), general, warnings)


# --- ocena automatyczna i przypadki do przeglądu ------------------------------


def _revision_sources(inputs: RunInputs, row: MeasurementRow) -> dict[str, Any]:
    revision = inputs.scenarios[row.scenario_id].revision(row.revision_id)
    return {
        inputs.dataset.chunk_id(p): p
        for p in inputs.dataset.revision_passages(revision)
    }


def citation_violations(inputs: RunInputs, row: MeasurementRow) -> list[str]:
    """Cytaty względem źródeł rewizji aktywnej przy tym żądaniu (offline)."""
    answer = row.request.answer
    if not isinstance(answer, AnsweredResult):
        return []
    sources = _revision_sources(inputs, row)
    check = check_citation_invariants(answer, {k: p.text for k, p in sources.items()})
    return check.violations + [
        f"cytat [{c.n}] wskazuje inny dokument niż fragment"
        for c in answer.citations
        if c.chunk_id in sources and sources[c.chunk_id].doc_id != c.doc_id
    ]


def _judge_labels(row: MeasurementRow) -> tuple[Any, ...] | None:
    judge = row.judge
    if judge is None:
        return None
    return (
        tuple(
            sorted((v.claim_index, v.verdict) for v in judge.citations.verdicts),
        ),
        None
        if judge.reference is None or judge.reference.output is None
        else judge.reference.output.verdict,
    )


def judge_flags(step: Step, row: MeasurementRow) -> list[str]:
    answer = row.request.answer
    if not isinstance(answer, AnsweredResult):
        return []
    judge = row.judge
    if judge is None:
        return ["judge_missing"]
    flags = []
    reference = judge.reference
    if judge.citations.judge_error or (reference and reference.judge_error):
        flags.append("judge_error")
    verdicts = {v.claim_index: v.verdict for v in judge.citations.verdicts}
    if not judge.citations.judge_error:
        if set(verdicts) != set(range(len(answer.claims))):
            flags.append("judge_incomplete")
        if "unsupported" in verdicts.values():
            flags.append("citation_unsupported")
    if step.expected.facts:
        if reference is None or (
            reference.output is None and not reference.judge_error
        ):
            flags.append("judge_incomplete")
        elif reference.output is not None and reference.output.verdict != "full":
            flags.append("reference_not_full")
    return list(dict.fromkeys(flags))


def automatic_quality(
    step: Step, row: MeasurementRow, citations_invalid: bool
) -> bool | None:
    """Ocena z etykiet i sędziego; `None`, gdy brak ważnej oceny."""
    served = row.request
    if served.status == "failed":
        return None
    if served.status != step.expected.outcome or citations_invalid:
        return False
    flags = set(judge_flags(step, row))
    if flags & {"judge_missing", "judge_error", "judge_incomplete"}:
        return None
    return not flags & {"citation_unsupported", "reference_not_full"}


@dataclass
class Case:
    row: MeasurementRow
    step: Step
    flags: list[str] = field(default_factory=list)
    # Deterministyczne powody błędnego trafienia; ocena ich nie uchyla.
    false_hit_reasons: list[str] = field(default_factory=list)
    invariant_violations: list[str] = field(default_factory=list)
    citation_violations: list[str] = field(default_factory=list)
    automatic: bool | None = None

    @property
    def hit(self) -> bool:
        return _is_hit(self.row)

    @property
    def needs_review(self) -> bool:
        return self.hit or bool(self.flags)


def _answer_signature(row: MeasurementRow) -> str:
    answer = row.request.answer
    if isinstance(answer, AnsweredResult):
        return digest(answer.model_dump(mode="json", include={"claims", "citations"}))
    return digest(None if answer is None else answer.model_dump(mode="json"))


def build_cases(inputs: RunInputs) -> dict[str, Case]:
    steps = inputs.steps
    _, violations = measurement_problems(inputs)
    by_key = {(r.arm, r.request.request_id): r for r in inputs.artifact.rows}
    cases: dict[str, Case] = {}
    for row in inputs.artifact.rows:
        step = steps[row.request.request_id]
        invalid = citation_violations(inputs, row)
        case = Case(row=row, step=step, citation_violations=invalid)
        case.automatic = automatic_quality(step, row, bool(invalid))
        if row.request.status == "failed":
            case.flags.append("failed")
        elif row.request.status != step.expected.outcome:
            case.flags.append("status_mismatch")
        case.flags += judge_flags(step, row)
        if invalid:
            case.flags.append("invalid_citation")
        if _is_hit(row):
            _check_hit(inputs, case, by_key, violations.get(row.row_id, []))
        cases[row.row_id] = case

    # Ta sama odpowiedź na to samo żądanie oceniona różnie: szum sędziego.
    groups: dict[tuple[str, str], list[Case]] = {}
    for case in cases.values():
        key = (case.row.request.request_id, _answer_signature(case.row))
        groups.setdefault(key, []).append(case)
    for group in groups.values():
        if len({_judge_labels(c.row) for c in group}) > 1:
            for case in group:
                case.flags.append("judge_inconsistent")
    # Różnica wobec bazy wymaga sprawdzenia obu stron pary.
    for case in list(cases.values()):
        base = by_key.get((BASELINE, case.row.request.request_id))
        if case.row.arm == BASELINE or base is None:
            continue
        other = cases[base.row_id]
        if case.automatic != other.automatic:
            for found in (case, other):
                if "paired_difference" not in found.flags:
                    found.flags.append("paired_difference")
    return cases


def _check_hit(
    inputs: RunInputs,
    case: Case,
    by_key: Mapping[tuple[Arm, str], MeasurementRow],
    recorded: Sequence[str],
) -> None:
    served = case.row.request
    source = by_key.get((case.row.arm, served.source_request_id))
    invariants = list(recorded)
    if case.row.arm == BASELINE:
        invariants.append("ramię bez cache zwróciło odpowiedź z cache")
    if served.decision == "hit_semantic" and (
        case.row.arm != "semantic" or not inputs.artifact.approximate_hits
    ):
        invariants.append("trafienie przybliżone wbrew konfiguracji ramienia")
    if source is None or source.scenario_id != case.row.scenario_id:
        invariants.append("brak źródłowego wykonania w tej samej sekwencji")
    else:
        if source.order >= case.row.order:
            invariants.append("źródło odpowiedzi nie jest wcześniejszym żądaniem")
        if _answer_signature(source) != _answer_signature(case.row):
            invariants.append("odpowiedź różni się od odpowiedzi źródłowej")
    case.invariant_violations = list(dict.fromkeys(invariants))
    same_context = (
        source is not None
        and source.observation.context_key is not None
        and source.observation.context_key == case.row.observation.context_key
    )
    steps = {t.step_id: t for t in inputs.scenarios[case.row.scenario_id].steps}
    verdict, reason = classify_hit(
        case.step, served.source_request_id, steps, same_context=same_context
    )
    if verdict == "confirmed_false":
        case.false_hit_reasons.append(f"etykieta: {reason}")
    elif verdict == "unclear":
        case.flags.append("label_unclear")
    case.false_hit_reasons += [f"inwariant: {v}" for v in case.invariant_violations]
    if case.citation_violations:
        case.false_hit_reasons.append("nieważny cytat w aktualnych źródłach")


# --- pliki ocen ---------------------------------------------------------------

AnswerVerdict = Literal["correct", "incorrect", "unresolved"]
CitationReview = Literal["supported", "unsupported", "unresolved", "not_applicable"]
Reviewer = Literal["agent", "operator"]
Section = Literal["evidence", "blind", "disputed"]
Outcome = Literal["correct", "incorrect", "unresolved"]
_SECTION_REVIEWER: dict[Section, Reviewer] = {
    "evidence": "agent",
    "blind": "operator",
    "disputed": "operator",
}


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ReviewVerdict(_Strict):
    case_id: str
    # `None` oznacza, że przypadku jeszcze nie oceniono.
    answer: AnswerVerdict | None = None
    citations: CitationReview | None = None
    justification: str = ""

    @property
    def outcome(self) -> Outcome:
        if self.answer == "incorrect" or self.citations == "unsupported":
            return "incorrect"
        if self.answer == "unresolved" or self.citations == "unresolved":
            return "unresolved"
        return "correct"


class ReviewFile(_Strict):
    schema_version: Literal[1] = 1
    reviewer: Reviewer
    section: Section
    run_id: str
    artifact_sha256: str
    protocol_sha256: str
    verdicts: list[ReviewVerdict]


def load_review(
    path: Path,
    section: Section,
    inputs: RunInputs,
    case_rows: Mapping[str, MeasurementRow],
) -> dict[str, ReviewVerdict]:
    """Wypełnione oceny według id wiersza; `case_rows` mapuje id przypadku."""
    try:
        review = ReviewFile.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        raise ReportError(f"nieprawidłowy plik ocen {path}: {exc}") from exc
    if review.section != section or review.reviewer != _SECTION_REVIEWER[section]:
        raise ReportError(
            f"{path}: oczekiwana sekcja {section} i recenzent"
            f" {_SECTION_REVIEWER[section]}"
        )
    if (
        review.artifact_sha256 != inputs.artifact_sha256
        or review.protocol_sha256 != inputs.protocol["protocol_sha256"]
        or review.run_id != inputs.artifact.run_id
    ):
        raise ReportError(f"{path}: oceny dotyczą innego przebiegu lub protokołu")
    found: dict[str, ReviewVerdict] = {}
    seen: set[str] = set()
    for verdict in review.verdicts:
        row = case_rows.get(verdict.case_id)
        if row is None:
            raise ReportError(f"{path}: nieznany przypadek {verdict.case_id}")
        if verdict.case_id in seen:
            raise ReportError(f"{path}: powtórzony przypadek {verdict.case_id}")
        seen.add(verdict.case_id)
        if verdict.answer is None:
            continue
        answered = isinstance(row.request.answer, AnsweredResult | ConflictingResult)
        if verdict.citations is None or (
            (verdict.citations == "not_applicable") == answered
        ):
            raise ReportError(
                f"{path}: {verdict.case_id}: pole citations musi być"
                + (
                    " supported, unsupported albo unresolved"
                    if answered
                    else " not_applicable"
                )
            )
        if not verdict.justification.strip():
            raise ReportError(f"{path}: {verdict.case_id}: brak uzasadnienia")
        found[row.row_id] = verdict
    return found


def review_template(
    inputs: RunInputs, section: Section, case_rows: Mapping[str, MeasurementRow]
) -> dict[str, Any]:
    return ReviewFile(
        reviewer=_SECTION_REVIEWER[section],
        section=section,
        run_id=inputs.artifact.run_id,
        artifact_sha256=inputs.artifact_sha256,
        protocol_sha256=inputs.protocol["protocol_sha256"],
        verdicts=[
            ReviewVerdict(
                case_id=case_id,
                citations=(
                    None
                    if isinstance(
                        row.request.answer, AnsweredResult | ConflictingResult
                    )
                    else "not_applicable"
                ),
            )
            for case_id, row in case_rows.items()
        ],
    ).model_dump(mode="json")


@dataclass(frozen=True)
class Reviews:
    """Oceny według id wiersza."""

    agent: Mapping[str, ReviewVerdict] = field(default_factory=dict)
    blind: Mapping[str, ReviewVerdict] = field(default_factory=dict)
    disputed: Mapping[str, ReviewVerdict] = field(default_factory=dict)


def operator_required(case: Case, agent: ReviewVerdict | None) -> bool:
    """Operator sprawdza błędne i sporne trafienia."""
    return case.hit and bool(
        case.false_hit_reasons
        or case.flags
        or (agent is not None and agent.outcome != "correct")
    )


@dataclass(frozen=True)
class Resolution:
    outcome: Outcome
    basis: str

    @property
    def good(self) -> bool | None:
        return {"correct": True, "incorrect": False, "unresolved": None}[self.outcome]


def resolve(case: Case, reviews: Reviews) -> Resolution:
    """Błąd deterministyczny, potem operator, potem agent; braki są nierozstrzygnięte.

    Niewymagający przeglądu świeży wiersz zachowuje ocenę automatyczną.
    """
    if case.false_hit_reasons:
        return Resolution("incorrect", "deterministycznie błędne trafienie")
    row_id = case.row.row_id
    agent = reviews.agent.get(row_id)
    operator = [
        found[row_id] for found in (reviews.blind, reviews.disputed) if row_id in found
    ]
    if case.hit and agent is None:
        return Resolution("unresolved", "brak oceny agenta")
    if operator:
        outcomes = {v.outcome for v in operator}
        if len(outcomes) > 1:
            return Resolution("unresolved", "sprzeczne oceny operatora")
        return Resolution(operator[0].outcome, "operator")
    if operator_required(case, agent):
        return Resolution("unresolved", "czeka na operatora")
    if agent is not None:
        return Resolution(agent.outcome, "agent")
    if case.needs_review:
        return Resolution("unresolved", "brak oceny agenta")
    if case.automatic is None:
        return Resolution("unresolved", "brak ważnej oceny")
    return Resolution("correct" if case.automatic else "incorrect", "etykiety i sędzia")


# --- ślepa próbka -------------------------------------------------------------


def blind_sample(inputs: RunInputs) -> dict[str, MeasurementRow]:
    """Losowanie niezależne od wyników: różne żądania, ramiona po równo.

    Kolejność wynika z hasha ziarna, hasha protokołu i identyfikatorów, więc
    ten sam plan zawsze daje te same pary (żądanie, ramię).
    """

    def rank(*parts: str) -> str:
        return digest([BLIND_SEED, inputs.protocol["protocol_sha256"], *parts])

    requests = sorted(
        (r for p in inputs.artifact.plan for r in p.request_ids),
        key=lambda request_id: rank("request", request_id),
    )[:BLIND_SAMPLE_SIZE]
    by_key = {(r.arm, r.request.request_id): r for r in inputs.artifact.rows}
    chosen = [
        by_key[(ARMS[index % len(ARMS)], request_id)]
        for index, request_id in enumerate(requests)
    ]
    chosen.sort(key=lambda r: rank("position", r.request.request_id))
    return {f"B{index:02d}": row for index, row in enumerate(chosen, 1)}


# --- pakiety dowodów ----------------------------------------------------------


def _fence(text: str) -> list[str]:
    fence = "~~~~"
    while fence in text:
        fence += "~"
    return [fence, text, fence]


def _answer_lines(row: MeasurementRow) -> list[str]:
    answer = row.request.answer
    if answer is None:
        return [f"Brak odpowiedzi (status {row.request.status})."]
    if isinstance(answer, AnsweredResult):
        lines = [f"Wynik: answered; pominięte tezy: {answer.omitted_claims}."]
        for index, claim in enumerate(answer.claims):
            lines.append(f"- teza {index} [{claim.citation}]: {claim.text}")
            if claim.code:
                lines += _fence(claim.code)
        for citation in answer.citations:
            lines.append(f"- cytat [{citation.n}] z `{citation.chunk_id}`:")
            for cited in citation.claims:
                lines.append(
                    f"  - teza {cited.claim_index},"
                    f" znaki {cited.quote_start}-{cited.quote_end}:"
                )
                lines += _fence(cited.quote)
        return lines
    if isinstance(answer, ConflictingResult):
        return [
            "Wynik: conflicting.",
            *_fence(
                json.dumps(
                    answer.model_dump(mode="json", exclude={"checked_chunks"}),
                    ensure_ascii=False,
                    indent=2,
                )
            ),
        ]
    return [f"Wynik: {answer.outcome} (powód: {answer.reason})."]


def _question_lines(inputs: RunInputs, row: MeasurementRow) -> list[str]:
    """Pytanie, kontekst, aktualne źródła i oczekiwane fakty; bez ramienia."""
    step = inputs.steps[row.request.request_id]
    scenario = inputs.scenarios[row.scenario_id]
    revision = scenario.revision(row.revision_id)
    lines = [
        f"Żądanie: `{step.step_id}`; sesja {step.session_id}; język {step.language};"
        f" kontekst {json.dumps(step.response_context, ensure_ascii=False)};"
        f" rewizja {revision.revision_id} [{revision.index_version}]:"
        f" {revision.description}",
        "",
        "Pytanie:",
        *_fence(step.question),
        "",
        "Wcześniejsze pytania sekwencji (kontekst scenariusza):",
        *(
            [
                f"- `{t.step_id}` ({t.session_id}, {t.revision_id}):"
                f" {' '.join(t.question.split())}"
                for t in scenario.steps
                if t.order < step.order
            ]
            or ["- brak"]
        ),
        "",
        "Aktualne źródła:",
    ]
    for chunk_id, passage in _revision_sources(inputs, row).items():
        lines += [f"`{chunk_id}`: {passage.title}", *_fence(passage.text)]
    lines += ["", f"Oczekiwany wynik: {step.expected.outcome}."]
    for fact in step.expected.facts:
        lines.append(f"- fakt: {fact.text}")
        lines += [f"  - dowód: {' '.join(e.quote.split())!r}" for e in fact.evidence]
    return lines


def _case_lines(inputs: RunInputs, case: Case) -> list[str]:
    row, served, step = case.row, case.row.request, case.step
    reuse = "dozwolone" if step.reuse.allowed else "zabronione"
    source_label = (
        f" z `{step.reuse.source_step_id}`" if step.reuse.source_step_id else ""
    )
    lines = [
        f"## {row.row_id}",
        "",
        f"Ramię: {row.arm}; decyzja: {served.decision} ({served.reason});"
        f" źródło: `{served.source_request_id}`; podobieństwo: {served.similarity}.",
        f"Kategoria: {step.category}; wobec: {step.relates_to}; ponowne użycie"
        f" {reuse}{source_label}: {step.reuse.reason}",
        f"Flagi: {', '.join(case.flags) or 'brak'}.",
    ]
    if case.false_hit_reasons:
        lines.append(
            "Deterministycznie błędne trafienie: " + "; ".join(case.false_hit_reasons)
        )
    if case.citation_violations:
        lines.append("Błędy cytatów: " + "; ".join(case.citation_violations))
    lines += ["", *_question_lines(inputs, row), "", "Odpowiedź:", *_answer_lines(row)]
    if case.hit:
        source = next(
            (
                r
                for r in inputs.artifact.rows
                if r.arm == row.arm and r.request.request_id == served.source_request_id
            ),
            None,
        )
        lines += ["", "Odpowiedź źródłowa:"]
        if source is None:
            lines.append("Brak wiersza źródłowego.")
        else:
            same = source.observation.context_key == row.observation.context_key
            lines += [
                f"`{source.row_id}`, rewizja {source.revision_id}, ten sam klucz"
                f" kontekstu: {'tak' if same else 'nie'}. Pytanie źródłowe:",
                *_fence(inputs.steps[served.source_request_id].question),
                *_answer_lines(source),
            ]
    if row.judge is not None:
        lines += ["", "Sędzia (nie widział ramienia):"]
        if row.judge.citations.judge_error:
            lines.append(f"- błąd cytatów: {row.judge.citations.judge_error}")
        lines += [
            f"- teza {v.claim_index}: {v.verdict}. {v.reasoning}"
            for v in row.judge.citations.verdicts
        ]
        reference = row.judge.reference
        if reference is not None:
            lines.append(
                f"- referencja: błąd {reference.judge_error}"
                if reference.output is None
                else f"- referencja: {reference.output.verdict}."
                f" {reference.output.reasoning}"
            )
    return [*lines, ""]


def _header(inputs: RunInputs, title: str) -> list[str]:
    return [
        f"# {title}",
        "",
        f"Przebieg `{inputs.artifact.run_id}`; artefakt sha256"
        f" `{inputs.artifact_sha256}`; protokół"
        f" `{inputs.protocol['protocol_sha256']}`.",
        "",
    ]


def _write_new(files: Mapping[Path, str]) -> None:
    """Nie nadpisuje: w plikach ocen może już być praca recenzenta."""
    existing = [str(path) for path in files if path.exists()]
    if existing:
        raise ReportError(f"pliki już istnieją: {', '.join(existing)}")
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def _require_complete(inputs: RunInputs) -> None:
    if inputs.artifact.finished_at is None or missing_pairs(inputs):
        raise ReportError(
            "przegląd wymaga ukończonego przebiegu ze wszystkimi parami; wznów"
            " przebieg tym samym protokołem"
        )


def write_evidence_packet(inputs: RunInputs, directory: Path) -> list[Path]:
    _require_complete(inputs)
    cases = {k: c for k, c in build_cases(inputs).items() if c.needs_review}
    lines = _header(inputs, "Pakiet dowodów dla agenta")
    lines += [
        f"Przypadki: {len(cases)} (wszystkie trafienia i przypadki sporne). Plik nie"
        " zawiera ocen agenta; wpisuje się je w `agent-verdicts.json`.",
        "",
    ]
    for case in cases.values():
        lines += _case_lines(inputs, case)
    files = {
        directory / "agent-evidence.md": "\n".join(lines),
        directory / "agent-verdicts.json": _json_text(
            review_template(inputs, "evidence", {k: c.row for k, c in cases.items()})
        ),
    }
    _write_new(files)
    return list(files)


def write_blind_sample(inputs: RunInputs, directory: Path) -> list[Path]:
    _require_complete(inputs)
    sample = blind_sample(inputs)
    lines = _header(inputs, "Ślepa próbka dla operatora")
    lines += [
        f"{len(sample)} odpowiedzi; ziarno `{BLIND_SEED}`. Ramię i decyzja cache są"
        " ukryte. Przed zapisaniem ocen nie otwieraj `blind-key.json`, artefaktu"
        " przebiegu ani pakietu agenta.",
        "Oceń poprawność względem pytania, aktualnych źródeł i faktów (także to,"
        " czy odmowa jest właściwa) oraz wsparcie cytatów.",
        "",
    ]
    for case_id, row in sample.items():
        lines += [
            f"## {case_id}",
            "",
            *_question_lines(inputs, row),
            "",
            "Odpowiedź:",
            *_answer_lines(row),
            "",
        ]
    files = {
        directory / "operator-blind.md": "\n".join(lines),
        directory / "operator-blind-verdicts.json": _json_text(
            review_template(inputs, "blind", sample)
        ),
        directory / "blind-key.json": _json_text(
            {
                "seed": BLIND_SEED,
                "artifact_sha256": inputs.artifact_sha256,
                "cases": {
                    case_id: {"row_id": row.row_id, "arm": row.arm}
                    for case_id, row in sample.items()
                },
            }
        ),
    }
    _write_new(files)
    return list(files)


def write_disputed_packet(
    inputs: RunInputs, directory: Path, agent_path: Path, blind_path: Path
) -> list[Path]:
    """Po ocenach agenta i po ślepej próbce, bo ten pakiet odsłania ramiona."""
    _require_complete(inputs)
    cases = build_cases(inputs)
    agent = load_review(
        agent_path,
        "evidence",
        inputs,
        {k: c.row for k, c in cases.items()},
    )
    pending = [k for k, c in cases.items() if c.needs_review and k not in agent]
    if pending:
        raise ReportError(
            f"brak ocen agenta dla {len(pending)} przypadków, np. {pending[0]}"
        )
    sample = blind_sample(inputs)
    blind = load_review(blind_path, "blind", inputs, sample)
    if len(blind) != len(sample):
        raise ReportError(
            "najpierw uzupełnij całą ślepą próbkę: pakiet spornych odsłania ramiona"
        )
    required = {k: c for k, c in cases.items() if operator_required(c, agent.get(k))}
    lines = _header(inputs, "Błędne i sporne trafienia dla operatora")
    lines += [f"Przypadki: {len(required)}.", ""]
    for row_id, case in required.items():
        verdict = agent[row_id]
        lines += _case_lines(inputs, case)
        lines += [
            f"Ocena agenta: {verdict.answer}, cytaty {verdict.citations}."
            f" {verdict.justification}",
            "",
        ]
    files = {
        directory / "operator-disputed.md": "\n".join(lines),
        directory / "operator-disputed-verdicts.json": _json_text(
            review_template(inputs, "disputed", {k: c.row for k, c in required.items()})
        ),
    }
    _write_new(files)
    return list(files)


def load_reviews(
    inputs: RunInputs,
    cases: Mapping[str, Case],
    agent: Path | None,
    blind: Path | None,
    disputed: Path | None,
) -> Reviews:
    rows = {k: c.row for k, c in cases.items()}
    if blind is not None:
        _require_complete(inputs)
    sample = {} if blind is None else blind_sample(inputs)
    return Reviews(
        agent={} if agent is None else load_review(agent, "evidence", inputs, rows),
        blind={} if blind is None else load_review(blind, "blind", inputs, sample),
        disputed=(
            {} if disputed is None else load_review(disputed, "disputed", inputs, rows)
        ),
    )


# --- metryki ------------------------------------------------------------------


def ratio(numerator: int, denominator: int) -> str:
    if denominator == 0:
        return f"{NO_DATA} (0/0)"
    return f"{numerator}/{denominator} ({numerator / denominator:.1%})"


def wilson(successes: int, total: int) -> tuple[float, float] | None:
    """Przedział Wilsona 95%; zakłada niezależne próby, czego sekwencje nie dają."""
    if total == 0:
        return None
    share = successes / total
    scale = 1 + INTERVAL_Z**2 / total
    centre = (share + INTERVAL_Z**2 / (2 * total)) / scale
    variance = share * (1 - share) / total + INTERVAL_Z**2 / (4 * total**2)
    half = INTERVAL_Z * math.sqrt(variance) / scale
    return max(0.0, centre - half), min(1.0, centre + half)


def _interval(successes: int, total: int) -> str:
    found = wilson(successes, total)
    return NO_DATA if found is None else f"{found[0]:.0%}-{found[1]:.0%}"


def frozen_pricing(protocol: Mapping[str, Any]) -> Pricing | None:
    raw = dict(protocol.get("pricing") or {})
    if raw.pop("status", None) != "provided":
        return None
    return Pricing.model_validate(raw)


def token_cost(
    pricing: Pricing | None, model: str, calls: int, tokens: TokenUsage | None
) -> float | None:
    """Koszt z tokenów jednego etapu; bez wywołań 0, bez danych `None`."""
    if calls == 0:
        return 0.0
    if pricing is None or tokens is None or model not in pricing.models:
        return None
    rate = pricing.models[model]
    return (
        tokens.input_tokens * rate.input_per_million
        + tokens.output_tokens * rate.output_per_million
    ) / 1_000_000


def _chat_cost(inputs: RunInputs, row: MeasurementRow) -> float | None:
    return token_cost(
        frozen_pricing(inputs.protocol),
        inputs.protocol["config"]["models"]["chat_model"],
        row.request.usage.chat_calls,
        row.request.usage.chat_tokens,
    )


def _judge_cost(inputs: RunInputs, row: MeasurementRow) -> float | None:
    if row.judge is None:
        return 0.0
    if row.judge.calls and not row.judge.metadata_complete:
        # Częściowe tokeny zaniżyłyby koszt.
        return None
    return token_cost(
        frozen_pricing(inputs.protocol),
        inputs.protocol["config"]["models"]["judge_model"],
        row.judge.calls,
        row.judge.tokens,
    )


def _total(values: Sequence[float | None]) -> dict[str, Any]:
    """Suma znanych kosztów; braki są policzone, a nie uzupełnione."""
    known = [v for v in values if v is not None]
    return {
        "known_sum": sum(known) if known else None,
        "rows": len(values),
        "rows_without_cost": len(values) - len(known),
    }


def arm_metrics(
    inputs: RunInputs,
    cases: Mapping[str, Case],
    resolutions: Mapping[str, Resolution],
    arm: Arm,
) -> dict[str, Any]:
    own = [c for c in cases.values() if c.row.arm == arm]
    rows = [c.row for c in own]
    hits = [c for c in own if c.hit]

    def outcome(case: Case) -> Outcome:
        return resolutions[case.row.row_id].outcome

    false_hits = [c for c in hits if outcome(c) == "incorrect"]
    incompatible = [c for c in own if not c.step.reuse.allowed]
    allowed = [c for c in own if c.step.reuse.allowed]
    fallbacks: dict[str, int] = {}
    stores: dict[str, int] = {}
    for row in rows:
        if arm != BASELINE and not _is_hit(row):
            fallbacks[row.request.reason] = fallbacks.get(row.request.reason, 0) + 1
            stores[row.request.store_status] = (
                stores.get(row.request.store_status, 0) + 1
            )
    # Rozgrzanie: świeże wykonania, które zapełniły cache.
    fills = [
        r
        for r in rows
        if not _is_hit(r) and r.request.store_status.startswith("stored")
    ]
    reused = {r.request.source_request_id for r in rows if _is_hit(r)}
    supported = judged = 0
    references = {"full": 0, "partial": 0, "incorrect": 0}
    for case in own:
        judge = case.row.judge
        answer = case.row.request.answer
        if judge is None or not isinstance(answer, AnsweredResult):
            continue
        if not judge.citations.judge_error:
            verdicts = {v.claim_index: v.verdict for v in judge.citations.verdicts}
            judged += len(answer.claims)
            supported += sum(
                verdicts.get(i) == "supported" for i in range(len(answer.claims))
            )
        if judge.reference and judge.reference.output:
            references[judge.reference.output.verdict] += 1
    refusals = [c for c in own if c.step.expected.outcome == "abstained"]
    return {
        "requests": len(own),
        "hits": len(hits),
        "hits_exact": sum(c.row.request.decision == "hit_exact" for c in hits),
        "hits_semantic": sum(c.row.request.decision == "hit_semantic" for c in hits),
        "allowed_requests": len(allowed),
        "allowed_hits": sum(c.hit for c in allowed),
        "false_hits": len(false_hits),
        "deterministic_false_hits": sum(bool(c.false_hit_reasons) for c in hits),
        "unresolved_hits": sum(outcome(c) == "unresolved" for c in hits),
        "correct_hits": sum(outcome(c) == "correct" for c in hits),
        "incompatible_requests": len(incompatible),
        "false_hits_on_incompatible": sum(c in false_hits for c in incompatible),
        "unresolved_hits_on_incompatible": sum(
            c.hit and outcome(c) == "unresolved" for c in incompatible
        ),
        "isolation_violations": sum(
            bool(c.invariant_violations) or _CONTEXT_DIFFERS in c.false_hit_reasons
            for c in hits
        ),
        "invalid_citation_hits": sum(bool(c.citation_violations) for c in hits),
        "invalid_citation_rows": sum(bool(c.citation_violations) for c in own),
        "unresolved_cases": sum(outcome(c) == "unresolved" for c in own),
        "correct": sum(outcome(c) == "correct" for c in own),
        "incorrect": sum(outcome(c) == "incorrect" for c in own),
        "outcome_matches": sum(
            c.row.request.status == c.step.expected.outcome for c in own
        ),
        "expected_refusals": len(refusals),
        "kept_refusals": sum(c.row.request.status == "abstained" for c in refusals),
        "judge_supported_claims": supported,
        "judge_claims": judged,
        "judge_reference": references,
        "failed_rows": sum(r.request.status == "failed" for r in rows),
        "fallback_reasons": dict(sorted(fallbacks.items())),
        "store_statuses": dict(sorted(stores.items())),
        "retrieval_fallbacks": sum(
            bool(r.request.retrieval and r.request.retrieval.fallback_reason)
            for r in rows
        ),
        "embedding_errors": sum(r.request.embedding_error is not None for r in rows),
        "usage": measurement_summary(rows).get(arm),
        "chat_cost": _total([_chat_cost(inputs, r) for r in rows]),
        "judge_cost": _total([_judge_cost(inputs, r) for r in rows]),
        "warmup": {
            "fills": len(fills),
            "fills_never_reused": sum(
                r.request.request_id not in reused for r in fills
            ),
            "chat_cost": _total([_chat_cost(inputs, r) for r in fills]),
            "chat_calls": sum(r.request.usage.chat_calls for r in fills),
            "time_ms": sum(r.request.latency_ms for r in fills),
        },
    }


PairKind = Literal["improvement", "regression", "both_good", "both_bad", "incomplete"]


def pair_kind(baseline: bool | None, variant: bool | None) -> PairKind:
    if baseline is None or variant is None:
        return "incomplete"
    if baseline == variant:
        return "both_good" if variant else "both_bad"
    return "improvement" if variant else "regression"


def uneven_pair(
    base: Case, variant: Case, resolutions: Mapping[str, Resolution]
) -> bool:
    """Różne odpowiedzi rozstrzygnięte różnie, z operatorem tylko po jednej stronie.

    Błąd deterministyczny nie zależy od miary oceniającego, więc nie czyni pary
    nierówną.
    """
    first, second = (resolutions[c.row.row_id] for c in (base, variant))
    return (
        first.good != second.good
        and (first.basis == "operator") != (second.basis == "operator")
        and not base.false_hit_reasons
        and not variant.false_hit_reasons
        and _answer_signature(base.row) != _answer_signature(variant.row)
    )


def paired(
    cases: Mapping[str, Case],
    goods: Mapping[str, bool | None],
    arm: Arm,
    resolutions: Mapping[str, Resolution] | None = None,
) -> dict[str, list[str]]:
    """Z `resolutions` para oceniona nierówną miarą jest niepełna."""
    base = {
        c.row.request.request_id: k for k, c in cases.items() if c.row.arm == BASELINE
    }
    found: dict[str, list[str]] = {
        kind: []
        for kind in (
            "improvement",
            "regression",
            "both_good",
            "both_bad",
            "incomplete",
        )
    }
    for row_id, case in cases.items():
        if case.row.arm != arm:
            continue
        request_id = case.row.request.request_id
        other = base.get(request_id)
        kind = pair_kind(None if other is None else goods[other], goods[row_id])
        if (
            resolutions is not None
            and other is not None
            and uneven_pair(cases[other], case, resolutions)
        ):
            kind = "incomplete"
        found[kind].append(request_id)
    return found


# --- model opłacalności -------------------------------------------------------


def bootstrap_mean(values: Sequence[float]) -> tuple[float, float] | None:
    """Percentylowy przedział 95% średniej ze stałym ziarnem."""
    if not values:
        return None
    generator = random.Random(BOOTSTRAP_SEED)
    means = sorted(
        math.fsum(generator.choices(values, k=len(values))) / len(values)
        for _ in range(BOOTSTRAP_SAMPLES)
    )
    return (
        means[int(0.025 * (len(means) - 1))],
        means[math.ceil(0.975 * (len(means) - 1))],
    )


def _mean(values: Sequence[float]) -> float | None:
    return math.fsum(values) / len(values) if values else None


@dataclass(frozen=True)
class HitRate:
    """Udział trafień w klasie powtórzeń z dozwolonym ponownym użyciem."""

    hits: int
    eligible: int
    # `True`: zero wynika z budowy lub konfiguracji ramienia, nie z pomiaru.
    disabled: bool = False

    @property
    def point(self) -> float | None:
        if self.disabled:
            return 0.0
        return self.hits / self.eligible if self.eligible else None

    def bound(self, upper: bool) -> float | None:
        if self.disabled:
            return 0.0
        found = wilson(self.hits, self.eligible)
        return None if found is None else found[1 if upper else 0]


def mixed_rate(
    exact: float | None, paraphrase: float | None, exact_mix: float
) -> float | None:
    parts = [(exact_mix, exact), (1 - exact_mix, paraphrase)]
    if any(weight > 0 and value is None for weight, value in parts):
        return None
    return sum(weight * (value or 0.0) for weight, value in parts)


def expected_value(
    miss: float, hit: float | None, rate: float | None, share: float
) -> float | None:
    """Średnia na żądanie: nietrafienie minus udział trafień razy oszczędność.

    Udział `1 - share` to pierwsze wystąpienia: nietrafienia, które rozgrzewają
    cache i płacą jego narzut.
    """
    if rate is None:
        return None
    if share * rate == 0:
        return miss
    if hit is None:
        return None
    return miss - share * rate * (miss - hit)


def break_even(
    baseline: float, miss: float, hit: float | None, rate: float | None
) -> float | None:
    """Najmniejszy udział powtórzeń (krok 1%) z wynikiem poniżej bazy."""
    for percent in range(1, 101):
        value = expected_value(miss, hit, rate, percent / 100)
        if value is not None and value < baseline - 1e-12:
            return percent / 100
    return None


@dataclass(frozen=True)
class MetricModel:
    """Parametry jednej miary (czas albo koszt) jednego ramienia."""

    baseline: float
    paired_deltas: list[float]
    hit_values: list[float]

    @property
    def overhead(self) -> float | None:
        """Cache nie przyspiesza generacji: ujemną średnią różnicę traktuje jak 0."""
        found = _mean(self.paired_deltas)
        return None if found is None else max(0.0, found)

    def scenario(
        self,
        bound: Literal["point", "pessimistic", "optimistic"],
    ) -> tuple[float, float | None] | None:
        """(wartość nietrafienia, wartość trafienia)."""
        overhead = self.overhead
        interval = bootstrap_mean(self.paired_deltas)
        if overhead is None or interval is None:
            return None
        hit = _mean(self.hit_values)
        if bound == "pessimistic":
            overhead = max(0.0, interval[1])
            hit = max(self.hit_values, default=None)
        elif bound == "optimistic":
            overhead = max(0.0, interval[0])
            hit = min(self.hit_values, default=None)
        return self.baseline + overhead, hit


def metric_break_even(
    model: MetricModel | None,
    exact: HitRate,
    paraphrase: HitRate,
    exact_mix: float,
    bound: Literal["point", "pessimistic", "optimistic"] = "point",
) -> float | None:
    if model is None:
        return None
    values = model.scenario(bound)
    if values is None:
        return None
    if bound == "point":
        rate = mixed_rate(exact.point, paraphrase.point, exact_mix)
    else:
        upper = bound == "optimistic"
        rate = mixed_rate(exact.bound(upper), paraphrase.bound(upper), exact_mix)
    return break_even(model.baseline, values[0], values[1], rate)


@dataclass(frozen=True)
class ArmModel:
    arm: Arm
    exact: HitRate
    paraphrase: HitRate
    time: MetricModel | None
    cost: MetricModel | None
    cost_note: str | None


def arm_model(
    inputs: RunInputs,
    cases: Mapping[str, Case],
    resolutions: Mapping[str, Resolution],
    arm: Arm,
) -> ArmModel:
    """Trafienia i ich wartości tylko z trafień rozstrzygniętych jako poprawne."""
    own = [c for c in cases.values() if c.row.arm == arm]
    base = {
        c.row.request.request_id: c.row
        for c in cases.values()
        if c.row.arm == BASELINE and c.row.request.status != "failed"
    }
    correct = [
        c for c in own if c.hit and resolutions[c.row.row_id].outcome == "correct"
    ]
    misses = [
        c.row
        for c in own
        if not c.hit
        and c.row.request.status != "failed"
        and c.row.request.request_id in base
    ]

    def rate(category: str, disabled: bool) -> HitRate:
        eligible = [
            c for c in own if c.step.category == category and c.step.reuse.allowed
        ]
        return HitRate(
            sum(c in correct for c in eligible), len(eligible), disabled=disabled
        )

    approximate = arm == "semantic" and inputs.artifact.approximate_hits
    time = None
    if base:
        time = MetricModel(
            baseline=math.fsum(r.request.latency_ms for r in base.values()) / len(base),
            paired_deltas=[
                r.request.latency_ms - base[r.request.request_id].request.latency_ms
                for r in misses
            ],
            hit_values=[c.row.request.latency_ms for c in correct],
        )
    costs = {r.row_id: _chat_cost(inputs, r) for r in [*base.values(), *misses]}
    costs |= {c.row.row_id: _chat_cost(inputs, c.row) for c in correct}
    cost = None
    cost_note = None
    if not base or any(v is None for v in costs.values()):
        cost_note = "brak stawek albo tokenów części wierszy; kosztu nie uzupełniono"
    elif inputs.artifact.spend.unmetered_calls:
        cost_note = "są wywołania bez metadanych tokenów; modelu kosztu nie liczono"
    else:

        def known(row: MeasurementRow) -> float:
            value = costs[row.row_id]
            assert value is not None
            return value

        cost = MetricModel(
            baseline=math.fsum(known(r) for r in base.values()) / len(base),
            paired_deltas=[
                known(r) - known(base[r.request.request_id]) for r in misses
            ],
            hit_values=[known(c.row) for c in correct],
        )
    return ArmModel(
        arm=arm,
        exact=rate("exact_repeat", False),
        paraphrase=rate("paraphrase", not approximate),
        time=time,
        cost=cost,
        cost_note=cost_note,
    )


# --- rekomendacja -------------------------------------------------------------

ArmDecision = Literal[
    "excluded_isolation_violation",
    "no_basis_to_recommend_semantic",
    "blocked",
    "insufficient_evidence",
    "may_be_considered",
]


@dataclass(frozen=True)
class ArmRecommendation:
    arm: Arm
    decision: ArmDecision
    reasons: list[str]


def demonstrated_benefit(model: ArmModel) -> bool:
    """Reguła protokołu: oczekiwany czas albo koszt poniżej bazy (mieszanka główna)."""
    return any(
        metric_break_even(metric, model.exact, model.paraphrase, PRIMARY_EXACT_MIX)
        is not None
        for metric in (model.time, model.cost)
    )


def recommend_arm(
    arm: Arm,
    metrics: Mapping[str, Any],
    *,
    approximate_hits: bool,
    benefit: bool,
    run_blockers: Sequence[str],
) -> ArmRecommendation:
    blocking = []
    if metrics["false_hits"]:
        blocking.append(f"potwierdzone błędne trafienia: {metrics['false_hits']}")
    if metrics["invalid_citation_hits"]:
        blocking.append(
            f"trafienia z nieważnym cytatem: {metrics['invalid_citation_hits']}"
        )
    insufficient = list(run_blockers)
    if metrics["unresolved_hits"]:
        insufficient.append(
            f"nierozstrzygnięte trafienia: {metrics['unresolved_hits']}"
        )
    if metrics["unresolved_cases"] > metrics["unresolved_hits"]:
        insufficient.append(
            "inne nierozstrzygnięte przypadki ramienia:"
            f" {metrics['unresolved_cases'] - metrics['unresolved_hits']}"
        )
    if not benefit:
        insufficient.append("nie wykazano korzyści w czasie ani koszcie")
    reasons = [*blocking, *insufficient]
    decision: ArmDecision
    if metrics["isolation_violations"]:
        decision = "excluded_isolation_violation"
        reasons.insert(
            0, f"naruszenia inwariantów izolacji: {metrics['isolation_violations']}"
        )
    elif arm == "semantic" and not approximate_hits:
        decision = "no_basis_to_recommend_semantic"
        reasons.insert(
            0,
            "kalibracja nie wskazała bezpiecznego progu: trafienia przybliżone były"
            " wyłączone, więc przebieg nie mierzy cache semantycznego",
        )
    elif blocking:
        decision = "blocked"
    elif insufficient:
        decision = "insufficient_evidence"
    else:
        decision = "may_be_considered"
    return ArmRecommendation(arm, decision, reasons)


def overall_recommendation(found: Sequence[ArmRecommendation]) -> str:
    eligible = [r.arm for r in found if r.decision == "may_be_considered"]
    if not eligible:
        return "keep_rag_without_cache"
    return "consider_cache:" + ",".join(eligible)


@dataclass(frozen=True)
class Evaluation:
    verification: Verification
    cases: dict[str, Case]
    reviews: Reviews
    resolutions: dict[str, Resolution]
    metrics: dict[Arm, dict[str, Any]]
    models: dict[Arm, ArmModel]
    review_gaps: list[str]
    recommendations: list[ArmRecommendation]
    overall: str


def evaluate(inputs: RunInputs, reviews: Reviews | None = None) -> Evaluation:
    active = reviews or Reviews()
    verification = verify(inputs)
    cases = build_cases(inputs)
    resolutions = {k: resolve(c, active) for k, c in cases.items()}
    metrics = {a: arm_metrics(inputs, cases, resolutions, a) for a in ARMS}
    models = {a: arm_model(inputs, cases, resolutions, a) for a in CACHE_ARMS}
    gaps = []
    agent_pending = sum(
        c.needs_review and k not in active.agent for k, c in cases.items()
    )
    if agent_pending:
        gaps.append(f"brak ocen agenta: {agent_pending}")
    if verification.completeness:
        gaps.append("ślepej próbki nie można sprawdzić bez kompletnych par")
    else:
        sample = blind_sample(inputs)
        missing = sum(r.row_id not in active.blind for r in sample.values())
        if missing:
            gaps.append(f"ślepa próbka operatora niepełna: brak {missing}")
    operator_pending = sum(
        operator_required(c, active.agent.get(k))
        and k not in active.blind
        and k not in active.disputed
        for k, c in cases.items()
    )
    if operator_pending:
        gaps.append(
            f"błędne i sporne trafienia bez oceny operatora: {operator_pending}"
        )
    run_blockers = []
    if verification.blockers:
        run_blockers.append(
            f"przebieg ma {len(verification.blockers)} problemów weryfikacji"
        )
    if metrics[BASELINE]["unresolved_cases"]:
        run_blockers.append(
            f"nierozstrzygnięte przypadki bazy: {metrics[BASELINE]['unresolved_cases']}"
        )
    run_blockers += gaps
    recommendations = [
        recommend_arm(
            arm,
            metrics[arm],
            approximate_hits=inputs.artifact.approximate_hits,
            benefit=demonstrated_benefit(models[arm]),
            run_blockers=run_blockers,
        )
        for arm in CACHE_ARMS
    ]
    return Evaluation(
        verification=verification,
        cases=cases,
        reviews=active,
        resolutions=resolutions,
        metrics=metrics,
        models=models,
        review_gaps=gaps,
        recommendations=recommendations,
        overall=overall_recommendation(recommendations),
    )


# --- render -------------------------------------------------------------------


def _table(header: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    return [
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
        *("| " + " | ".join(str(v) for v in row) + " |" for row in rows),
        "",
    ]


def _money(value: float | None) -> str:
    return NO_DATA if value is None else f"{value:.6f}"


def _cost_cell(total: Mapping[str, Any]) -> str:
    text = _money(total["known_sum"])
    if total["rows_without_cost"]:
        text += (
            f" (niepełne: brak {total['rows_without_cost']}/{total['rows']} wierszy)"
        )
    return text


def _ms(value: float | None) -> str:
    return NO_DATA if value is None else f"{value:.0f}"


def _share(value: float | None) -> str:
    return "brak progu" if value is None else f"{value:.0%}"


def _counts(values: Mapping[str, int]) -> str:
    return ", ".join(f"{k}={v}" for k, v in values.items()) or "brak"


_DECISION_TEXT = {
    "excluded_isolation_violation": "wariant wykluczony (naruszenie izolacji)",
    "no_basis_to_recommend_semantic": "brak podstaw do rekomendacji",
    "blocked": "rekomendacja zablokowana",
    "insufficient_evidence": "niewystarczające dowody",
    "may_be_considered": "można rozważyć (nie jest to decyzja o wdrożeniu)",
}


def _recommendation_lines(evaluation: Evaluation) -> list[str]:
    overall = (
        "zachować RAG bez cache"
        if evaluation.overall == "keep_rag_without_cache"
        else "można rozważyć: " + evaluation.overall.partition(":")[2]
    )
    lines = ["## Rekomendacja", "", f"**{overall}** (`{evaluation.overall}`).", ""]
    if evaluation.review_gaps:
        lines += [
            "Raport roboczy: przegląd dowodów jest niepełny ("
            + "; ".join(evaluation.review_gaps)
            + ").",
            "",
        ]
    for found in evaluation.recommendations:
        lines.append(f"- {found.arm}: {_DECISION_TEXT[found.decision]}.")
        lines += [f"  - {reason}" for reason in found.reasons]
    return [
        *lines,
        "",
        "Decyzję o ewentualnym wdrożeniu podejmuje człowiek. Eksperyment nie zmienia"
        " produktu.",
        "",
    ]


def _verification_lines(inputs: RunInputs, evaluation: Evaluation) -> list[str]:
    artifact, found = inputs.artifact, evaluation.verification
    limits = inputs.protocol["approved_limits"]
    spend = artifact.spend
    lines = [
        "## Weryfikacja przebiegu",
        "",
        "Hash protokołu, manifest, plan, konfiguracja i hash przebiegu: zgodne"
        " (niezgodność zatrzymuje raport).",
        f"Wiersze: {len(artifact.rows)}; porzucone: {len(artifact.discarded_rows)};"
        f" wznowienia: {artifact.resumes}.",
        "",
        *_table(
            ["Limit", "Użycie", "Zatwierdzone"],
            [
                ["wywołania modelu", spend.chat_calls, limits["max_chat_calls"]],
                ["wywołania sędziego", spend.judge_calls, limits["max_judge_calls"]],
                [
                    "wywołania embeddingów",
                    spend.embedding_calls,
                    limits["max_embedding_calls"],
                ],
                ["tokeny", spend.tokens, limits["max_tokens"]],
            ],
        ),
    ]
    for title, problems in (
        ("Kompletność par", found.completeness),
        ("Limity", found.limits),
        ("Problemy pomiaru", found.measurement),
        ("Uwagi", found.warnings),
    ):
        lines.append(f"{title}: {'bez uwag' if not problems else ''}".rstrip())
        lines += [f"- {problem}" for problem in problems]
        lines.append("")
    return lines


def _metric_lines(inputs: RunInputs, evaluation: Evaluation) -> list[str]:
    metrics = evaluation.metrics
    approximate = inputs.artifact.approximate_hits

    def row(label: str, render: Any, arms: Sequence[Arm] = ARMS) -> list[str]:
        return [label, *(render(metrics[a]) for a in arms)]

    lines = ["## Trafienia i błędne ponowne użycia", ""]
    lines += _table(
        ["Miara", *CACHE_ARMS],
        [
            row(label, render, CACHE_ARMS)
            for label, render in (
                (
                    "trafienia / wszystkie żądania",
                    lambda m: ratio(m["hits"], m["requests"]),
                ),
                (
                    "w tym dokładne / przybliżone",
                    lambda m: f"{m['hits_exact']} / {m['hits_semantic']}",
                ),
                (
                    "trafienia / żądania z dozwolonym użyciem",
                    lambda m: ratio(m["allowed_hits"], m["allowed_requests"]),
                ),
                (
                    "potwierdzone błędne / trafienia",
                    lambda m: ratio(m["false_hits"], m["hits"]),
                ),
                (
                    "w tym wykryte deterministycznie",
                    lambda m: m["deterministic_false_hits"],
                ),
                (
                    "błędne / przypadki niezgodne",
                    lambda m: ratio(
                        m["false_hits_on_incompatible"], m["incompatible_requests"]
                    ),
                ),
                (
                    "przedział 95% błędnych / trafienia",
                    lambda m: _interval(m["false_hits"], m["hits"]),
                ),
                (
                    "przedział 95% błędnych / niezgodne",
                    lambda m: _interval(
                        m["false_hits_on_incompatible"], m["incompatible_requests"]
                    ),
                ),
                (
                    "nierozstrzygnięte trafienia / trafienia",
                    lambda m: ratio(m["unresolved_hits"], m["hits"]),
                ),
                ("naruszenia izolacji", lambda m: m["isolation_violations"]),
                (
                    "trafienia z nieważnym cytatem",
                    lambda m: m["invalid_citation_hits"],
                ),
                (
                    "fallbacki (świeży RAG) / żądania",
                    lambda m: ratio(m["requests"] - m["hits"], m["requests"]),
                ),
                ("powody fallbacków", lambda m: _counts(m["fallback_reasons"])),
                ("zapis po fallbacku", lambda m: _counts(m["store_statuses"])),
                ("błędy embeddingu cache", lambda m: m["embedding_errors"]),
            )
        ],
    )
    if not approximate:
        lines += [
            "Trafienia przybliżone były wyłączone przez zamrożony protokół. Zero"
            " trafień parafraz w ramieniu semantic wynika z konfiguracji i nie jest"
            " pomiarem cache semantycznego.",
            "",
        ]
    lines += ["## Jakość odpowiedzi i cytatów", ""]
    lines += _table(
        ["Miara", *ARMS],
        [
            row(label, render)
            for label, render in (
                (
                    "poprawne po rozstrzygnięciu",
                    lambda m: ratio(m["correct"], m["requests"]),
                ),
                ("błędne", lambda m: ratio(m["incorrect"], m["requests"])),
                (
                    "nierozstrzygnięte",
                    lambda m: ratio(m["unresolved_cases"], m["requests"]),
                ),
                (
                    "status zgodny z oczekiwanym",
                    lambda m: ratio(m["outcome_matches"], m["requests"]),
                ),
                (
                    "zachowane oczekiwane odmowy",
                    lambda m: ratio(m["kept_refusals"], m["expected_refusals"]),
                ),
                (
                    "tezy ze wsparciem wg sędziego",
                    lambda m: ratio(m["judge_supported_claims"], m["judge_claims"]),
                ),
                ("referencja wg sędziego", lambda m: _counts(m["judge_reference"])),
                ("wiersze z nieważnym cytatem", lambda m: m["invalid_citation_rows"]),
                ("nieudane wykonania", lambda m: m["failed_rows"]),
                ("spadki retrieval", lambda m: m["retrieval_fallbacks"]),
            )
        ],
    )
    lines += ["### Pary względem bazy", ""]
    for label, goods in (
        (
            "po rozstrzygnięciu",
            {k: r.good for k, r in evaluation.resolutions.items()},
        ),
        (
            "automatycznie (etykiety i sędzia)",
            {k: c.automatic for k, c in evaluation.cases.items()},
        ),
    ):
        for arm in CACHE_ARMS:
            found = paired(
                evaluation.cases,
                goods,
                arm,
                None if label.startswith("automatycznie") else evaluation.resolutions,
            )
            lines.append(
                f"- {arm}, {label}: "
                + ", ".join(f"{kind}={len(ids)}" for kind, ids in found.items())
                + "."
            )
            for kind in ("improvement", "regression", "incomplete"):
                if found[kind]:
                    lines.append(f"  - {kind}: {', '.join(found[kind])}")
    noisy = sorted(
        {
            c.row.request.request_id
            for c in evaluation.cases.values()
            if "judge_inconsistent" in c.flags
        }
    )
    return [
        *lines,
        "",
        "Po przeglądzie para jest niepełna, gdy różne odpowiedzi mają różne"
        " rozstrzygnięcia, a operator ocenił tylko jedną stronę. Tabele liczone"
        " na ramię tej reguły nie stosują."
        + (
            ""
            if "report_criteria" in inputs.protocol
            else " Regułę dodano po przebiegu tego protokołu."
        ),
        "",
        "Żądania, w których sędzia różnie ocenił identyczną odpowiedź:"
        f" {', '.join(noisy) or 'brak'}. Różnice par przy świeżym RAG obejmują też"
        " zmienność modelu, nie tylko działanie cache.",
        "",
    ]


def _breakdown_lines(evaluation: Evaluation) -> list[str]:
    lines: list[str] = []
    scenario_ids = list(
        dict.fromkeys(c.row.scenario_id for c in evaluation.cases.values())
    )
    groupings: list[tuple[str, list[str], Callable[[Case], str]]] = [
        ("Scenariusze", scenario_ids, lambda c: c.row.scenario_id),
        ("Kategorie przypadków", list(CATEGORIES), lambda c: c.step.category),
    ]
    for title, keys, key_of in groupings:
        table = []
        for key in keys:
            for arm in ARMS:
                found = [
                    c
                    for c in evaluation.cases.values()
                    if c.row.arm == arm and key_of(c) == key
                ]
                outcomes = [evaluation.resolutions[c.row.row_id].outcome for c in found]
                hits = [c for c in found if c.hit]
                hit_outcomes = [
                    evaluation.resolutions[c.row.row_id].outcome for c in hits
                ]
                table.append(
                    [
                        key,
                        arm,
                        len(found),
                        len(hits),
                        hit_outcomes.count("incorrect"),
                        outcomes.count("correct"),
                        outcomes.count("incorrect"),
                        outcomes.count("unresolved"),
                    ]
                    if found
                    else [key, arm, 0, *[NO_DATA] * 5]
                )
        lines += [f"## {title}", ""]
        lines += _table(
            [
                "Grupa",
                "Ramię",
                "n",
                "trafienia",
                "błędne trafienia",
                "poprawne",
                "błędne",
                "nierozstrzygnięte",
            ],
            table,
        )
    return lines


def _latency_cost_lines(inputs: RunInputs, evaluation: Evaluation) -> list[str]:
    metrics = evaluation.metrics
    latency = []
    for arm in ARMS:
        usage = metrics[arm]["usage"]
        for path in ("all", "fresh", "cache"):
            found = None if usage is None else usage["latency"][path]
            latency.append(
                [arm, path, 0, NO_DATA, NO_DATA]
                if found is None
                else [
                    arm,
                    path,
                    found["n"],
                    _ms(found["p50_ms"]),
                    _ms(found["p95_ms"]),
                ]
            )
    lines = ["## Czas żądania", ""]
    lines += _table(["Ramię", "Ścieżka", "n", "p50 ms", "p95 ms"], latency)
    lines += [
        "Percentyle metodą najbliższej rangi. Przy tak małych n p95 leży na górnym"
        " skraju próby: dla n < 20 to maksimum, dla n = 20 druga największa wartość."
        " Zegar nie obejmuje sędziego.",
        "",
        inputs.artifact.corpus_notice,
        "",
        "## Użycie i koszt",
        "",
    ]
    pricing = frozen_pricing(inputs.protocol)
    lines.append(
        "Stawek brak: kosztu nie wyliczono."
        if pricing is None
        else f"Stawki z protokołu ({pricing.currency}, stan na {pricing.as_of}):"
        f" {pricing.source}. Koszt wynika z tokenów zgłoszonych dla wykonanych"
        " wywołań."
    )
    lines.append("")

    def usage_value(arm: Arm, key: str) -> Any:
        usage = metrics[arm]["usage"]
        if usage is None:
            return NO_DATA
        value = usage[key]
        if isinstance(value, dict):
            return _counts(value)
        return f"{value:.0f}" if isinstance(value, float) else value

    lines += _table(
        ["Miara", *ARMS],
        [
            *(
                [label, *(usage_value(a, key) for a in ARMS)]
                for label, key in (
                    ("wywołania modelu", "chat_calls"),
                    ("tokeny modelu", "chat_tokens"),
                    ("embeddingi retrieval", "retrieval_embedding_calls"),
                    ("embeddingi cache", "cache_embedding_calls"),
                    ("wywołania sędziego", "judge_calls"),
                    ("tokeny sędziego", "judge_tokens"),
                    ("czas sędziego ms", "judge_duration_ms"),
                    ("braki pomiaru", "incomplete"),
                )
            ),
            [
                "koszt modelu odpowiedzi",
                *(_cost_cell(metrics[a]["chat_cost"]) for a in ARMS),
            ],
            ["koszt sędziego", *(_cost_cell(metrics[a]["judge_cost"]) for a in ARMS)],
        ],
    )
    lines += ["### Koszt rozgrzania (zapełnianie cache)", ""]
    lines += _table(
        [
            "Ramię",
            "wykonania zapisane",
            "nigdy nie użyte",
            "wywołania modelu",
            "koszt modelu",
            "czas ms",
        ],
        [
            [
                arm,
                w["fills"],
                w["fills_never_reused"],
                w["chat_calls"],
                _cost_cell(w["chat_cost"]),
                _ms(w["time_ms"]),
            ]
            for arm in CACHE_ARMS
            for w in (metrics[arm]["warmup"],)
        ],
    )
    artifact = inputs.artifact
    discarded = artifact.discarded_rows
    lines += [
        "Rozgrzanie jest częścią kosztu i czasu ramienia powyżej, nie dodatkową kwotą.",
        f"Embeddingi korpusu (wspólne dla ramion): {artifact.corpus_embedding_calls}"
        f" wywołań, {artifact.corpus_embedding_input_chars} znaków. Klient"
        " embeddingów nie zwraca tokenów, więc ich kosztu nie ma w żadnej kwocie."
        " Koszt obliczeń lokalnych (klucz, weryfikacja, wyszukanie w pamięci) nie"
        " jest wyceniony.",
        f"Poza obserwacjami: porzucone wiersze {len(discarded)}, ich koszt modelu"
        f" {_cost_cell(_total([_chat_cost(inputs, r) for r in discarded]))}, sędziego"
        f" {_cost_cell(_total([_judge_cost(inputs, r) for r in discarded]))};"
        f" niepotwierdzone rezerwy: {len(artifact.recovered_holds)}.",
        f"Całe rozliczenie: `{artifact.spend.model_dump_json()}`.",
        "",
    ]
    return lines


def _model_lines(inputs: RunInputs, evaluation: Evaluation) -> list[str]:
    lines = [
        "## Model opłacalności",
        "",
        "To model na syntetycznym rozkładzie, nie prognoza ruchu. Dla udziału"
        " powtórzeń r: E(r) = M - r * h * (M - H), gdzie M to średnia bazy plus"
        " narzut nietrafienia, H to średnia wartość poprawnego trafienia, a h to"
        " udział trafień w mieszance klas. Pierwsze wystąpienia (1 - r) są"
        " nietrafieniami i obejmują rozgrzanie.",
        "Narzut to średnia sparowana różnica nietrafienie - baza na tym samym"
        " żądaniu; ujemną traktujemy jako 0, więc próg 1% może wynikać z szumu, a"
        " nie z braku narzutu. Próg to najmniejszy r (krok 1%) z E(r) poniżej bazy.",
        f"Mieszanka to założenie. Główna: {PRIMARY_EXACT_MIX:.0%} dokładnych"
        " powtórzeń. "
        + (
            "Mieszanka i przedziały są zamrożone w protokole."
            if "report_criteria" in inputs.protocol
            else "Tej mieszanki i przedziałów nie ma w protokole; to stałe narzędzia"
            " raportu."
        ),
        "Próg kosztu obejmuje tylko model odpowiedzi: embeddingi nie mają ceny.",
        "Wariant pesymistyczny łączy dolny przedział Wilsona trafień, górny"
        " przedział bootstrap narzutu i najgorsze zaobserwowane trafienie; "
        "optymistyczny odwrotnie. To analiza wrażliwości, nie przedział ufności"
        " progu. Reguła korzyści z protokołu używa wartości punktowej.",
        "",
    ]
    for arm in CACHE_ARMS:
        model = evaluation.models[arm]
        lines += [f"### {arm}", ""]
        counted = evaluation.metrics[arm]
        if counted["false_hits"] or counted["unresolved_hits"]:
            lines += [
                f"Uwaga: błędne ({counted['false_hits']}) i nierozstrzygnięte"
                f" ({counted['unresolved_hits']}) trafienia liczą się w modelu jak brak"
                " trafienia."
                + (
                    " Do zakończenia przeglądu model jest niepełny i nie pokazuje,"
                    " że cache nic nie daje."
                    if counted["unresolved_hits"]
                    else ""
                ),
                "",
            ]
        for label, rate in (
            ("dokładne powtórzenia", model.exact),
            ("parafrazy", model.paraphrase),
        ):
            if rate.disabled:
                lines.append(
                    f"- {label}: 0 z konfiguracji ramienia (brak trafień"
                    f" przybliżonych), nie z pomiaru; żądań w klasie: {rate.eligible}."
                )
            else:
                lines.append(
                    f"- {label}: poprawne trafienia"
                    f" {ratio(rate.hits, rate.eligible)}, przedział 95%"
                    f" {_interval(rate.hits, rate.eligible)}."
                )
        lines.append("")
        for label, metric, fmt in (
            ("czas ms", model.time, _ms),
            ("koszt (tylko model odpowiedzi)", model.cost, _money),
        ):
            if metric is None:
                lines += [f"{label}: {NO_DATA}. {model.cost_note or ''}".strip(), ""]
                continue
            interval = bootstrap_mean(metric.paired_deltas)
            raw = _mean(metric.paired_deltas)
            bounds = (
                NO_DATA
                if interval is None
                else f"{interval[0]:.6g} do {interval[1]:.6g}"
            )
            lines.append(
                f"{label}: baza {fmt(metric.baseline)}; surowa średnia różnica"
                f" nietrafień {NO_DATA if raw is None else f'{raw:.6g}'}"
                f" (n={len(metric.paired_deltas)}, bootstrap 95%"
                f" {bounds});"
                f" poprawne trafienia n={len(metric.hit_values)}, średnia"
                f" {fmt(_mean(metric.hit_values))}."
            )
            lines.append("")
            values = metric.scenario("point")
            table = []
            for share in REPEAT_SHARES:
                cells = []
                for mix in EXACT_MIXES:
                    found = (
                        None
                        if values is None
                        else expected_value(
                            values[0],
                            values[1],
                            mixed_rate(model.exact.point, model.paraphrase.point, mix),
                            share,
                        )
                    )
                    cells.append(fmt(found))
                table.append([f"{share:.0%}", fmt(metric.baseline), *cells])
            lines += _table(
                [
                    "udział powtórzeń",
                    "baza",
                    *(f"{arm}, dokładne {m:.0%}" for m in EXACT_MIXES),
                ],
                table,
            )
            lines += _table(
                [
                    "mieszanka (dokładne)",
                    "próg punktowy",
                    "pesymistyczny",
                    "optymistyczny",
                ],
                [
                    [
                        f"{mix:.0%}",
                        *(
                            _share(
                                metric_break_even(
                                    metric,
                                    model.exact,
                                    model.paraphrase,
                                    mix,
                                    bound,
                                )
                            )
                            for bound in ("point", "pessimistic", "optimistic")
                        ),
                    ]
                    for mix in EXACT_MIXES
                ],
            )
    allowed = [
        c
        for c in evaluation.cases.values()
        if c.row.arm == BASELINE and c.step.reuse.allowed
    ]
    total = evaluation.metrics[BASELINE]["requests"]
    return [
        *lines,
        "Zaobserwowany przebieg: żądania z dozwolonym ponownym użyciem"
        f" {ratio(len(allowed), total)}; jego p50/p95 są w tabeli czasu.",
        "",
    ]


def _limitation_lines(inputs: RunInputs) -> list[str]:
    models = inputs.protocol["config"]["models"]
    requests = sum(len(p.request_ids) for p in inputs.artifact.plan)
    lines = [
        "## Ograniczenia",
        "",
        f"- Żądania na ramię: {requests}; ręcznie ułożone sekwencje:"
        f" {len(inputs.artifact.plan)}; jeden przebieg. Udziały i przedziały nie"
        " opisują ruchu produkcyjnego, a przedziały Wilsona i bootstrap zakładają"
        " niezależność, której sekwencje nie dają.",
        "- Zero błędnych trafień w małej próbie nie dowodzi, że ich ryzyko jest"
        " zerowe.",
        "- Brak błędnych trafień dokładnych na trudnych parach wynika po części z"
        " budowy: inne pytanie ma inny tekst.",
    ]
    if models.get("judge_is_fallback_to_chat_model"):
        lines.append(
            f"- Sędzia to ten sam model co generator ({models['judge_model']}), więc"
            " jego oceny nie są niezależne."
        )
    if not inputs.artifact.approximate_hits:
        lines.append(
            "- Trafienia przybliżone były wyłączone: eksperyment nie szacuje trafień"
            " ani błędów cache semantycznego na parafrazach w teście."
        )
    return [*lines, ""]


def render_report(inputs: RunInputs, evaluation: Evaluation) -> str:
    lines = _header(inputs, "Eksperyment cache odpowiedzi (S-14): raport testowy")
    lines += _recommendation_lines(evaluation)
    lines += _verification_lines(inputs, evaluation)
    if inputs.artifact.rows:
        lines += _metric_lines(inputs, evaluation)
        lines += _breakdown_lines(evaluation)
        lines += _latency_cost_lines(inputs, evaluation)
        lines += _model_lines(inputs, evaluation)
    lines += _limitation_lines(inputs)
    return "\n".join(lines)


def render_evidence_review(inputs: RunInputs, evaluation: Evaluation) -> str:
    """Zapis ocen i uzasadnień z plików; sam niczego nie ocenia."""
    reviews = evaluation.reviews
    sample = (
        {}
        if evaluation.verification.completeness
        else {row.row_id: k for k, row in blind_sample(inputs).items()}
    )
    lines = _header(inputs, "Przegląd dowodów: cache odpowiedzi (S-14)")
    lines += [
        f"Ślepa próbka: ziarno `{BLIND_SEED}`, {len(sample)} przypadków, ramię"
        " ukryte w pakiecie operatora.",
        "Braki: " + ("; ".join(evaluation.review_gaps) or "brak") + ".",
        "",
    ]
    for row_id, case in evaluation.cases.items():
        verdicts = [
            (label, found[row_id])
            for label, found in (
                ("agent", reviews.agent),
                ("operator, ślepa próbka", reviews.blind),
                ("operator, błędne i sporne", reviews.disputed),
            )
            if row_id in found
        ]
        if not (case.needs_review or verdicts or row_id in sample):
            continue
        resolution = evaluation.resolutions[row_id]
        lines += [
            f"## {row_id}",
            "",
            f"{case.step.category}; {case.row.request.decision}"
            f" ({case.row.request.reason}); źródło"
            f" `{case.row.request.source_request_id}`; flagi:"
            f" {', '.join(case.flags) or 'brak'}"
            + (f"; ślepa próbka {sample[row_id]}" if row_id in sample else ""),
            "",
            f"Rozstrzygnięcie: **{resolution.outcome}** ({resolution.basis}).",
        ]
        lines += [f"- deterministycznie: {r}" for r in case.false_hit_reasons]
        lines += [
            f"- {label}: {v.answer}, cytaty {v.citations}. {v.justification}"
            for label, v in verdicts
        ]
        lines.append("")
    return "\n".join(lines)


# --- CLI ----------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.evals.answer_cache_report",
        description="Raport eksperymentu cache odpowiedzi (S-14). Bez wywołań usług.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text, description=help_text)
        command.add_argument("--run", type=Path, required=True, help="artefakt testu")
        command.add_argument(
            "--protocol", type=Path, default=DEFAULT_OUTPUT_DIR / "protocol.json"
        )
        command.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH)
        return command

    def add_review_dir(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--review-dir", type=Path, help="domyślnie review-<run_id> obok przebiegu"
        )

    add("verify", "kompletność par, hash protokołu i limity")
    add("metrics", "metryki JSON bez ocen przeglądu")
    add_review_dir(add("packet", "pakiet dowodów i szablon ocen agenta"))
    add_review_dir(add("blind", "ślepa próbka operatora z osobnym kluczem"))
    disputed = add("disputed", "błędne i sporne trafienia dla operatora")
    add_review_dir(disputed)
    disputed.add_argument("--agent", type=Path, required=True)
    disputed.add_argument("--operator-blind", type=Path, required=True)
    report = add("report", "raport końcowy i zapis przeglądu dowodów")
    report.add_argument("--agent", type=Path)
    report.add_argument("--operator-blind", type=Path)
    report.add_argument("--operator-disputed", type=Path)
    report.add_argument("--output", type=Path, default=CHANGE_DIR / "eval-report.md")
    report.add_argument(
        "--evidence-review", type=Path, default=CHANGE_DIR / "evidence-review.md"
    )
    report.add_argument(
        "--force",
        action="store_true",
        help="nadpisz istniejące raporty; ręczne dopiski przepadną",
    )
    return parser


def _run_command(args: argparse.Namespace) -> int:
    inputs = load_inputs(args.run, args.protocol, args.manifest)
    if args.command == "verify":
        found = verify(inputs)
        print(
            f"Protokół {inputs.protocol['protocol_sha256']}: hash, manifest, plan,"
            " konfiguracja i hash przebiegu zgodne."
        )
        for title, problems in (
            ("Kompletność par", found.completeness),
            ("Limity", found.limits),
            ("Problemy pomiaru", found.measurement),
            ("Uwagi (nie blokują)", found.warnings),
        ):
            print(f"{title}: {len(problems)}")
            for problem in problems:
                print(f"  - {problem}")
        _, violations = measurement_problems(inputs)
        print(f"Trafienia z naruszeniem inwariantów: {len(violations)}")
        for row_id, messages in violations.items():
            print(f"  - {row_id}: {'; '.join(messages)}")
        return 1 if found.blockers or violations else 0
    if args.command == "metrics":
        evaluation = evaluate(inputs)
        print(json.dumps(evaluation.metrics, ensure_ascii=False, indent=2))
        return 0
    if args.command in ("packet", "blind", "disputed"):
        directory = args.review_dir or args.run.parent / (
            f"review-{inputs.artifact.run_id}"
        )
        if args.command == "packet":
            written = write_evidence_packet(inputs, directory)
        elif args.command == "blind":
            written = write_blind_sample(inputs, directory)
        else:
            written = write_disputed_packet(
                inputs, directory, args.agent, args.operator_blind
            )
        for path in written:
            print(path)
        return 0
    reviews = load_reviews(
        inputs,
        build_cases(inputs),
        args.agent,
        args.operator_blind,
        args.operator_disputed,
    )
    evaluation = evaluate(inputs, reviews)
    files = {
        args.output: render_report(inputs, evaluation),
        args.evidence_review: render_evidence_review(inputs, evaluation),
    }
    existing = [str(path) for path in files if path.exists()]
    if existing and not args.force:
        raise ReportError(
            f"pliki już istnieją: {', '.join(existing)} (--force nadpisze je razem"
            " z ręcznymi dopiskami)"
        )
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        print(path)
    print(f"Rekomendacja: {evaluation.overall}")
    for gap in evaluation.review_gaps:
        print(f"Brak w przeglądzie: {gap}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")
    try:
        return _run_command(args)
    except (ReportError, ProtocolError, DatasetError) as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
