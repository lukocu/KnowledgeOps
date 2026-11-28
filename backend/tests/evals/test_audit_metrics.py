"""Dopasowanie tez i miary ewaluacji audytu (dane wymyślone)."""

import pytest
from pydantic import ValidationError

from app.auditing.schemas import ClaimVerdict, NoteVerdict
from app.auditing.store import NewAuditClaim
from app.evals.audit_dataset import AuditEvalItem, AuditExpectedClaim
from app.evals.audit_metrics import (
    AuditCaseExecution,
    evaluate_audit_run,
    match_claims,
    score_case,
)

NOTE = "Replace the bulb. Paint the lamp green."
FIRST = "Replace the bulb"
SECOND = "Paint the lamp green"


def _item(
    item_id: str = "C1",
    *,
    verdicts: tuple[ClaimVerdict, ...] = ("supported", "insufficient"),
    excerpts: tuple[str, ...] = (FIRST, SECOND),
    note_verdict: NoteVerdict = "partial",
) -> AuditEvalItem:
    return AuditEvalItem(
        id=item_id,
        source_question_id="Q1",
        doc_ids=["doc-a"],
        case_description="The lamp does not turn on.",
        resolution_note=NOTE,
        expected_note_verdict=note_verdict,
        claims=[
            AuditExpectedClaim(
                id=f"{item_id}-{number}", excerpt=excerpt, expected_verdict=verdict
            )
            for number, (excerpt, verdict) in enumerate(
                zip(excerpts, verdicts, strict=True), 1
            )
        ],
    )


def _claim(
    index: int,
    span: tuple[int, int] | None,
    verdict: ClaimVerdict = "supported",
    *,
    error: str | None = None,
) -> NewAuditClaim:
    return NewAuditClaim(
        claim_index=index,
        claim_label="label",
        claim_text="text",
        source_excerpt="excerpt",
        source_start=None if span is None else span[0],
        source_end=None if span is None else span[1],
        search_query="query",
        verdict=verdict,
        rationale="rationale",
        error=error,
    )


def _span(excerpt: str) -> tuple[int, int]:
    start = NOTE.index(excerpt)
    return start, start + len(excerpt)


def _run(
    claims: list[NewAuditClaim],
    note_verdict: NoteVerdict = "partial",
    *,
    item_id: str = "C1",
    latency_ms: float = 100.0,
) -> AuditCaseExecution:
    return AuditCaseExecution(
        item_id=item_id,
        latency_ms=latency_ms,
        note_verdict=note_verdict,
        claims=claims,
    )


def _failed(item_id: str = "C1", latency_ms: float = 100.0) -> AuditCaseExecution:
    return AuditCaseExecution(item_id=item_id, latency_ms=latency_ms, error="boom")


def test_exact_matches_are_correct() -> None:
    score = score_case(
        _item(),
        _run(
            [
                _claim(0, _span(FIRST), "supported"),
                _claim(1, _span(SECOND), "insufficient"),
            ]
        ),
    )

    assert [claim.outcome for claim in score.claims] == ["supported", "insufficient"]
    assert [claim.matched_claim_index for claim in score.claims] == [0, 1]
    assert score.note_outcome == "partial"
    assert score.extra_claim_indexes == []


def test_claim_split_in_two_matches_larger_part_and_leaves_extra() -> None:
    item = _item(verdicts=("supported",), excerpts=(SECOND,), note_verdict="full")
    start, end = _span(SECOND)

    score = score_case(
        item,
        _run(
            [
                _claim(0, (start, start + 5), "contradicted"),
                _claim(1, (start + 6, end), "supported"),
            ],
            "contradiction",
        ),
    )

    assert score.claims[0].matched_claim_index == 1
    assert score.claims[0].outcome == "supported"
    assert score.extra_claim_indexes == [0]
    assert score.note_outcome == "contradiction"


def test_two_expected_claims_merged_into_one_leave_one_missing() -> None:
    score = score_case(_item(), _run([_claim(0, (0, len(NOTE)))], "full"))

    # Dłuższy fragment wzorcowy ma większe nałożenie.
    assert [claim.outcome for claim in score.claims] == ["missing", "supported"]
    assert score.claims[0].matched_claim_index is None
    assert score.extra_claim_indexes == []


def test_claim_without_position_matches_nothing() -> None:
    score = score_case(_item(), _run([_claim(0, None)], "full"))

    assert [claim.outcome for claim in score.claims] == ["missing", "missing"]
    assert score.extra_claim_indexes == [0]
    assert not score.no_claims


@pytest.mark.parametrize(
    ("system_span", "matched"),
    [
        ((5, 15), True),  # 5 z 10 znaków krótszego: równo 50%
        ((6, 16), False),  # 4 z 10
        ((8, 12), True),  # krótszy to teza systemu: 2 z 4
        ((9, 13), False),  # 1 z 4
        ((0, 40), True),  # fragment wzorcowy w całości w dłuższej tezie
        ((10, 20), False),  # tylko styk
    ],
)
def test_half_of_shorter_fragment_is_the_boundary(
    system_span: tuple[int, int], matched: bool
) -> None:
    matches = match_claims([(0, 10)], [_claim(0, system_span)])

    assert bool(matches) is matched


def test_larger_overlap_wins_over_order() -> None:
    matches = match_claims([(0, 10), (10, 30)], [_claim(0, (4, 30))])

    assert [(match.expected_position, match.overlap_chars) for match in matches] == [
        (1, 20)
    ]


def test_tie_goes_to_expected_order_then_claim_index() -> None:
    by_expected = match_claims([(0, 10), (10, 20)], [_claim(0, (5, 15))])
    by_index = match_claims([(0, 10)], [_claim(3, (0, 10)), _claim(1, (0, 10))])

    assert [match.expected_position for match in by_expected] == [0]
    assert [match.claim_index for match in by_index] == [1]


def test_claim_error_is_never_a_correct_insufficient() -> None:
    score = score_case(
        _item(),
        _run(
            [
                _claim(0, _span(FIRST), "supported"),
                _claim(1, _span(SECOND), "insufficient", error="timeout"),
            ]
        ),
    )

    assert [claim.outcome for claim in score.claims] == ["supported", "error"]
    assert score.note_outcome == "error"


def test_error_on_extra_claim_makes_note_an_error() -> None:
    score = score_case(
        _item(),
        _run(
            [
                _claim(0, _span(FIRST), "supported"),
                _claim(1, _span(SECOND), "insufficient"),
                _claim(2, None, "insufficient", error="timeout"),
            ]
        ),
    )

    assert [claim.outcome for claim in score.claims] == ["supported", "insufficient"]
    assert score.note_outcome == "error"
    assert score.error_claim_indexes == [2]


def test_failed_audit_stays_in_denominators() -> None:
    evaluation = evaluate_audit_run([_item()], [_failed(latency_ms=900.0)])
    metrics = evaluation.metrics

    assert [claim.outcome for claim in evaluation.cases[0].claims] == [
        "error",
        "error",
    ]
    assert (metrics.claim_agreement.correct, metrics.claim_agreement.total) == (0, 2)
    assert (metrics.note_agreement.correct, metrics.note_agreement.total) == (0, 1)
    assert metrics.note_matrix["partial"]["error"] == 1
    assert metrics.errors.failed_audits == 1
    assert metrics.errors.expected_claims_as_error == 2
    assert metrics.errors.notes_as_error == 1
    assert metrics.audits_without_claims == 0
    assert metrics.latency_median_ms == 900.0


def test_audit_without_claims_keeps_graph_verdict() -> None:
    item = _item(verdicts=("insufficient", "insufficient"), note_verdict="insufficient")

    evaluation = evaluate_audit_run([item], [_run([], "insufficient")])
    metrics = evaluation.metrics

    assert evaluation.cases[0].note_outcome == "insufficient"
    assert metrics.note_agreement.value == 1.0
    assert metrics.claim_agreement.value == 0.0
    assert metrics.claim_matrix["insufficient"]["missing"] == 2
    assert metrics.missing_expected_claims == 2
    assert metrics.audits_without_claims == 1


@pytest.mark.parametrize(
    ("expected", "predicted", "expected_note", "predicted_note", "counts"),
    [
        ("insufficient", "contradicted", "insufficient", "contradiction", (1, 0)),
        ("contradicted", "insufficient", "contradiction", "insufficient", (0, 1)),
    ],
)
def test_insufficient_contradiction_confusion_in_both_directions(
    expected: ClaimVerdict,
    predicted: ClaimVerdict,
    expected_note: NoteVerdict,
    predicted_note: NoteVerdict,
    counts: tuple[int, int],
) -> None:
    item = _item(verdicts=(expected,), excerpts=(FIRST,), note_verdict=expected_note)

    metrics = evaluate_audit_run(
        [item], [_run([_claim(0, _span(FIRST), predicted)], predicted_note)]
    ).metrics

    for confusion in (metrics.claim_confusion, metrics.note_confusion):
        assert (
            confusion.insufficient_as_contradiction,
            confusion.contradiction_as_insufficient,
        ) == counts


def test_run_aggregates_counts_precision_and_latency() -> None:
    items = [_item("C1"), _item("C2"), _item("C3")]
    executions = [
        # Kolejność wyników nie ma znaczenia.
        _failed("C3", latency_ms=300.0),
        _run(
            [
                _claim(0, _span(FIRST), "supported"),
                _claim(1, _span(SECOND), "supported"),
                _claim(2, None, "supported"),
            ],
            "full",
            item_id="C2",
            latency_ms=200.0,
        ),
        _run(
            [
                _claim(0, _span(FIRST), "supported"),
                _claim(1, _span(SECOND), "insufficient"),
            ],
            item_id="C1",
            latency_ms=100.0,
        ),
    ]

    evaluation = evaluate_audit_run(items, executions)
    metrics = evaluation.metrics

    assert [case.item_id for case in evaluation.cases] == ["C1", "C2", "C3"]
    assert (metrics.n_cases, metrics.n_expected_claims) == (3, 6)
    assert (metrics.claim_agreement.correct, metrics.claim_agreement.total) == (3, 6)
    assert (metrics.note_agreement.correct, metrics.note_agreement.total) == (1, 3)
    supported = metrics.claim_categories["supported"]
    assert (supported.agreement.correct, supported.agreement.total) == (2, 3)
    # Teza nadmiarowa nie wchodzi do precyzji.
    assert (supported.precision.correct, supported.precision.total) == (2, 3)
    insufficient = metrics.claim_categories["insufficient"]
    assert (insufficient.agreement.correct, insufficient.agreement.total) == (1, 3)
    assert (insufficient.precision.correct, insufficient.precision.total) == (1, 1)
    assert metrics.claim_categories["contradicted"].agreement.value is None
    assert metrics.claim_categories["contradicted"].precision.value is None
    partial = metrics.note_categories["partial"]
    assert (partial.agreement.correct, partial.agreement.total) == (1, 3)
    assert (partial.precision.correct, partial.precision.total) == (1, 1)
    full = metrics.note_categories["full"]
    assert (full.precision.correct, full.precision.total) == (0, 1)
    assert metrics.claim_matrix["insufficient"] == {
        "supported": 1,
        "contradicted": 0,
        "insufficient": 1,
        "missing": 0,
        "error": 1,
    }
    assert set(metrics.claim_matrix) == {"supported", "contradicted", "insufficient"}
    assert set(metrics.note_matrix) == {
        "full",
        "partial",
        "contradiction",
        "insufficient",
    }
    assert all(len(row) == 5 for row in metrics.note_matrix.values())
    assert metrics.extra_claims == 1
    assert metrics.latency_median_ms == 200.0
    assert metrics.latency_p95_ms == pytest.approx(290.0)


@pytest.mark.parametrize(
    "executions",
    [[], [_failed("other")], [_failed(), _failed()]],
)
def test_executions_must_cover_items_exactly(
    executions: list[AuditCaseExecution],
) -> None:
    with pytest.raises(ValueError, match="dokładnie jeden wynik"):
        evaluate_audit_run([_item()], executions)


def test_execution_needs_exactly_one_of_error_and_verdict() -> None:
    with pytest.raises(ValidationError):
        AuditCaseExecution(item_id="C1", latency_ms=1.0)
    with pytest.raises(ValidationError):
        AuditCaseExecution(
            item_id="C1", latency_ms=1.0, error="boom", note_verdict="full"
        )
    with pytest.raises(ValidationError):
        _run([_claim(0, None), _claim(0, None)])
