from pathlib import Path

import psycopg
import pytest

from app.embeddings import EmbeddingUnavailableError
from app.embeddings_index import (
    HNSW_EF_CONSTRUCTION,
    HNSW_M,
    BuildProgress,
    Coverage,
    EmbeddingBuildError,
    build_embeddings,
    embedding_coverage,
    missing_vector_warnings,
)
from app.techqa.chunking import ChunkerConfig
from app.techqa.importer import import_snapshot
from tests.embedding_helpers import (
    EMBEDDING_CONFIG_ID,
    FakeEmbedder,
    build_fake_embeddings,
    fake_settings,
)
from tests.techqa.helpers import (
    CHUNK_SET_ID,
    OTHER_REVISION,
    build_snapshot,
)

pytestmark = pytest.mark.db


def _scalar(conn: psycopg.Connection, query: str, *params: object) -> int:
    row = conn.execute(query, params).fetchone()
    assert row is not None
    return int(row[0])


def _chunk_count(conn: psycopg.Connection) -> int:
    return _scalar(
        conn, "SELECT count(*) FROM chunks WHERE chunk_set_id = %s", CHUNK_SET_ID
    )


def _distinct_texts(conn: psycopg.Connection) -> int:
    return _scalar(
        conn,
        "SELECT count(DISTINCT search_sha256) FROM chunks WHERE chunk_set_id = %s",
        CHUNK_SET_ID,
    )


def _coverage(conn: psycopg.Connection, chunk_set_id: str = CHUNK_SET_ID) -> Coverage:
    return embedding_coverage(
        conn, embedding_config_id=EMBEDDING_CONFIG_ID, chunk_set_ids=[chunk_set_id]
    )


def test_hnsw_index_matches_declared_parameters(
    conn: psycopg.Connection,
) -> None:
    row = conn.execute(
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'chunk_embeddings_hnsw_idx'"
    ).fetchone()
    assert row is not None
    assert "hnsw (embedding vector_cosine_ops)" in row[0]
    assert f"m='{HNSW_M}'" in row[0]
    assert f"ef_construction='{HNSW_EF_CONSTRUCTION}'" in row[0]


def test_first_build_covers_set_and_second_encodes_nothing(
    imported_conn: psycopg.Connection,
) -> None:
    total = _chunk_count(imported_conn)
    assert _coverage(imported_conn) == Coverage(total=total, current=0, missing=total)

    first = FakeEmbedder()
    report = build_fake_embeddings(imported_conn, [CHUNK_SET_ID], first, batch_size=3)

    assert report.embedded == len(first.texts) == _distinct_texts(imported_conn)
    assert report.embedded + report.reused == total
    assert (report.skipped_current, report.removed_stale) == (0, 0)
    assert max(len(batch) for batch in first.batches) <= 3
    assert _coverage(imported_conn) == Coverage(total=total, current=total, missing=0)
    row = imported_conn.execute(
        "SELECT id, config ->> 'model', length(config_sha256) FROM embedding_configs"
    ).fetchone()
    assert row == (EMBEDDING_CONFIG_ID, "bge-m3", 64)

    second = FakeEmbedder()
    again = build_fake_embeddings(imported_conn, [CHUNK_SET_ID], second)

    assert second.batches == []
    assert (again.embedded, again.reused, again.removed_stale) == (0, 0, 0)
    assert again.skipped_current == total


def test_vectors_survive_reimport_and_are_reused_by_text(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    (tmp_path / "first").mkdir()
    data_dir, manifest = build_snapshot(tmp_path / "first")
    import_snapshot(conn, data_dir, manifest, ChunkerConfig())
    build_fake_embeddings(conn, [CHUNK_SET_ID])
    total = _chunk_count(conn)

    # Ta sama rewizja: te same id i teksty, więc wiersze zostają aktualne.
    import_snapshot(conn, data_dir, manifest, ChunkerConfig())
    embedder = FakeEmbedder()
    same = build_fake_embeddings(conn, [CHUNK_SET_ID], embedder)

    assert (same.embedded, same.reused, same.skipped_current) == (0, 0, total)

    # Inna rewizja tych samych dokumentów: nowe id, wektory kopiowane po hashu.
    (tmp_path / "second").mkdir()
    other_dir, other_manifest = build_snapshot(
        tmp_path / "second", revision=OTHER_REVISION
    )
    import_snapshot(conn, other_dir, other_manifest, ChunkerConfig())
    other_set = other_manifest.chunk_set_id(ChunkerConfig())
    moved = build_fake_embeddings(conn, [other_set], embedder)

    assert moved.reused == total
    assert moved.embedded == 0
    assert embedder.batches == []
    assert _coverage(conn, other_set).missing == 0


def test_changed_text_gets_new_vector(imported_conn: psycopg.Connection) -> None:
    build_fake_embeddings(imported_conn, [CHUNK_SET_ID])
    row = imported_conn.execute(
        "SELECT id FROM chunks WHERE chunk_set_id = %s ORDER BY id LIMIT 1",
        (CHUNK_SET_ID,),
    ).fetchone()
    assert row is not None
    chunk_id = row[0]
    old = imported_conn.execute(
        "SELECT embedding::text FROM chunk_embeddings WHERE chunk_id = %s", (chunk_id,)
    ).fetchone()
    imported_conn.execute(
        "UPDATE chunks SET text = 'zupełnie nowa treść',"
        " search_sha256 = 'nowy-hash' WHERE id = %s",
        (chunk_id,),
    )
    assert _coverage(imported_conn).missing == 1

    embedder = FakeEmbedder()
    report = build_fake_embeddings(imported_conn, [CHUNK_SET_ID], embedder)

    assert embedder.texts == ["zupełnie nowa treść"]
    assert (report.embedded, report.reused) == (1, 0)
    new = imported_conn.execute(
        "SELECT embedding::text, search_sha256 FROM chunk_embeddings"
        " WHERE chunk_id = %s",
        (chunk_id,),
    ).fetchone()
    assert old is not None and new is not None
    assert new[0] != old[0]
    assert new[1] == "nowy-hash"
    assert _coverage(imported_conn).missing == 0


def test_swapped_texts_reuse_vectors_before_they_are_overwritten(
    imported_conn: psycopg.Connection,
) -> None:
    build_fake_embeddings(imported_conn, [CHUNK_SET_ID])
    rows = imported_conn.execute(
        "SELECT DISTINCT ON (search_sha256) id, text, search_sha256 FROM chunks"
        " WHERE chunk_set_id = %s AND search_sha256 IN"
        " (SELECT search_sha256 FROM chunks GROUP BY search_sha256"
        " HAVING count(*) = 1)",
        (CHUNK_SET_ID,),
    ).fetchall()
    (first_id, first_text, first_sha), (second_id, second_text, second_sha) = rows[:2]
    for chunk_id, text, sha in (
        (first_id, second_text, second_sha),
        (second_id, first_text, first_sha),
    ):
        imported_conn.execute(
            "UPDATE chunks SET text = %s, search_sha256 = %s WHERE id = %s",
            (text, sha, chunk_id),
        )

    embedder = FakeEmbedder()
    report = build_fake_embeddings(
        imported_conn, [CHUNK_SET_ID], embedder, batch_size=1
    )

    assert embedder.batches == []
    assert (report.embedded, report.reused) == (0, 2)


def test_removed_chunks_are_cleaned(imported_conn: psycopg.Connection) -> None:
    build_fake_embeddings(imported_conn, [CHUNK_SET_ID])
    total = _chunk_count(imported_conn)
    imported_conn.execute(
        "DELETE FROM chunks WHERE id IN (SELECT id FROM chunks"
        " WHERE chunk_set_id = %s ORDER BY id LIMIT 2)",
        (CHUNK_SET_ID,),
    )

    report = build_fake_embeddings(imported_conn, [CHUNK_SET_ID])

    assert report.removed_stale == 2
    assert report.skipped_current == total - 2
    assert _scalar(imported_conn, "SELECT count(*) FROM chunk_embeddings") == total - 2


def test_interrupted_build_keeps_saved_batches_and_resumes(
    imported_conn: psycopg.Connection,
) -> None:
    total = _chunk_count(imported_conn)
    with pytest.raises(RuntimeError, match="przerwana"):
        build_fake_embeddings(
            imported_conn, [CHUNK_SET_ID], FakeEmbedder(fail_after=2), batch_size=2
        )
    saved = _coverage(imported_conn).current
    assert 4 <= saved < total

    progress: list[BuildProgress] = []
    report = build_embeddings(
        imported_conn,
        settings=fake_settings(),
        chunk_set_ids=[CHUNK_SET_ID],
        batch_size=2,
        embed_fn=FakeEmbedder(),
        progress=progress.append,
    )

    assert report.skipped_current == saved
    assert report.embedded + report.reused == total - saved
    assert progress[-1].done == progress[-1].total == total - saved
    assert _coverage(imported_conn).missing == 0


def test_wrong_vector_size_is_rejected(imported_conn: psycopg.Connection) -> None:
    with pytest.raises(EmbeddingUnavailableError, match="3 wymiarów"):
        build_embeddings(
            imported_conn,
            settings=fake_settings(),
            chunk_set_ids=[CHUNK_SET_ID],
            batch_size=4,
            embed_fn=lambda texts: [[1.0, 2.0, 3.0] for _ in texts],
        )


def test_unknown_chunk_set_is_rejected(imported_conn: psycopg.Connection) -> None:
    with pytest.raises(LookupError, match="brak-zestawu"):
        build_fake_embeddings(imported_conn, [CHUNK_SET_ID, "brak-zestawu"])
    with pytest.raises(LookupError):
        _coverage(imported_conn, "brak-zestawu")


def test_config_with_different_hash_is_rejected(
    imported_conn: psycopg.Connection,
) -> None:
    build_fake_embeddings(imported_conn, [CHUNK_SET_ID])
    other_provider = fake_settings().model_copy(
        update={"embedding_base_url": "https://api.openai.com/v1"}
    )

    with pytest.raises(EmbeddingBuildError, match="innym hashem"):
        build_embeddings(
            imported_conn,
            settings=other_provider,
            chunk_set_ids=[CHUNK_SET_ID],
            batch_size=4,
            embed_fn=FakeEmbedder(),
        )


def test_connection_without_autocommit_is_rejected(
    imported_conn: psycopg.Connection, temp_database: str
) -> None:
    with psycopg.connect(temp_database) as transactional:
        with pytest.raises(ValueError, match="autocommit"):
            build_fake_embeddings(transactional, [CHUNK_SET_ID])


def test_missing_vector_warnings_name_the_incomplete_set(
    imported_conn: psycopg.Connection,
) -> None:
    settings = fake_settings().model_copy(
        update={
            "retrieval_method": "hybrid",
            "include_synthetic": False,
            "chunk_set_id": CHUNK_SET_ID,
        }
    )
    total = _chunk_count(imported_conn)

    before = missing_vector_warnings(imported_conn, settings)

    assert len(before) == 1
    assert f"Brakuje {total} z {total}" in before[0]
    assert CHUNK_SET_ID in before[0]
    bm25 = settings.model_copy(update={"retrieval_method": "bm25"})
    assert missing_vector_warnings(imported_conn, bm25) == []

    build_fake_embeddings(imported_conn, [CHUNK_SET_ID], FakeEmbedder())

    assert missing_vector_warnings(imported_conn, settings) == []
