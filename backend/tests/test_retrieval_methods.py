"""Metody wyszukiwania na mini-migawce ze sztucznymi deterministycznymi wektorami."""

import math
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import psycopg
import pytest
from psycopg import AsyncConnection
from pydantic import ValidationError

from app.embeddings import EmbeddingUnavailableError
from app.retrieval import (
    _VECTOR_SQL,
    RetrievalMethod,
    RetrievalParams,
    retrieve,
    rrf_fuse,
    search_bm25,
)
from app.techqa.search import search_chunks
from tests.embedding_helpers import build_fake_embeddings, fake_vector
from tests.synthetic.helpers import ANCHOR_DOC_ID, SYNTHETIC_DOC_ID, import_both
from tests.techqa.helpers import CHUNK_SET_ID

pytestmark = [pytest.mark.db, pytest.mark.anyio]

SYNTHETIC_CHUNK_SET_ID = "synthetic@v1/sections-v1"
QUERY = "nproc value for WebSphere on Linux"
ALL_METHODS: list[RetrievalMethod] = ["bm25", "vector", "hybrid", "fts_and", "fts_or"]


def embed_as(text: str) -> Callable[[str], Awaitable[list[float]]]:
    """Wektor zapytania równy sztucznemu wektorowi podanego tekstu."""

    async def embed(_query: str) -> list[float]:
        return fake_vector(text)

    return embed


async def embed_query_text(query: str) -> list[float]:
    return fake_vector(query)


@pytest.fixture
def corpus(conn: psycopg.Connection, tmp_path: Path) -> psycopg.Connection:
    """Mini-migawka TechQA i syntetyczna, obie z wektorami."""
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


def _chunk_texts(conn: psycopg.Connection, chunk_set_id: str) -> dict[str, str]:
    return dict(
        conn.execute(
            "SELECT id, text FROM chunks WHERE chunk_set_id = %s", (chunk_set_id,)
        ).fetchall()
    )


def _cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    return dot / (math.hypot(*left) * math.hypot(*right))


async def test_vector_orders_by_cosine_similarity(
    corpus: psycopg.Connection, aconn: AsyncConnection
) -> None:
    texts = _chunk_texts(corpus, CHUNK_SET_ID)
    target_id = sorted(texts)[3]
    query_vector = fake_vector(texts[target_id])
    expected = sorted(
        texts,
        key=lambda cid: (-_cosine(query_vector, fake_vector(texts[cid])), cid),
    )

    hits = await retrieve(
        aconn,
        "dowolne",
        method="vector",
        chunk_set_id=CHUNK_SET_ID,
        k=5,
        embed_query_fn=embed_as(texts[target_id]),
    )

    assert [h.chunk_id for h in hits] == expected[:5]
    assert [h.rank for h in hits] == [1, 2, 3, 4, 5]
    assert hits[0].chunk_id == target_id
    assert hits[0].score == pytest.approx(1.0, abs=1e-5)
    assert [h.score for h in hits] == pytest.approx(
        [_cosine(query_vector, fake_vector(texts[cid])) for cid in expected[:5]],
        abs=1e-5,
    )
    row = corpus.execute(
        "SELECT c.text, d.title FROM chunks c JOIN documents d USING"
        " (snapshot_id, doc_id) WHERE c.id = %s",
        (hits[0].chunk_id,),
    ).fetchone()
    assert row == (hits[0].text, hits[0].title)


async def test_vector_breaks_ties_by_chunk_id(
    corpus: psycopg.Connection, aconn: AsyncConnection
) -> None:
    texts = _chunk_texts(corpus, CHUNK_SET_ID)
    tied = sorted(texts)[:3]
    corpus.execute(
        "UPDATE chunk_embeddings SET embedding = %s::vector WHERE chunk_id = ANY(%s)",
        (str(fake_vector("remis")), tied),
    )

    hits = await retrieve(
        aconn,
        "dowolne",
        method="vector",
        chunk_set_id=CHUNK_SET_ID,
        k=3,
        embed_query_fn=embed_as("remis"),
    )

    assert [h.chunk_id for h in hits] == tied


async def test_vector_skips_vectors_of_outdated_text(
    corpus: psycopg.Connection, aconn: AsyncConnection
) -> None:
    texts = _chunk_texts(corpus, CHUNK_SET_ID)
    target_id = sorted(texts)[0]
    corpus.execute(
        "UPDATE chunks SET search_sha256 = 'zmieniony' WHERE id = %s", (target_id,)
    )

    hits = await retrieve(
        aconn,
        "dowolne",
        method="vector",
        chunk_set_id=CHUNK_SET_ID,
        k=len(texts),
        embed_query_fn=embed_as(texts[target_id]),
    )

    assert len(hits) == len(texts) - 1
    assert target_id not in {h.chunk_id for h in hits}


async def test_vector_query_cannot_use_hnsw_index(
    corpus: psycopg.Connection, aconn: AsyncConnection
) -> None:
    """Wyszukiwanie jest dokładne także wtedy, gdy planner unika innych ścieżek."""
    for setting in ("enable_seqscan", "enable_bitmapscan", "enable_sort"):
        await aconn.execute(f"SET {setting} = off")
    await aconn.execute("SET max_parallel_workers_per_gather = 0")

    async def explain(statement: str, params: dict[str, object]) -> str:
        cursor = await aconn.execute("EXPLAIN (COSTS OFF) " + statement, params)
        return "\n".join(row[0] for row in await cursor.fetchall())

    params: dict[str, object] = {
        "embedding": str(fake_vector("q")),
        "embedding_config_id": "bge-m3@1024",
        "chunk_set_ids": [CHUNK_SET_ID],
        "k": 5,
    }
    # Kontrola testu: przy tych ustawieniach porządek po samej odległości
    # idzie przez HNSW.
    control = await explain(
        "SELECT c.id FROM chunk_embeddings e"
        " JOIN chunks c ON c.id = e.chunk_id AND c.search_sha256 = e.search_sha256"
        " WHERE e.embedding_config_id = %(embedding_config_id)s"
        " AND e.chunk_set_id = ANY(%(chunk_set_ids)s)"
        " ORDER BY e.embedding <=> %(embedding)s::vector,"
        ' e.chunk_id COLLATE "C" LIMIT %(k)s',
        params,
    )
    plan = await explain(_VECTOR_SQL, params)

    assert "chunk_embeddings_hnsw_idx" in control
    assert "chunk_embeddings_hnsw_idx" not in plan


def test_vector_search_mode_is_explicit_in_params() -> None:
    assert RetrievalParams().model_dump() == {
        "candidate_depth": 100,
        "rrf_k": 60,
        "vector_search": "exact",
    }
    with pytest.raises(ValidationError):
        RetrievalParams.model_validate({"vector_search": "hnsw"})
    with pytest.raises(ValidationError):
        RetrievalParams.model_validate({"hnsw_ef_search": 200})


async def test_hybrid_is_deterministic_fusion_of_both_lists(
    aconn: AsyncConnection,
) -> None:
    params = RetrievalParams(candidate_depth=6)

    async def run(method: RetrievalMethod, k: int) -> list[str]:
        hits = await retrieve(
            aconn,
            "restart server",
            method=method,
            chunk_set_id=CHUNK_SET_ID,
            k=k,
            embed_query_fn=embed_query_text,
            params=params,
        )
        assert [h.rank for h in hits] == list(range(1, len(hits) + 1))
        return [h.chunk_id for h in hits]

    bm25 = await search_bm25(aconn, "restart server", chunk_set_id=CHUNK_SET_ID, k=6)
    vector = await retrieve(
        aconn,
        "restart server",
        method="vector",
        chunk_set_id=CHUNK_SET_ID,
        k=6,
        embed_query_fn=embed_query_text,
    )
    expected = [c.chunk_id for c in rrf_fuse([bm25, vector], rrf_k=60, k=10)]

    first = await run("hybrid", 10)

    assert bm25
    assert first == expected
    assert await run("hybrid", 10) == first
    # Głębokość kandydatów nie zależy od k.
    assert await run("hybrid", 2) == first[:2]


@pytest.mark.parametrize("method", ALL_METHODS)
async def test_chunk_sets_are_isolated(
    aconn: AsyncConnection, method: RetrievalMethod
) -> None:
    async def run(extra: list[str]) -> list[str]:
        hits = await retrieve(
            aconn,
            "nproc",
            method=method,
            chunk_set_id=CHUNK_SET_ID,
            extra_chunk_set_ids=extra,
            k=200,
            embed_query_fn=embed_query_text,
        )
        return [h.doc_id for h in hits]

    base_only = await run([])
    both = await run([SYNTHETIC_CHUNK_SET_ID])

    assert ANCHOR_DOC_ID in base_only
    assert SYNTHETIC_DOC_ID not in base_only
    assert SYNTHETIC_DOC_ID in both


async def test_fts_or_finds_what_fts_and_does_not(aconn: AsyncConnection) -> None:
    query = "restarting nproc zzzunknownterm"

    async def run(method: RetrievalMethod) -> set[str]:
        hits = await retrieve(
            aconn, query, method=method, chunk_set_id=CHUNK_SET_ID, k=50
        )
        return {h.doc_id for h in hits}

    assert await run("fts_and") == set()
    assert {ANCHOR_DOC_ID, "multiline_title"} <= await run("fts_or")


async def test_fts_and_matches_cli_fts_order(
    corpus: psycopg.Connection, aconn: AsyncConnection
) -> None:
    sync_hits = search_chunks(
        corpus, "restart server", method="fts", chunk_set_id=CHUNK_SET_ID, k=20
    )
    hits = await retrieve(
        aconn, "restart server", method="fts_and", chunk_set_id=CHUNK_SET_ID, k=20
    )

    assert sync_hits
    assert [h.chunk_id for h in hits] == [h.chunk_id for h in sync_hits]


@pytest.mark.parametrize(
    "query",
    [
        "",
        "the and of",
        "restart & | ! ( ) :* <-> server",
        "it's a 'quote' \\ back\\slash '' \\'",
        r"C:\Program\ Files\'x http://example.com/a'b?c=\d",
        "&|()\"'",
    ],
)
async def test_fts_or_accepts_any_text(aconn: AsyncConnection, query: str) -> None:
    hits = await retrieve(aconn, query, method="fts_or", chunk_set_id=CHUNK_SET_ID, k=5)

    assert len(hits) <= 5


@pytest.mark.parametrize("method", ["vector", "hybrid"])
async def test_vector_methods_without_embed_function_raise(
    aconn: AsyncConnection, method: RetrievalMethod
) -> None:
    with pytest.raises(EmbeddingUnavailableError):
        await retrieve(aconn, "restart", method=method, chunk_set_id=CHUNK_SET_ID, k=5)


@pytest.mark.parametrize("method", ["vector", "hybrid"])
async def test_vector_methods_propagate_embedding_failure(
    aconn: AsyncConnection, method: RetrievalMethod
) -> None:
    async def failing(_query: str) -> list[float]:
        raise EmbeddingUnavailableError("Ollama nie odpowiada")

    with pytest.raises(EmbeddingUnavailableError, match="Ollama"):
        await retrieve(
            aconn,
            "restart",
            method=method,
            chunk_set_id=CHUNK_SET_ID,
            k=5,
            embed_query_fn=failing,
        )


@pytest.mark.parametrize("method", ["vector", "hybrid"])
async def test_vector_methods_without_vectors_raise_instead_of_empty_list(
    corpus: psycopg.Connection, aconn: AsyncConnection, method: RetrievalMethod
) -> None:
    corpus.execute("DELETE FROM chunk_embeddings")

    with pytest.raises(EmbeddingUnavailableError, match="brak aktualnych wektorów"):
        await retrieve(
            aconn,
            "restart",
            method=method,
            chunk_set_id=CHUNK_SET_ID,
            k=5,
            embed_query_fn=embed_query_text,
        )


@pytest.mark.parametrize("method", ALL_METHODS)
async def test_non_positive_k_is_rejected(
    aconn: AsyncConnection, method: RetrievalMethod
) -> None:
    with pytest.raises(ValueError, match="k"):
        await retrieve(
            aconn,
            "restart",
            method=method,
            chunk_set_id=CHUNK_SET_ID,
            k=0,
            embed_query_fn=embed_query_text,
        )
