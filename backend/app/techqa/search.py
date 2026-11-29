"""Wyszukiwanie kontrolne we fragmentach: BM25 (pg_search) i tsvector, zwykły SQL."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import psycopg
from psycopg import AsyncConnection

SNIPPET_CHARS = 200

Method = Literal["bm25", "fts"]

# Dopasowanie idzie po `search_text` (przy wariancie z kontekstem LLM to kontekst
# i tekst), także w kolumnie `tsv`; wyniki zwracają sam `text`.
# Kanoniczny warunek i kolejność BM25; współdzielone z `app.retrieval` (wariant async).
BM25_WHERE = "chunk_set_id = ANY(%(chunk_set_ids)s) AND search_text ||| %(query)s"
BM25_ORDER_BY = 'pdb.score(id) DESC, id COLLATE "C"'

_BM25_SQL = f"""
SELECT id, doc_id, headings, left(text, %(snippet)s), pdb.score(id)::float8
FROM chunks
WHERE {BM25_WHERE}
ORDER BY {BM25_ORDER_BY}
LIMIT %(k)s
"""

# Warunek i kolejność FTS dla zapytania `q` (tsquery); współdzielone z `app.retrieval`.
FTS_AND_TSQUERY = "websearch_to_tsquery('english', %(query)s)"
FTS_WHERE = "chunk_set_id = ANY(%(chunk_set_ids)s) AND tsv @@ q"
FTS_ORDER_BY = 'ts_rank_cd(tsv, q) DESC, id COLLATE "C"'

# Wariant OR: leksemy z `to_tsvector('english', …)` (tokenizacja jak w kolumnie `tsv`)
# połączone przez `|`. Leksemy są już po stemmingu, więc idą wprost do typu tsquery
# (`to_tsquery` stemowałby je drugi raz). Cytowanie z podwojeniem `\` i `'` sprawia,
# że treść pytania nie może stać się operatorem. Bez leksemów wynik to NULL.
FTS_OR_TSQUERY = r"""CAST((
    SELECT string_agg(
        '''' || replace(replace(lexeme, '\', '\\'), '''', '''''') || '''', ' | '
    )
    FROM unnest(tsvector_to_array(to_tsvector('english', %(query)s))) AS lexeme
) AS tsquery)"""

_FTS_SQL = f"""
SELECT id, doc_id, headings, left(text, %(snippet)s), ts_rank_cd(tsv, q)::float8
FROM chunks, {FTS_AND_TSQUERY} AS q
WHERE {FTS_WHERE}
ORDER BY {FTS_ORDER_BY}
LIMIT %(k)s
"""


@dataclass(frozen=True)
class SearchHit:
    rank: int
    score: float
    chunk_id: str
    doc_id: str
    headings: list[str]
    snippet: str


def search_chunks(
    conn: psycopg.Connection,
    query: str,
    *,
    method: Method,
    chunk_set_id: str,
    extra_chunk_set_ids: Sequence[str] = (),
    k: int = 10,
) -> list[SearchHit]:
    """Zwraca k najlepszych fragmentów zestawu; remisy rozstrzyga `id`."""
    if k < 1:
        raise ValueError("k musi być dodatnie")
    statement = _BM25_SQL if method == "bm25" else _FTS_SQL
    params = {
        "query": query,
        "chunk_set_ids": [chunk_set_id, *extra_chunk_set_ids],
        "k": k,
        "snippet": SNIPPET_CHARS,
    }
    rows = conn.execute(statement, params).fetchall()
    return [
        SearchHit(
            rank=position,
            score=float(score),
            chunk_id=chunk_id,
            doc_id=doc_id,
            headings=list(headings),
            snippet=snippet,
        )
        for position, (chunk_id, doc_id, headings, snippet, score) in enumerate(
            rows, start=1
        )
    ]


async def resolve_active_chunk_set_ids(
    conn: AsyncConnection,
    base_chunk_set_id: str,
    *,
    include_synthetic: bool,
    synthetic_chunk_set_id: str,
) -> list[str]:
    """Zestawy do przeszukania: baza, a gdy zestaw syntetyczny istnieje, także on."""
    if not include_synthetic or synthetic_chunk_set_id == base_chunk_set_id:
        return [base_chunk_set_id]
    cursor = await conn.execute(
        "SELECT 1 FROM chunk_sets WHERE id = %s", (synthetic_chunk_set_id,)
    )
    if await cursor.fetchone() is None:
        return [base_chunk_set_id]
    return [base_chunk_set_id, synthetic_chunk_set_id]
