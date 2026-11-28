"""Miary `recall_chunks@k`, `recall_docs@k` i `mrr_docs`."""

import pytest

from app.evals.retrieval_metrics import (
    KS,
    QuestionRanking,
    aggregate_rankings,
    collapse_to_docs,
    score_ranking,
)


def _score(doc_ids: list[str], gold: str = "gold") -> QuestionRanking:
    return score_ranking(
        question_id="Q1",
        gold_doc_id=gold,
        doc_ids=doc_ids,
        chunk_ids=[f"{doc}/{index}" for index, doc in enumerate(doc_ids)],
    )


def test_ks_are_fixed() -> None:
    assert KS == (1, 3, 5, 8, 10, 20)


def test_collapse_keeps_best_rank_order() -> None:
    assert collapse_to_docs(["b", "a", "b", "c", "a"]) == ["b", "a", "c"]


def test_chunk_and_doc_measures_differ_on_repeated_documents() -> None:
    # Dziewięć fragmentów dwóch dokumentów przed złotym: 10. fragment, 3. dokument.
    ranking = _score(["a"] * 5 + ["b"] * 4 + ["gold", "gold"])

    assert (ranking.chunk_rank, ranking.doc_rank) == (10, 3)
    assert ranking.hits_chunks == {
        1: False,
        3: False,
        5: False,
        8: False,
        10: True,
        20: True,
    }
    assert ranking.hits_docs == {
        1: False,
        3: True,
        5: True,
        8: True,
        10: True,
        20: True,
    }


def test_k_larger_than_list_counts_whole_list() -> None:
    ranking = _score(["a", "gold"])

    assert ranking.hits_chunks[20] and ranking.hits_docs[20]
    assert not ranking.hits_chunks[1]


@pytest.mark.parametrize("doc_ids", [[], ["a", "b", "a"]])
def test_question_without_gold_hit(doc_ids: list[str]) -> None:
    ranking = _score(doc_ids)
    metrics = aggregate_rankings([ranking], invalid_excluded=0)

    assert (ranking.chunk_rank, ranking.doc_rank) == (None, None)
    assert not any(ranking.hits_chunks.values())
    assert not any(ranking.hits_docs.values())
    assert set(metrics.recall_chunks.values()) == {0.0}
    assert metrics.mrr_docs == 0.0


def test_aggregate_uses_active_questions_and_reports_excluded_invalid() -> None:
    metrics = aggregate_rankings(
        [_score(["gold"]), _score(["a", "a", "gold"]), _score([]), _score(["a"])],
        invalid_excluded=2,
    )

    # Mianownikiem są tylko ocenione pytania; `invalid` jest jedynie policzone.
    assert (metrics.n, metrics.invalid_excluded) == (4, 2)
    assert metrics.recall_chunks == {
        1: 0.25,
        3: 0.5,
        5: 0.5,
        8: 0.5,
        10: 0.5,
        20: 0.5,
    }
    assert metrics.recall_docs[1] == 0.25
    assert metrics.recall_docs[3] == 0.5
    assert metrics.mrr_docs == pytest.approx((1 + 1 / 2) / 4)


def test_empty_sample_and_mismatched_lists_are_rejected() -> None:
    with pytest.raises(ValueError, match="brak pytań"):
        aggregate_rankings([], invalid_excluded=0)
    with pytest.raises(ValueError, match="długość"):
        score_ranking(question_id="Q", gold_doc_id="g", doc_ids=["g"], chunk_ids=[])
