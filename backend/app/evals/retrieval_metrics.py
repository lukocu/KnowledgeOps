"""Miary wyszukiwania na poziomie dokumentu: obie z tej samej listy fragmentów.

Każde pytanie ma dokładnie jeden złoty dokument, więc „co najmniej jedno źródło”
i „wszystkie źródła” to ta sama miara.
"""

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

KS: tuple[int, ...] = (1, 3, 5, 8, 10, 20)


class QuestionRanking(BaseModel):
    """Wynik jednej metody dla jednego pytania: same identyfikatory, bez treści.

    `doc_ids` i `chunk_ids` to lista fragmentów w kolejności rang. `chunk_rank` to
    ranga (od 1) pierwszego fragmentu złotego dokumentu, a `doc_rank` pozycja tego
    dokumentu po zwinięciu fragmentów; `None`, gdy dokumentu nie ma na liście.
    """

    model_config = ConfigDict(frozen=True)

    question_id: str
    gold_doc_id: str
    doc_ids: list[str]
    chunk_ids: list[str]
    chunk_rank: int | None
    doc_rank: int | None
    hits_chunks: dict[int, bool]
    hits_docs: dict[int, bool]
    # Metoda nie wykonała zapytania; lista jest pusta (brak trafienia).
    query_error: str | None = None


class MethodMetrics(BaseModel):
    """Średnie jednej metody; `n` to liczność próby po wykluczeniu `invalid`."""

    model_config = ConfigDict(frozen=True)

    n: int
    invalid_excluded: int
    recall_chunks: dict[int, float]
    recall_docs: dict[int, float]
    mrr_docs: float
    query_errors: int = 0  # pytania niewykonane, wliczone do `n` jako chybienia


def collapse_to_docs(doc_ids: Sequence[str]) -> list[str]:
    """Różne dokumenty w kolejności ich najlepszej rangi na liście fragmentów."""
    return list(dict.fromkeys(doc_ids))


def first_rank(ranking: Sequence[str], gold_doc_id: str) -> int | None:
    """Pozycja (od 1) pierwszego wystąpienia złotego dokumentu na liście."""
    for position, doc_id in enumerate(ranking, start=1):
        if doc_id == gold_doc_id:
            return position
    return None


def hit_at(rank: int | None, k: int) -> bool:
    return rank is not None and rank <= k


def reciprocal_rank(rank: int | None) -> float:
    return 0.0 if rank is None else 1 / rank


def score_ranking(
    *,
    question_id: str,
    gold_doc_id: str,
    doc_ids: Sequence[str],
    chunk_ids: Sequence[str],
    ks: Sequence[int] = KS,
    query_error: str | None = None,
) -> QuestionRanking:
    """Ocenia listę fragmentów (ich `doc_id` w kolejności rang) dla obu miar."""
    if len(doc_ids) != len(chunk_ids):
        raise ValueError("doc_ids i chunk_ids muszą mieć tę samą długość")
    chunk_rank = first_rank(doc_ids, gold_doc_id)
    doc_rank = first_rank(collapse_to_docs(doc_ids), gold_doc_id)
    return QuestionRanking(
        question_id=question_id,
        gold_doc_id=gold_doc_id,
        doc_ids=list(doc_ids),
        chunk_ids=list(chunk_ids),
        chunk_rank=chunk_rank,
        doc_rank=doc_rank,
        hits_chunks={k: hit_at(chunk_rank, k) for k in ks},
        hits_docs={k: hit_at(doc_rank, k) for k in ks},
        query_error=query_error,
    )


def aggregate_rankings(
    rankings: Sequence[QuestionRanking],
    *,
    invalid_excluded: int,
    ks: Sequence[int] = KS,
) -> MethodMetrics:
    """Średnie po pytaniach. Pozycje `invalid` wykluczono wcześniej: tu tylko liczba."""
    n = len(rankings)
    if n == 0:
        raise ValueError("brak pytań do policzenia miar")
    return MethodMetrics(
        n=n,
        invalid_excluded=invalid_excluded,
        recall_chunks={
            k: sum(hit_at(item.chunk_rank, k) for item in rankings) / n for k in ks
        },
        recall_docs={
            k: sum(hit_at(item.doc_rank, k) for item in rankings) / n for k in ks
        },
        mrr_docs=sum(reciprocal_rank(item.doc_rank) for item in rankings) / n,
        query_errors=sum(item.query_error is not None for item in rankings),
    )
