"""Asynchroniczny dostęp do fragmentów i dowodu (API, graf): wyszukiwanie, okna
i dokumenty."""

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from typing import Any, Literal

from psycopg import AsyncConnection
from pydantic import BaseModel, ConfigDict, Field

from app.answering.schemas import (
    ConfiguredRetrievalMethod,
    RetrievalFallbackReason,
    RetrievalInfo,
)
from app.embeddings import EmbeddingUnavailableError
from app.embeddings_index import VECTOR_DIMENSIONS, vector_literal
from app.settings import Settings
from app.techqa.search import (
    BM25_ORDER_BY,
    BM25_WHERE,
    FTS_AND_TSQUERY,
    FTS_OR_TSQUERY,
    FTS_ORDER_BY,
    FTS_WHERE,
    resolve_active_chunk_set_ids,
)

__all__ = [
    "DEFAULT_EMBEDDING_CONFIG_ID",
    "DEFAULT_RETRIEVAL_PARAMS",
    "ChunkSetReproInfo",
    "ChunkSpan",
    "ConnectFn",
    "CorpusInfo",
    "DocumentText",
    "EmbedQueryFn",
    "EmbeddingUnavailableError",
    "EvidenceWindow",
    "RetrievalMethod",
    "RetrievalOutcome",
    "RetrievalParams",
    "RetrievedChunk",
    "get_chunk_set_repro_info",
    "get_corpus_info",
    "get_document",
    "get_evidence_window",
    "resolve_active_chunk_set_ids",
    "retrieve",
    "retrieve_with_fallback",
    "rrf_fuse",
    "search_bm25",
]

logger = logging.getLogger(__name__)

RetrievalMethod = Literal["bm25", "vector", "hybrid", "fts_and", "fts_or"]
EmbedQueryFn = Callable[[str], Awaitable[list[float]]]
# Otwiera połączenie na czas samych zapytań SQL (np. `pool.connection(...)`).
ConnectFn = Callable[[], AbstractAsyncContextManager[AsyncConnection]]

# Konfiguracja wektorów dla domyślnego modelu z ustawień (`<model>@<wymiary>`).
DEFAULT_EMBEDDING_CONFIG_ID = (
    f"{Settings.model_fields['embedding_model'].default}@{VECTOR_DIMENSIONS}"
)


def _with_documents(top_sql: str, order_by: str) -> str:
    """Dokleja tytuł i metadane dokumentu do fragmentów wybranych przez `top_sql`.

    `top_sql` zwraca `id, snapshot_id, doc_id, headings, text, score` (i ewentualnie
    kolumny do sortowania); kolejność kolumn wyniku czyta `_retrieved_chunks`.
    """
    return f"""
WITH top AS ({top_sql})
SELECT top.id, top.doc_id, d.title, top.headings, top.text, top.score,
       top.snapshot_id, d.is_synthetic, d.doc_date, d.product_version, d.audience
FROM top
JOIN documents d ON d.snapshot_id = top.snapshot_id AND d.doc_id = top.doc_id
ORDER BY {order_by}
"""


_SCORE_ORDER = 'top.score DESC, top.id COLLATE "C"'

# Opcjonalny filtr po dokumentach (ewaluacja audytu). Jest częścią warunku przed
# `LIMIT`; bez niego teksty zapytań się nie zmieniają.
_DOC_FILTER = " AND doc_id = ANY(%(doc_ids)s)"


# Najlepsze k fragmentów wybiera ten sam warunek i kolejność co `search_chunks`;
# dołączenie dokumentu (tytuł) następuje dopiero po ograniczeniu do k.
def _bm25_sql(doc_filter: str = "") -> str:
    return _with_documents(
        f"""
    SELECT id, snapshot_id, doc_id, headings, text, pdb.score(id)::float8 AS score
    FROM chunks
    WHERE {BM25_WHERE}{doc_filter}
    ORDER BY {BM25_ORDER_BY}
    LIMIT %(k)s
""",
        _SCORE_ORDER,
    )


def _fts_sql(tsquery: str, doc_filter: str = "") -> str:
    return _with_documents(
        f"""
    SELECT id, snapshot_id, doc_id, headings, text,
           ts_rank_cd(tsv, q)::float8 AS score
    FROM chunks, (SELECT {tsquery} AS q) AS terms
    WHERE {FTS_WHERE}{doc_filter}
    ORDER BY {FTS_ORDER_BY}
    LIMIT %(k)s
""",
        _SCORE_ORDER,
    )


_BM25_SQL = _bm25_sql()
_FTS_AND_SQL = _fts_sql(FTS_AND_TSQUERY)
_FTS_OR_SQL = _fts_sql(FTS_OR_TSQUERY)


# Wyszukiwanie dokładne. Indeks HNSW (migracja 0007) obsługuje tylko porządek po
# samym `embedding <=> q`, więc `+ 0` sprawia, że planner nie może go użyć. Wartość
# i porządek się nie zmieniają; `chunk_id` rozstrzyga remisy. Odległość jest liczona
# raz na wiersz, a `score` dopiero dla k najlepszych.
# Złączenie po `search_sha256` pomija wektory nieaktualnego tekstu wyszukiwania.
def _vector_sql(doc_filter: str = "") -> str:
    return _with_documents(
        f"""
    SELECT id, snapshot_id, doc_id, headings, text,
           (1 - distance)::float8 AS score, distance
    FROM (
        SELECT c.id, c.snapshot_id, c.doc_id, c.headings, c.text,
               (e.embedding <=> %(embedding)s::vector) + 0 AS distance
        FROM chunk_embeddings e
        JOIN chunks c ON c.id = e.chunk_id AND c.search_sha256 = e.search_sha256
        WHERE e.embedding_config_id = %(embedding_config_id)s
          AND e.chunk_set_id = ANY(%(chunk_set_ids)s){doc_filter}
        ORDER BY distance, e.chunk_id COLLATE "C"
        LIMIT %(k)s
    ) AS nearest
""",
        'top.distance, top.id COLLATE "C"',
    )


_VECTOR_SQL = _vector_sql()

# Warianty z filtrem po dokumentach; kolumna `doc_id` pochodzi z `chunks`.
_DOC_FILTERED_SQL: dict[str, str] = {
    "bm25": _bm25_sql(_DOC_FILTER),
    "fts_and": _fts_sql(FTS_AND_TSQUERY, _DOC_FILTER),
    "fts_or": _fts_sql(FTS_OR_TSQUERY, _DOC_FILTER),
    "vector": _vector_sql(" AND c.doc_id = ANY(%(doc_ids)s)"),
}

_CHUNK_SQL = """
SELECT c.snapshot_id, c.chunk_set_id, c.doc_id, c.ordinal, c.headings,
       c.start_offset, c.end_offset, d.title,
       d.is_synthetic, d.doc_date, d.product_version, d.audience
FROM chunks c
JOIN documents d ON d.snapshot_id = c.snapshot_id AND d.doc_id = c.doc_id
WHERE c.id = %(chunk_id)s
"""

# Fragmenty o numerach w zakresie [ordinal - before, ordinal + after] tego samego
# dokumentu i zestawu; brakujące na krawędziach dokumentu są po prostu pomijane.
_WINDOW_SQL = """
SELECT min(ordinal), max(ordinal), min(start_offset), max(end_offset)
FROM chunks
WHERE chunk_set_id = %(chunk_set_id)s AND doc_id = %(doc_id)s
  AND ordinal BETWEEN %(low)s AND %(high)s
"""

_DOC_BOUNDS_SQL = """
SELECT min(ordinal), max(ordinal)
FROM chunks
WHERE chunk_set_id = %(chunk_set_id)s AND doc_id = %(doc_id)s
"""

_SUBSTRING_SQL = """
SELECT substr(text, %(start)s + 1, %(length)s) FROM documents
WHERE snapshot_id = %(snapshot_id)s AND doc_id = %(doc_id)s
"""

_DOCUMENT_SQL = """
SELECT title, text, is_synthetic, doc_date, product_version, audience
FROM documents
WHERE snapshot_id = %(snapshot_id)s AND doc_id = %(doc_id)s
"""

_DOCUMENT_CHUNKS_SQL = """
SELECT id, ordinal, start_offset, end_offset
FROM chunks
WHERE snapshot_id = %(snapshot_id)s AND doc_id = %(doc_id)s
  AND (%(chunk_set_id)s::text IS NULL OR chunk_set_id = %(chunk_set_id)s)
ORDER BY ordinal
"""

_CORPUS_SQL = """
SELECT s.id, s.revision, s.source, cs.id, cs.variant,
       (SELECT count(*) FROM documents d WHERE d.snapshot_id = s.id),
       (SELECT count(*) FROM chunks c WHERE c.chunk_set_id = cs.id)
FROM chunk_sets cs
JOIN snapshots s ON s.id = cs.snapshot_id
WHERE cs.id = %(chunk_set_id)s
"""

_CHUNK_SET_REPRO_SQL = """
SELECT s.id, s.revision, cs.id, cs.variant, cs.config_sha256, cs.state_sha256
FROM chunk_sets cs
JOIN snapshots s ON s.id = cs.snapshot_id
WHERE cs.id = %(chunk_set_id)s
"""


class RetrievalParams(BaseModel):
    """Parametry wyszukiwania; wchodzą do hasha konfiguracji przebiegu."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    candidate_depth: int = Field(default=100, ge=1)
    rrf_k: int = Field(default=60, ge=0)
    # Tryb wyszukiwania wektorowego; jedyny obsługiwany to dokładny (`_VECTOR_SQL`).
    vector_search: Literal["exact"] = "exact"


DEFAULT_RETRIEVAL_PARAMS = RetrievalParams()


@dataclass(frozen=True)
class RetrievedChunk:
    rank: int
    score: float
    chunk_id: str
    doc_id: str
    title: str
    headings: list[str]
    text: str
    snapshot_id: str = ""
    is_synthetic: bool = False
    doc_date: str | None = None
    product_version: str | None = None
    audience: str | None = None


class EvidenceWindow(BaseModel):
    """Okno dowodu; offsety zaznaczenia są względne do `window_text`."""

    chunk_id: str
    snapshot_id: str
    doc_id: str
    title: str
    headings: list[str]
    window_text: str
    highlight_start: int
    highlight_end: int
    window_ordinal_from: int
    window_ordinal_to: int
    has_more_before: bool
    has_more_after: bool
    is_synthetic: bool = False
    doc_date: str | None = None
    product_version: str | None = None
    audience: str | None = None


class ChunkSpan(BaseModel):
    chunk_id: str
    ordinal: int
    start_offset: int
    end_offset: int


class DocumentText(BaseModel):
    snapshot_id: str
    doc_id: str
    title: str
    text: str
    chunks: list[ChunkSpan]
    is_synthetic: bool = False
    doc_date: str | None = None
    product_version: str | None = None
    audience: str | None = None


class CorpusInfo(BaseModel):
    snapshot_id: str
    revision: str
    revision_short: str
    source: str
    chunk_set_id: str
    variant: str
    document_count: int
    chunk_count: int


class ChunkSetReproInfo(BaseModel):
    """Metadane odtwarzalności zestawu fragmentów (w tym hashe konfiguracji i stanu)."""

    snapshot_id: str
    revision: str
    chunk_set_id: str
    variant: str
    config_sha256: str
    state_sha256: str | None


def _retrieved_chunks(rows: Sequence[Sequence[Any]]) -> list[RetrievedChunk]:
    return [
        RetrievedChunk(
            rank=position,
            score=float(score),
            chunk_id=chunk_id,
            doc_id=doc_id,
            title=title,
            headings=list(headings),
            text=text,
            snapshot_id=snapshot_id,
            is_synthetic=is_synthetic,
            doc_date=doc_date,
            product_version=product_version,
            audience=audience,
        )
        for position, (
            chunk_id,
            doc_id,
            title,
            headings,
            text,
            score,
            snapshot_id,
            is_synthetic,
            doc_date,
            product_version,
            audience,
        ) in enumerate(rows, start=1)
    ]


def _doc_params(doc_ids: list[str] | None) -> dict[str, list[str]]:
    return {} if doc_ids is None else {"doc_ids": doc_ids}


async def _search_text(
    conn: AsyncConnection,
    statement: str,
    query: str,
    *,
    chunk_set_ids: list[str],
    k: int,
    doc_ids: list[str] | None = None,
) -> list[RetrievedChunk]:
    cursor = await conn.execute(
        statement,
        {
            "query": query,
            "chunk_set_ids": chunk_set_ids,
            "k": k,
            **_doc_params(doc_ids),
        },
    )
    return _retrieved_chunks(await cursor.fetchall())


async def search_bm25(
    conn: AsyncConnection,
    query: str,
    *,
    chunk_set_id: str,
    extra_chunk_set_ids: Sequence[str] = (),
    k: int,
) -> list[RetrievedChunk]:
    """Zwraca k najlepszych fragmentów (BM25) z pełnym tekstem i tytułem dokumentu."""
    if k < 1:
        raise ValueError("k musi być dodatnie")
    return await _search_text(
        conn,
        _BM25_SQL,
        query,
        chunk_set_ids=[chunk_set_id, *extra_chunk_set_ids],
        k=k,
    )


async def _search_vector(
    conn: AsyncConnection,
    embedding: str,
    *,
    embedding_config_id: str,
    chunk_set_ids: list[str],
    k: int,
    doc_ids: list[str] | None = None,
) -> list[RetrievedChunk]:
    cursor = await conn.execute(
        _VECTOR_SQL if doc_ids is None else _DOC_FILTERED_SQL["vector"],
        {
            "embedding": embedding,
            "embedding_config_id": embedding_config_id,
            "chunk_set_ids": chunk_set_ids,
            "k": k,
            **_doc_params(doc_ids),
        },
    )
    rows = await cursor.fetchall()
    if not rows:
        # Cosinus zawsze coś zwraca, więc pusty wynik oznacza brak wektorów.
        raise EmbeddingUnavailableError(
            f"brak aktualnych wektorów {embedding_config_id} w przeszukiwanych"
            " zestawach"
        )
    return _retrieved_chunks(rows)


def rrf_fuse(
    rankings: Sequence[Sequence[RetrievedChunk]], *, rrf_k: int, k: int
) -> list[RetrievedChunk]:
    """Reciprocal Rank Fusion po `chunk_id`: `score = Σ 1/(rrf_k + rank)`.

    Rangą jest pozycja na liście wejściowej (od 1). Remis rozstrzyga lepsza
    pojedyncza ranga, potem `chunk_id` w porządku `COLLATE "C"` (zgodnym
    z porównaniem napisów w Pythonie). Wynik to k najlepszych z nowymi rangami.
    """
    if k < 1:
        raise ValueError("k musi być dodatnie")
    chunks: dict[str, RetrievedChunk] = {}
    ranks: dict[str, list[int]] = {}
    for ranking in rankings:
        for rank, chunk in enumerate(ranking, start=1):
            chunks.setdefault(chunk.chunk_id, chunk)
            ranks.setdefault(chunk.chunk_id, []).append(rank)
    scores = {
        chunk_id: math.fsum(1 / (rrf_k + rank) for rank in chunk_ranks)
        for chunk_id, chunk_ranks in ranks.items()
    }
    ordered = sorted(
        chunks,
        key=lambda chunk_id: (-scores[chunk_id], min(ranks[chunk_id]), chunk_id),
    )
    return [
        replace(chunks[chunk_id], rank=position, score=scores[chunk_id])
        for position, chunk_id in enumerate(ordered[:k], start=1)
    ]


async def retrieve(
    conn: AsyncConnection,
    query: str,
    *,
    method: RetrievalMethod,
    chunk_set_id: str,
    extra_chunk_set_ids: Sequence[str] = (),
    k: int,
    embed_query_fn: EmbedQueryFn | None = None,
    params: RetrievalParams = DEFAULT_RETRIEVAL_PARAMS,
    embedding_config_id: str = DEFAULT_EMBEDDING_CONFIG_ID,
    doc_ids: Sequence[str] | None = None,
) -> list[RetrievedChunk]:
    """K najlepszych fragmentów wybraną metodą; porządek jest deterministyczny.

    `vector` i `hybrid` wymagają `embed_query_fn`. Gdy embeddingu zapytania albo
    wektorów w przeszukiwanych zestawach brakuje, zgłaszają
    `EmbeddingUnavailableError`.

    `doc_ids` ogranicza każdą metodę (także obie listy kandydatów RRF) do tych
    dokumentów; `None` oznacza brak filtra.
    """
    if k < 1:
        raise ValueError("k musi być dodatnie")
    if doc_ids is not None and not doc_ids:
        raise ValueError("doc_ids nie może być pustą listą")
    chunk_set_ids = [chunk_set_id, *extra_chunk_set_ids]
    docs = None if doc_ids is None else list(doc_ids)

    if method == "bm25" or method == "fts_and" or method == "fts_or":
        statement = (
            {
                "bm25": _BM25_SQL,
                "fts_and": _FTS_AND_SQL,
                "fts_or": _FTS_OR_SQL,
            }[method]
            if docs is None
            else _DOC_FILTERED_SQL[method]
        )
        return await _search_text(
            conn, statement, query, chunk_set_ids=chunk_set_ids, k=k, doc_ids=docs
        )
    if method != "vector" and method != "hybrid":
        raise ValueError(f"nieznana metoda wyszukiwania: {method}")

    if embed_query_fn is None:
        raise EmbeddingUnavailableError("brak funkcji embeddingu zapytania")
    vector_hits = await _search_vector(
        conn,
        vector_literal(await embed_query_fn(query)),
        embedding_config_id=embedding_config_id,
        chunk_set_ids=chunk_set_ids,
        k=k if method == "vector" else params.candidate_depth,
        doc_ids=docs,
    )
    if method == "vector":
        return vector_hits
    # Głębokość kandydatów jest stała i nie zależy od k.
    bm25_hits = await _search_text(
        conn,
        _BM25_SQL if docs is None else _DOC_FILTERED_SQL["bm25"],
        query,
        chunk_set_ids=chunk_set_ids,
        k=params.candidate_depth,
        doc_ids=docs,
    )
    return rrf_fuse([bm25_hits, vector_hits], rrf_k=params.rrf_k, k=k)


@dataclass(frozen=True)
class RetrievalOutcome:
    """Wynik wyszukiwania aplikacji wraz z informacją o spadku do BM25."""

    chunks: list[RetrievedChunk]
    method_configured: ConfiguredRetrievalMethod
    method_used: ConfiguredRetrievalMethod
    fallback_reason: RetrievalFallbackReason | None = None

    @property
    def info(self) -> RetrievalInfo:
        return RetrievalInfo(
            method_configured=self.method_configured,
            method_used=self.method_used,
            fallback_reason=self.fallback_reason,
        )


async def _embed_within(
    embed_query_fn: EmbedQueryFn | None, query: str, timeout_s: float
) -> list[float]:
    """Wektor zapytania z limitem całego wywołania (limit klienta HTTP dotyczy
    pojedynczych operacji)."""
    if embed_query_fn is None:
        raise EmbeddingUnavailableError("brak funkcji embeddingu zapytania")
    try:
        async with asyncio.timeout(timeout_s):
            return await embed_query_fn(query)
    except TimeoutError as error:
        raise EmbeddingUnavailableError(
            f"embedding zapytania przekroczył {timeout_s} s"
        ) from error


async def retrieve_with_fallback(
    connect: ConnectFn,
    query: str,
    *,
    method: ConfiguredRetrievalMethod,
    chunk_set_id: str,
    extra_chunk_set_ids: Sequence[str] = (),
    k: int,
    embed_query_fn: EmbedQueryFn | None,
    embedding_config_id: str,
    embedding_timeout_s: float,
    params: RetrievalParams = DEFAULT_RETRIEVAL_PARAMS,
    doc_ids: Sequence[str] | None = None,
    on_fallback: Callable[[], None] | None = None,
) -> RetrievalOutcome:
    """`retrieve` metodą z ustawień; bez embeddingów jawnie spada do BM25.

    Łapie wyłącznie `EmbeddingUnavailableError`. Embedding powstaje przed
    otwarciem połączenia, więc wolny serwer embeddingów nie blokuje puli.
    `on_fallback` jest wywoływane przed próbą BM25, więc spadek widać także wtedy,
    gdy ona sama zawiedzie albo zostanie przerwana.
    """
    try:
        precomputed: EmbedQueryFn | None = None
        if method != "bm25":
            vector = await _embed_within(embed_query_fn, query, embedding_timeout_s)

            async def precomputed(_: str) -> list[float]:
                return vector

        async with connect() as conn:
            chunks = await retrieve(
                conn,
                query,
                method=method,
                chunk_set_id=chunk_set_id,
                extra_chunk_set_ids=extra_chunk_set_ids,
                k=k,
                embed_query_fn=precomputed,
                params=params,
                embedding_config_id=embedding_config_id,
                doc_ids=doc_ids,
            )
        return RetrievalOutcome(chunks, method, method)
    except EmbeddingUnavailableError as error:
        # Bez treści zapytania w logu.
        logger.warning("Wyszukiwanie spada z %s do BM25: %s", method, error)
    if on_fallback is not None:
        on_fallback()
    async with connect() as conn:
        chunks = await retrieve(
            conn,
            query,
            method="bm25",
            chunk_set_id=chunk_set_id,
            extra_chunk_set_ids=extra_chunk_set_ids,
            k=k,
            doc_ids=doc_ids,
        )
    return RetrievalOutcome(chunks, method, "bm25", "embeddings_unavailable")


async def get_evidence_window(
    conn: AsyncConnection, chunk_id: str, *, before: int, after: int
) -> EvidenceWindow | None:
    """Okno dowodu: fragment z `before`/`after` sąsiadami jako wycinek dokumentu.

    Fragmenty zachodzą na siebie, więc okno to wycinek `documents.text`, a nie
    sklejenie tekstów fragmentów.
    """
    if before < 0 or after < 0:
        raise ValueError("before i after nie mogą być ujemne")
    cursor = await conn.execute(_CHUNK_SQL, {"chunk_id": chunk_id})
    row = await cursor.fetchone()
    if row is None:
        return None
    (
        snapshot_id,
        chunk_set_id,
        doc_id,
        ordinal,
        headings,
        start,
        end,
        title,
        is_synthetic,
        doc_date,
        product_version,
        audience,
    ) = row

    scope = {"chunk_set_id": chunk_set_id, "doc_id": doc_id}
    cursor = await conn.execute(
        _WINDOW_SQL, {**scope, "low": ordinal - before, "high": ordinal + after}
    )
    window = await cursor.fetchone()
    assert window is not None  # co najmniej sam fragment
    ordinal_from, ordinal_to, window_start, window_end = window

    cursor = await conn.execute(_DOC_BOUNDS_SQL, scope)
    bounds = await cursor.fetchone()
    assert bounds is not None
    first_ordinal, last_ordinal = bounds

    cursor = await conn.execute(
        _SUBSTRING_SQL,
        {
            "snapshot_id": snapshot_id,
            "doc_id": doc_id,
            "start": window_start,
            "length": window_end - window_start,
        },
    )
    text_row = await cursor.fetchone()
    assert text_row is not None
    return EvidenceWindow(
        chunk_id=chunk_id,
        snapshot_id=snapshot_id,
        doc_id=doc_id,
        title=title,
        headings=list(headings),
        window_text=text_row[0],
        highlight_start=start - window_start,
        highlight_end=end - window_start,
        window_ordinal_from=ordinal_from,
        window_ordinal_to=ordinal_to,
        has_more_before=ordinal_from > first_ordinal,
        has_more_after=ordinal_to < last_ordinal,
        is_synthetic=is_synthetic,
        doc_date=doc_date,
        product_version=product_version,
        audience=audience,
    )


async def get_document(
    conn: AsyncConnection,
    snapshot_id: str,
    doc_id: str,
    *,
    chunk_set_id: str | None = None,
) -> DocumentText | None:
    """Cały dokument ze znormalizowanym tekstem i położeniem fragmentów.

    Bez `chunk_set_id` zwraca fragmenty wszystkich zestawów migawki.
    """
    scope = {"snapshot_id": snapshot_id, "doc_id": doc_id}
    cursor = await conn.execute(_DOCUMENT_SQL, scope)
    row = await cursor.fetchone()
    if row is None:
        return None
    title, text, is_synthetic, doc_date, product_version, audience = row
    cursor = await conn.execute(
        _DOCUMENT_CHUNKS_SQL, {**scope, "chunk_set_id": chunk_set_id}
    )
    chunks = [
        ChunkSpan(chunk_id=cid, ordinal=ordinal, start_offset=start, end_offset=end)
        for cid, ordinal, start, end in await cursor.fetchall()
    ]
    return DocumentText(
        snapshot_id=snapshot_id,
        doc_id=doc_id,
        title=title,
        text=text,
        chunks=chunks,
        is_synthetic=is_synthetic,
        doc_date=doc_date,
        product_version=product_version,
        audience=audience,
    )


async def get_corpus_info(conn: AsyncConnection, chunk_set_id: str) -> CorpusInfo:
    """Opis migawki i zestawu fragmentów; `LookupError`, gdy zestawu nie ma."""
    cursor = await conn.execute(_CORPUS_SQL, {"chunk_set_id": chunk_set_id})
    row = await cursor.fetchone()
    if row is None:
        raise LookupError(f"nieznany zestaw fragmentów: {chunk_set_id}")
    snapshot_id, revision, source, set_id, variant, documents, chunks = row
    return CorpusInfo(
        snapshot_id=snapshot_id,
        revision=revision,
        revision_short=revision[:7],
        source=source,
        chunk_set_id=set_id,
        variant=variant,
        document_count=documents,
        chunk_count=chunks,
    )


async def get_chunk_set_repro_info(
    conn: AsyncConnection, chunk_set_id: str
) -> ChunkSetReproInfo:
    """Metadane odtwarzalności zestawu fragmentów; `LookupError`, gdy zestawu nie ma."""
    cursor = await conn.execute(_CHUNK_SET_REPRO_SQL, {"chunk_set_id": chunk_set_id})
    row = await cursor.fetchone()
    if row is None:
        raise LookupError(f"nieznany zestaw fragmentów: {chunk_set_id}")
    snapshot_id, revision, set_id, variant, config_sha256, state_sha256 = row
    return ChunkSetReproInfo(
        snapshot_id=snapshot_id,
        revision=revision,
        chunk_set_id=set_id,
        variant=variant,
        config_sha256=config_sha256,
        state_sha256=state_sha256,
    )
