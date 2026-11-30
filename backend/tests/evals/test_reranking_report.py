from dataclasses import replace

import pytest

from app.evals.reranking_report import (
    DecisionEvidence,
    decide,
    render_report,
    retrieval_summary,
)


@pytest.fixture
def complete() -> DecisionEvidence:
    return DecisionEvidence(413, 9, 0, (9_999, 9_999), True, True)


def test_nine_net_hits_are_required(complete: DecisionEvidence) -> None:
    assert decide(complete) == "consider_deployment"
    assert decide(replace(complete, net_hits=8)) == "keep_hybrid"


def test_missing_data_remains_inconclusive(complete: DecisionEvidence) -> None:
    assert decide(replace(complete, paired_questions=412)) == "inconclusive"
    assert decide(replace(complete, review_complete=False)) == "inconclusive"
    assert decide(replace(complete, reranked_graph_p95_ms=None)) == "inconclusive"
    assert (
        decide(replace(complete, reranked_graph_p95_ms=(float("nan"), 1)))
        == "inconclusive"
    )


def test_confirmed_regression_or_boundary_latency_rejects(
    complete: DecisionEvidence,
) -> None:
    assert decide(replace(complete, confirmed_regressions=1)) == "keep_hybrid"
    assert decide(replace(complete, reranked_graph_p95_ms=(10_000, 1))) == "keep_hybrid"


def test_paired_gains_losses_and_errors_are_kept_separate() -> None:
    def row(baseline: bool, reranked: bool) -> dict[str, object]:
        return {
            "status": "ok",
            "baseline": {"hits_chunks": {"8": baseline}},
            "reranked": {"hits_chunks": {"8": reranked}},
            "rerank_ms": 10,
            "attempts": 1,
        }

    result = retrieval_summary(
        {
            "questions": {
                "gain": row(False, True),
                "loss": row(True, False),
                "failed": {"status": "rerank_error", "attempts": 2},
            }
        }
    )
    assert (result["paired"], result["errors"]) == (2, 1)
    assert (result["gained"], result["lost"], result["net_hits"]) == (1, 1, 0)
    assert result["attempts"] == 4


def test_report_does_not_recommend_without_measurements_or_review() -> None:
    report = render_report({"questions": {}}, [])
    assert "inconclusive" in report
    assert "Przegląd dowodów kompletny: False" in report
