"""Filtr po dokumencie w wyszukiwaniu (ewaluacja audytu)."""

import hashlib
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
import pytest
from psycopg import AsyncConnection

from app import retrieval
from app.embeddings import EmbeddingUnavailableError
from app.evals.audit_runner import read_searchable_doc_ids
from app.retrieval import (
    RetrievalMethod,
    RetrievalParams,
    RetrievedChunk,
    retrieve,
    retrieve_with_fallback,
)
from tests.embedding_helpers import build_fake_embeddings, fake_vector
from tests.synthetic.helpers import ANCHOR_DOC_ID, import_both
from tests.techqa.helpers import CHUNK_SET_ID, SNAPSHOT_ID

SYNTHETIC_CHUNK_SET_ID = "synthetic@v1/sections-v1"
ALL_METHODS: list[RetrievalMethod] = ["bm25", "vector", "hybrid", "fts_and", "fts_or"]
OTHER_DOC_ID = "multiline_title"
QUERY = "restart server"

# SHA-256 tekstów zapytań bez filtra: dodanie filtra nie zmienia zapytań aplikacji.
# BM25 i wektory zmieniły się w S-12 (migracja 0009: search_text, search_sha256).
UNFILTERED_SQL_SHA256 = {
    "_BM25_SQL": "5ee10e487b127cdc67994ff30a5d35968a596580bc1de801a6b86480d6b88a2a",
    "_FTS_AND_SQL": "b45dcaaa5d65292cc841cc360043317d0a08fa65ceea9f253a17401b67e49ec9",
    "_FTS_OR_SQL": "8cfde27fe180b14550dd91bd8c5c43db3f47a9921535d206b2561a1d93b46d1b",
    "_VECTOR_SQL": "e948558a41fc7065c3327f5e238cf061d3ffe22953a48211c05271a871d941d9",
}


def test_unfiltered_query_texts_are_unchanged() -> None:
    actual = {
        name: hashlib.sha256(getattr(retrieval, name).encode()).hexdigest()
        for name in UNFILTERED_SQL_SHA256
    }

    assert actual == UNFILTERED_SQL_SHA256


@pytest.mark.parametrize(
    ("method", "unfiltered"),
    [
        ("bm25", "_BM25_SQL"),
        ("fts_and", "_FTS_AND_SQL"),
        ("fts_or", "_FTS_OR_SQL"),
        ("vector", "_VECTOR_SQL"),
    ],
)
def test_filtered_query_differs_only_by_the_filter_before_limit(
    method: str, unfiltered: str
) -> None:
    filtered = retrieval._DOC_FILTERED_SQL[method]
    column = "c.doc_id" if method == "vector" else "doc_id"
    clause = f" AND {column} = ANY(%(doc_ids)s)"

    assert filtered.count(clause) == 1
    assert filtered.index(clause) < filtered.index("LIMIT %(k)s")
    assert filtered.replace(clause, "") == getattr(retrieval, unfiltered)


@pytest.fixture
def corpus(conn: psycopg.Connection, tmp_path: Path) -> psycopg.Connection:
    import_both(conn, tmp_path)
    build_fake_embeddings(conn, [CHUNK_SET_ID, SYNTHETIC_CHUNK_SET_ID])
    return conn


@pytest.fixture
async def aconn(
    corpus: psycopg.Connection, temp_database: str
) -> AsyncIterator[AsyncConnection]:
    async with await AsyncConnection.connect(
        temp_database, autocommit=True
    ) as connection:
        yield connection


async def embed_query_text(query: str) -> list[float]:
    return fake_vector(query)


async def _hits(
    aconn: AsyncConnection,
    method: RetrievalMethod,
    *,
    doc_ids: Sequence[str] | None,
    k: int = 200,
    query: str = QUERY,
    params: RetrievalParams = retrieval.DEFAULT_RETRIEVAL_PARAMS,
) -> list[RetrievedChunk]:
    return await retrieve(
        aconn,
        query,
        method=method,
        chunk_set_id=CHUNK_SET_ID,
        extra_chunk_set_ids=[SYNTHETIC_CHUNK_SET_ID],
        k=k,
        embed_query_fn=embed_query_text,
        params=params,
        doc_ids=doc_ids,
    )


@pytest.mark.db
@pytest.mark.anyio
@pytest.mark.parametrize("method", ALL_METHODS)
async def test_filter_returns_only_given_documents(
    aconn: AsyncConnection, method: RetrievalMethod
) -> None:
    unfiltered = await _hits(aconn, method, doc_ids=None)
    found = list(dict.fromkeys(hit.doc_id for hit in unfiltered))
    assert len(found) >= 2, "filtr musi mieć co odrzucić"
    first, second = found[-1], found[-2]

    single = await _hits(aconn, method, doc_ids=[first])
    both = await _hits(aconn, method, doc_ids=[first, second])

    assert {hit.doc_id for hit in single} == {first}
    assert {hit.doc_id for hit in both} == {first, second}
    assert [hit.rank for hit in both] == list(range(1, len(both) + 1))
    if method != "hybrid":
        # Filtr zawęża zbiór, ale nie zmienia ocen ani wzajemnej kolejności.
        expected = [
            (hit.chunk_id, hit.score)
            for hit in unfiltered
            if hit.doc_id in {first, second}
        ]
        assert [hit.chunk_id for hit in both] == [chunk_id for chunk_id, _ in expected]
        assert [hit.score for hit in both] == pytest.approx(
            [score for _, score in expected]
        )


@pytest.mark.db
@pytest.mark.anyio
@pytest.mark.parametrize("method", ALL_METHODS)
async def test_filter_applies_before_limit_and_to_rrf_candidates(
    aconn: AsyncConnection, method: RetrievalMethod
) -> None:
    unfiltered = await _hits(aconn, method, doc_ids=None)
    # Dokument, którego nie ma w pierwszym wyniku bez filtra.
    target = next(
        hit.doc_id for hit in unfiltered if hit.doc_id != unfiltered[0].doc_id
    )

    hits = await _hits(
        aconn,
        method,
        doc_ids=[target],
        k=1,
        params=RetrievalParams(candidate_depth=1),
    )

    assert [hit.doc_id for hit in hits] == [target]


@pytest.mark.db
@pytest.mark.anyio
@pytest.mark.parametrize("embeddings_available", [True, False])
async def test_fallback_keeps_the_document_filter(
    corpus: psycopg.Connection, temp_database: str, embeddings_available: bool
) -> None:
    @asynccontextmanager
    async def connect() -> AsyncIterator[AsyncConnection]:
        async with await AsyncConnection.connect(temp_database) as connection:
            yield connection

    async def embed(query: str) -> list[float]:
        if not embeddings_available:
            raise EmbeddingUnavailableError("niedostępne")
        return fake_vector(query)

    outcome = await retrieve_with_fallback(
        connect,
        QUERY,
        method="hybrid",
        chunk_set_id=CHUNK_SET_ID,
        k=50,
        embed_query_fn=embed,
        embedding_config_id="bge-m3@1024",
        embedding_timeout_s=5,
        doc_ids=[OTHER_DOC_ID],
    )

    assert outcome.method_used == ("hybrid" if embeddings_available else "bm25")
    assert {hit.doc_id for hit in outcome.chunks} == {OTHER_DOC_ID}


@pytest.mark.anyio
async def test_empty_document_list_is_rejected() -> None:
    with pytest.raises(ValueError, match="doc_ids"):
        await retrieve(
            None,  # type: ignore[arg-type]
            QUERY,
            method="bm25",
            chunk_set_id=CHUNK_SET_ID,
            k=1,
            doc_ids=[],
        )


@pytest.mark.db
@pytest.mark.anyio
async def test_searchable_doc_ids_follow_identical_copies(
    aconn: AsyncConnection,
) -> None:
    found = await read_searchable_doc_ids(
        aconn,
        snapshot_id=SNAPSHOT_ID,
        chunk_set_id=CHUNK_SET_ID,
        doc_ids=[ANCHOR_DOC_ID, "dup_a", "dup_b", "no-such-doc"],
    )

    assert found == {ANCHOR_DOC_ID: ANCHOR_DOC_ID, "dup_a": "dup_a", "dup_b": "dup_a"}
