"""Metoda wyszukiwania w zapisach ewaluacji grafu odpowiedzi (S-06 i S-07)."""

from collections.abc import Sequence
from typing import Any

from langfuse import Evaluation

from app.answering.schemas import ConfiguredRetrievalMethod, RetrievalInfo
from app.retrieval import DEFAULT_RETRIEVAL_PARAMS


def retrieval_hash_fields(
    method: ConfiguredRetrievalMethod, embedding_config_id: str | None
) -> dict[str, Any]:
    """Pola wyszukiwania do hasha konfiguracji przebiegu.

    Dla BM25 nie dochodzi nic, więc hash zgadza się z przebiegami sprzed S-04,
    gdy wyszukiwanie zawsze było BM25.
    """
    if method == "bm25":
        return {}
    return {
        "retrieval_method": method,
        "embedding_config_id": embedding_config_id,
        "retrieval_params": DEFAULT_RETRIEVAL_PARAMS.model_dump(mode="json"),
    }


def count_fallbacks(retrievals: Sequence[RetrievalInfo | None]) -> int:
    """Liczba przypadków, w których wyszukiwanie spadło do BM25."""
    return sum(
        1
        for info in retrievals
        if info is not None and info.fallback_reason is not None
    )


def fallback_evaluation(retrievals: Sequence[RetrievalInfo | None]) -> Evaluation:
    """Ocena przebiegu w Langfuse. Metadane eksperymentu powstają przed
    wykonaniem, więc liczba spadków może trafić tylko do ocen."""
    return Evaluation(
        name="retrieval_fallback_count",
        value=count_fallbacks(retrievals),
        comment=f"n={len(retrievals)}",
    )


def describe_retrieval(
    method: ConfiguredRetrievalMethod,
    embedding_config_id: str | None,
    retrievals: Sequence[RetrievalInfo | None],
) -> str:
    """Wartość wiersza „Wyszukiwanie” w tabeli metadanych raportu."""
    if method == "bm25":
        return "`bm25`"
    unknown = sum(1 for info in retrievals if info is None)
    text = (
        f"`{method}` (embeddingi: `{embedding_config_id or 'brak'}`);"
        f" spadek do BM25: `{count_fallbacks(retrievals)}` z `{len(retrievals)}`"
    )
    if unknown:
        text += f"; bez informacji o metodzie (błąd wykonania): `{unknown}`"
    return text


def fallback_warning(retrievals: Sequence[RetrievalInfo | None]) -> list[str]:
    """Ostrzeżenie, gdy wyniki mieszają dwie metody wyszukiwania."""
    fallbacks = count_fallbacks(retrievals)
    if not fallbacks:
        return []
    return [
        "> [!WARNING]",
        f"> **Spadek do BM25**: w `{fallbacks}` z `{len(retrievals)}` przypadków"
        " embeddingi były niedostępne. Wyniki nie opisują jednej metody"
        " wyszukiwania.",
        "",
    ]
