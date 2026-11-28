"""Fuzja RRF jako czysta funkcja (bez bazy)."""

import pytest

from app.retrieval import RetrievedChunk, rrf_fuse


def ranking(*chunk_ids: str, score: float = 0.0) -> list[RetrievedChunk]:
    return [
        RetrievedChunk(
            rank=position,
            score=score,
            chunk_id=chunk_id,
            doc_id=f"doc-{chunk_id}",
            title="t",
            headings=[],
            text="x",
        )
        for position, chunk_id in enumerate(chunk_ids, start=1)
    ]


def ids(chunks: list[RetrievedChunk]) -> list[str]:
    return [chunk.chunk_id for chunk in chunks]


def test_score_is_sum_of_reciprocal_ranks() -> None:
    fused = rrf_fuse(
        [ranking("a", "b", "c", score=99.0), ranking("c", "a")], rrf_k=60, k=10
    )

    assert ids(fused) == ["a", "c", "b"]
    assert [chunk.rank for chunk in fused] == [1, 2, 3]
    assert [chunk.score for chunk in fused] == pytest.approx(
        [1 / 61 + 1 / 62, 1 / 63 + 1 / 61, 1 / 62]
    )
    assert fused[0].doc_id == "doc-a"


def test_chunk_present_in_one_list_only() -> None:
    fused = rrf_fuse([ranking("a", "only-first"), ranking("a")], rrf_k=60, k=10)

    assert ids(fused) == ["a", "only-first"]
    assert fused[1].score == pytest.approx(1 / 62)


def test_equal_score_is_resolved_by_better_single_rank() -> None:
    # rrf_k=0: "z" ma 1/2 z jednej listy, "a" ma 1/4 + 1/4 z dwóch.
    first = ranking("x", "z", "y", "a")
    second = ranking("x", "w", "v", "a")

    fused = rrf_fuse([first, second], rrf_k=0, k=10)

    by_id = {chunk.chunk_id: chunk for chunk in fused}
    assert by_id["z"].score == by_id["a"].score
    assert ids(fused).index("z") < ids(fused).index("a")


def test_full_tie_is_resolved_by_chunk_id_in_c_collation() -> None:
    # Porządek "C": wielkie litery przed małymi, niezależnie od kolejności list.
    fused = rrf_fuse([ranking("b"), ranking("B")], rrf_k=60, k=10)
    reversed_input = rrf_fuse([ranking("B"), ranking("b")], rrf_k=60, k=10)

    assert ids(fused) == ids(reversed_input) == ["B", "b"]


def test_result_for_smaller_k_is_prefix_of_larger_k() -> None:
    # "deep" jest nisko na obu listach, a po fuzji wchodzi do czołówki także dla k=1.
    first = ranking("a", "b", "deep")
    second = ranking("c", "d", "deep")

    top_one = rrf_fuse([first, second], rrf_k=60, k=1)
    everything = rrf_fuse([first, second], rrf_k=60, k=10)

    assert ids(top_one) == ["deep"]
    assert everything[:1] == top_one
    assert len(everything) == 5


def test_empty_rankings_give_empty_result() -> None:
    assert rrf_fuse([[], []], rrf_k=60, k=5) == []


def test_non_positive_k_is_rejected() -> None:
    with pytest.raises(ValueError, match="k"):
        rrf_fuse([ranking("a")], rrf_k=60, k=0)
