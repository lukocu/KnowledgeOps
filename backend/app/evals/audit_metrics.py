"""Ewaluacja audytu: dopasowanie tez i miary (czyste funkcje)."""

from collections.abc import Sequence
from typing import Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.auditing.schemas import ClaimVerdict, NoteVerdict
from app.auditing.store import NewAuditClaim
from app.evals.audit_dataset import AuditEvalItem
from app.evals.metrics import percentile

# Wersja reguł oceny; zmiana dopasowania lub miar wymaga nowej wartości.
SCORING_RULES_VERSION = "audit-scoring@v1"

ClaimOutcome = Literal["supported", "contradicted", "insufficient", "missing", "error"]
NoteOutcome = Literal["full", "partial", "contradiction", "insufficient", "error"]

CLAIM_CATEGORIES: tuple[ClaimVerdict, ...] = get_args(ClaimVerdict)
NOTE_CATEGORIES: tuple[NoteVerdict, ...] = get_args(NoteVerdict)
CLAIM_OUTCOMES: tuple[ClaimOutcome, ...] = get_args(ClaimOutcome)
NOTE_OUTCOMES: tuple[NoteOutcome, ...] = get_args(NoteOutcome)

_FROZEN_CONFIG = ConfigDict(frozen=True)


class AuditCaseExecution(BaseModel):
    """Wynik jednego uruchomienia grafu audytu dla przypadku.

    `error` oznacza nieudany cały audyt; wtedy nie ma oceny notatki. `claims`
    to tezy ze stanu końcowego grafu, z pozycjami w notatce.
    """

    model_config = _FROZEN_CONFIG

    item_id: str
    latency_ms: float = Field(ge=0)
    error: str | None = None
    note_verdict: NoteVerdict | None = None
    claims: list[NewAuditClaim] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_consistency(self) -> Self:
        if (self.error is None) == (self.note_verdict is None):
            raise ValueError(
                f"{self.item_id}: udany audyt ma note_verdict, nieudany ma error"
            )
        indexes = [claim.claim_index for claim in self.claims]
        if len(set(indexes)) != len(indexes):
            raise ValueError(f"{self.item_id}: powtórzony claim_index")
        return self


class ClaimMatch(BaseModel):
    """Para teza wzorcowa (pozycja na liście) i teza systemu (`claim_index`)."""

    model_config = _FROZEN_CONFIG

    expected_position: int
    claim_index: int
    overlap_chars: int


class ClaimScore(BaseModel):
    model_config = _FROZEN_CONFIG

    claim_id: str
    expected: ClaimVerdict
    outcome: ClaimOutcome
    # `None` dla `missing` i dla nieudanego audytu.
    matched_claim_index: int | None = None
    overlap_chars: int | None = None


class CaseScore(BaseModel):
    """Dopasowanie i oceny jednego przypadku."""

    model_config = _FROZEN_CONFIG

    item_id: str
    claims: list[ClaimScore]
    expected_note: NoteVerdict
    note_outcome: NoteOutcome
    audit_failed: bool
    no_claims: bool
    extra_claim_indexes: list[int]
    error_claim_indexes: list[int]
    latency_ms: float


class Agreement(BaseModel):
    model_config = _FROZEN_CONFIG

    correct: int
    total: int
    value: float | None  # `None` przy pustym mianowniku


class CategoryAgreement(BaseModel):
    """`agreement`: trafne / wzorcowe w kategorii; `precision`: trafne /
    przewidziane w tej kategorii (dla tez tylko dopasowane)."""

    model_config = _FROZEN_CONFIG

    agreement: Agreement
    precision: Agreement


class EvidenceConfusion(BaseModel):
    """Pomylenie braku dowodu ze sprzecznością (wzorzec -> przewidziane)."""

    model_config = _FROZEN_CONFIG

    insufficient_as_contradiction: int
    contradiction_as_insufficient: int


class ErrorCounts(BaseModel):
    model_config = _FROZEN_CONFIG

    failed_audits: int
    audits_with_claim_errors: int
    system_claims_with_error: int  # także nadmiarowe
    expected_claims_as_error: int
    notes_as_error: int


class AuditRunMetrics(BaseModel):
    model_config = _FROZEN_CONFIG

    rules_version: str = SCORING_RULES_VERSION
    n_cases: int
    n_expected_claims: int
    claim_agreement: Agreement
    note_agreement: Agreement
    claim_categories: dict[ClaimVerdict, CategoryAgreement]
    note_categories: dict[NoteVerdict, CategoryAgreement]
    # wzorzec -> wynik -> liczba; wszystkie klucze są obecne, także z zerem.
    claim_matrix: dict[ClaimVerdict, dict[ClaimOutcome, int]]
    note_matrix: dict[NoteVerdict, dict[NoteOutcome, int]]
    claim_confusion: EvidenceConfusion
    note_confusion: EvidenceConfusion
    missing_expected_claims: int
    extra_claims: int
    audits_without_claims: int
    errors: ErrorCounts
    latency_median_ms: float | None
    latency_p95_ms: float | None


class AuditEvaluation(BaseModel):
    model_config = _FROZEN_CONFIG

    cases: list[CaseScore]
    metrics: AuditRunMetrics


def _expected_spans(item: AuditEvalItem) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for claim in item.claims:
        start = item.resolution_note.find(claim.excerpt)
        if start < 0:
            raise ValueError(
                f"{item.id}: excerpt tezy {claim.id} nie występuje w notatce"
            )
        spans.append((start, start + len(claim.excerpt)))
    return spans


def match_claims(
    expected_spans: Sequence[tuple[int, int]], system_claims: Sequence[NewAuditClaim]
) -> list[ClaimMatch]:
    """Dopasowanie 1:1, od największego wspólnego tekstu (w znakach).

    Para jest dopuszczalna, gdy wspólny tekst to co najmniej 50% krótszego
    fragmentu. Remis: kolejność tezy wzorcowej, potem `claim_index`. Teza bez
    pozycji w notatce nie pasuje do niczego. Wynik w kolejności wzorcowej.
    """
    candidates: list[ClaimMatch] = []
    for position, (start, end) in enumerate(expected_spans):
        for claim in system_claims:
            if claim.source_start is None or claim.source_end is None:
                continue
            overlap = min(end, claim.source_end) - max(start, claim.source_start)
            shorter = min(end - start, claim.source_end - claim.source_start)
            if overlap > 0 and 2 * overlap >= shorter:
                candidates.append(
                    ClaimMatch(
                        expected_position=position,
                        claim_index=claim.claim_index,
                        overlap_chars=overlap,
                    )
                )
    candidates.sort(
        key=lambda match: (
            -match.overlap_chars,
            match.expected_position,
            match.claim_index,
        )
    )
    used_positions: set[int] = set()
    used_claims: set[int] = set()
    matches: list[ClaimMatch] = []
    for match in candidates:
        if match.expected_position in used_positions:
            continue
        if match.claim_index in used_claims:
            continue
        used_positions.add(match.expected_position)
        used_claims.add(match.claim_index)
        matches.append(match)
    return sorted(matches, key=lambda match: match.expected_position)


def score_case(item: AuditEvalItem, execution: AuditCaseExecution) -> CaseScore:
    """Dopasowuje tezy przypadku i wyznacza wyniki tez oraz notatki."""
    if execution.item_id != item.id:
        raise ValueError(f"Wynik {execution.item_id} nie należy do przypadku {item.id}")
    if execution.note_verdict is None:
        return CaseScore(
            item_id=item.id,
            claims=[
                ClaimScore(
                    claim_id=claim.id,
                    expected=claim.expected_verdict,
                    outcome="error",
                )
                for claim in item.claims
            ],
            expected_note=item.expected_note_verdict,
            note_outcome="error",
            audit_failed=True,
            no_claims=False,
            extra_claim_indexes=[],
            error_claim_indexes=[],
            latency_ms=execution.latency_ms,
        )

    matches = {
        match.expected_position: match
        for match in match_claims(_expected_spans(item), execution.claims)
    }
    by_index = {claim.claim_index: claim for claim in execution.claims}
    claim_scores: list[ClaimScore] = []
    for position, expected in enumerate(item.claims):
        match = matches.get(position)
        outcome: ClaimOutcome = "missing"
        if match is not None:
            system = by_index[match.claim_index]
            outcome = "error" if system.error is not None else system.verdict
        claim_scores.append(
            ClaimScore(
                claim_id=expected.id,
                expected=expected.expected_verdict,
                outcome=outcome,
                matched_claim_index=None if match is None else match.claim_index,
                overlap_chars=None if match is None else match.overlap_chars,
            )
        )

    matched_indexes = {match.claim_index for match in matches.values()}
    error_indexes = sorted(
        claim.claim_index for claim in execution.claims if claim.error is not None
    )
    return CaseScore(
        item_id=item.id,
        claims=claim_scores,
        expected_note=item.expected_note_verdict,
        # Błąd dowolnej tezy, także nadmiarowej, unieważnia ocenę notatki.
        note_outcome="error" if error_indexes else execution.note_verdict,
        audit_failed=False,
        no_claims=not execution.claims,
        extra_claim_indexes=sorted(by_index.keys() - matched_indexes),
        error_claim_indexes=error_indexes,
        latency_ms=execution.latency_ms,
    )


def _agreement(correct: int, total: int) -> Agreement:
    return Agreement(
        correct=correct, total=total, value=correct / total if total else None
    )


def aggregate_audit_scores(cases: Sequence[CaseScore]) -> AuditRunMetrics:
    """Miary przebiegu; błędy i braki zostają w mianownikach zgodności."""
    claim_matrix: dict[ClaimVerdict, dict[ClaimOutcome, int]] = {
        expected: dict.fromkeys(CLAIM_OUTCOMES, 0) for expected in CLAIM_CATEGORIES
    }
    note_matrix: dict[NoteVerdict, dict[NoteOutcome, int]] = {
        expected: dict.fromkeys(NOTE_OUTCOMES, 0) for expected in NOTE_CATEGORIES
    }
    for case in cases:
        note_matrix[case.expected_note][case.note_outcome] += 1
        for claim in case.claims:
            claim_matrix[claim.expected][claim.outcome] += 1

    claim_categories: dict[ClaimVerdict, CategoryAgreement] = {
        category: CategoryAgreement(
            agreement=_agreement(
                claim_matrix[category][category],
                sum(claim_matrix[category].values()),
            ),
            precision=_agreement(
                claim_matrix[category][category],
                sum(row[category] for row in claim_matrix.values()),
            ),
        )
        for category in CLAIM_CATEGORIES
    }
    note_categories: dict[NoteVerdict, CategoryAgreement] = {
        category: CategoryAgreement(
            agreement=_agreement(
                note_matrix[category][category],
                sum(note_matrix[category].values()),
            ),
            precision=_agreement(
                note_matrix[category][category],
                sum(row[category] for row in note_matrix.values()),
            ),
        )
        for category in NOTE_CATEGORIES
    }

    n_claims = sum(len(case.claims) for case in cases)
    latencies = [case.latency_ms for case in cases]
    return AuditRunMetrics(
        n_cases=len(cases),
        n_expected_claims=n_claims,
        claim_agreement=_agreement(
            sum(claim_matrix[category][category] for category in CLAIM_CATEGORIES),
            n_claims,
        ),
        note_agreement=_agreement(
            sum(note_matrix[category][category] for category in NOTE_CATEGORIES),
            len(cases),
        ),
        claim_categories=claim_categories,
        note_categories=note_categories,
        claim_matrix=claim_matrix,
        note_matrix=note_matrix,
        claim_confusion=EvidenceConfusion(
            insufficient_as_contradiction=claim_matrix["insufficient"]["contradicted"],
            contradiction_as_insufficient=claim_matrix["contradicted"]["insufficient"],
        ),
        note_confusion=EvidenceConfusion(
            insufficient_as_contradiction=note_matrix["insufficient"]["contradiction"],
            contradiction_as_insufficient=note_matrix["contradiction"]["insufficient"],
        ),
        missing_expected_claims=sum(row["missing"] for row in claim_matrix.values()),
        extra_claims=sum(len(case.extra_claim_indexes) for case in cases),
        audits_without_claims=sum(case.no_claims for case in cases),
        errors=ErrorCounts(
            failed_audits=sum(case.audit_failed for case in cases),
            audits_with_claim_errors=sum(
                bool(case.error_claim_indexes) for case in cases
            ),
            system_claims_with_error=sum(
                len(case.error_claim_indexes) for case in cases
            ),
            expected_claims_as_error=sum(row["error"] for row in claim_matrix.values()),
            notes_as_error=sum(row["error"] for row in note_matrix.values()),
        ),
        latency_median_ms=percentile(latencies, 50.0),
        latency_p95_ms=percentile(latencies, 95.0),
    )


def evaluate_audit_run(
    items: Sequence[AuditEvalItem], executions: Sequence[AuditCaseExecution]
) -> AuditEvaluation:
    """Ocenia przebieg. Każdy przypadek z `items` musi mieć dokładnie jeden wynik."""
    item_ids = [item.id for item in items]
    by_id = {execution.item_id: execution for execution in executions}
    if (
        len(by_id) != len(executions)
        or len(set(item_ids)) != len(item_ids)
        or by_id.keys() != set(item_ids)
    ):
        raise ValueError(
            "Wyniki nie odpowiadają przypadkom: potrzebny dokładnie jeden wynik na"
            " przypadek"
        )
    cases = [score_case(item, by_id[item.id]) for item in items]
    return AuditEvaluation(cases=cases, metrics=aggregate_audit_scores(cases))
