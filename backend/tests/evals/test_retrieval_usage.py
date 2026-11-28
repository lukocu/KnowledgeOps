"""Metoda wyszukiwania i spadek do BM25 w zapisach ewaluacji S-06 i S-07."""

from app.answering.schemas import RetrievalInfo
from app.evals.retrieval_usage import (
    count_fallbacks,
    describe_retrieval,
    fallback_warning,
    retrieval_hash_fields,
)

_HYBRID = RetrievalInfo(
    method_configured="hybrid", method_used="hybrid", fallback_reason=None
)
_FELL_BACK = RetrievalInfo(
    method_configured="hybrid",
    method_used="bm25",
    fallback_reason="embeddings_unavailable",
)


def test_bm25_adds_nothing_to_the_config_hash() -> None:
    assert retrieval_hash_fields("bm25", None) == {}


def test_vector_methods_change_the_config_hash_fields() -> None:
    hybrid = retrieval_hash_fields("hybrid", "bge-m3@1024")

    assert hybrid["retrieval_method"] == "hybrid"
    assert hybrid["embedding_config_id"] == "bge-m3@1024"
    assert hybrid["retrieval_params"]["rrf_k"] == 60
    assert hybrid != retrieval_hash_fields("vector", "bge-m3@1024")
    assert hybrid != retrieval_hash_fields("hybrid", "other@1024")


def test_report_counts_fallbacks_and_cases_without_retrieval() -> None:
    retrievals = [_HYBRID, _FELL_BACK, None]

    assert count_fallbacks(retrievals) == 1
    text = describe_retrieval("hybrid", "bge-m3@1024", retrievals)
    assert "spadek do BM25: `1` z `3`" in text
    assert "bez informacji o metodzie (błąd wykonania): `1`" in text
    assert "w `1` z `3` przypadków" in " ".join(fallback_warning(retrievals))


def test_report_has_no_warning_without_fallback() -> None:
    assert fallback_warning([_HYBRID, None]) == []
    assert describe_retrieval("bm25", None, [None]) == "`bm25`"
