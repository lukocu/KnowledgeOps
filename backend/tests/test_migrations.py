import os
import shutil
from pathlib import Path

import psycopg
import pytest

from app.migrations import MIGRATIONS_DIR, MigrationError, apply_migrations

pytestmark = [
    pytest.mark.db,
    pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="brak DATABASE_URL"),
]


def test_second_run_applies_nothing(temp_database: str) -> None:
    with psycopg.connect(temp_database, autocommit=True) as conn:
        assert apply_migrations(conn, MIGRATIONS_DIR) == [
            "0001_techqa_schema",
            "0002_answers",
            "0003_synthetic_and_conflicts",
            "0004_audits",
            "0005_audit_decisions_and_history",
            "0006_audits_demo_index",
            "0007_chunk_embeddings",
            "0008_snapshot_subsets",
            "0009_chunk_search_text",
        ]
        assert apply_migrations(conn, MIGRATIONS_DIR) == []


def test_changed_applied_file_is_rejected(temp_database: str, tmp_path: Path) -> None:
    directory = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, directory)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        apply_migrations(conn, directory)
        migration = directory / "0001_techqa_schema.sql"
        migration.write_bytes(migration.read_bytes() + b"\n-- zmiana\n")
        with pytest.raises(MigrationError, match="0001_techqa_schema"):
            apply_migrations(conn, directory)


def test_recorded_version_without_file_is_rejected(
    temp_database: str, tmp_path: Path
) -> None:
    directory = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, directory)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        apply_migrations(conn, directory)
        (directory / "0001_techqa_schema.sql").unlink()
        with pytest.raises(MigrationError, match="0001_techqa_schema"):
            apply_migrations(conn, directory)


_LEGACY_TEXTS = (
    "Restart the application server after changing the connector settings.",
    "The server logs an error when the database connection pool is exhausted.",
    "Install the fix pack and restart the server to apply the change.",
    "Configure the connector timeout in the administration console.",
)


def _ranking(conn: psycopg.Connection, statement: str) -> list[tuple[str, float]]:
    return [(row[0], float(row[1])) for row in conn.execute(statement).fetchall()]


def test_search_text_migration_keeps_existing_data(
    temp_database: str, tmp_path: Path
) -> None:
    """Migracja 0009 na bazie z danymi: bez kontekstu `search_text = text`, wektory
    zostają ważne, a wyniki BM25 i FTS się nie zmieniają."""
    directory = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, directory)
    latest = directory / "0009_chunk_search_text.sql"
    latest.unlink()
    bm25 = (
        "SELECT id, pdb.score(id) FROM chunks WHERE chunk_set_id = 'cs'"
        " AND {column} ||| 'restart server connector'"
        " ORDER BY pdb.score(id) DESC, id"
    )
    fts = (
        "SELECT id, ts_rank_cd(tsv, q) FROM chunks,"
        " websearch_to_tsquery('english', 'restart server') AS q"
        " WHERE tsv @@ q ORDER BY 2 DESC, id"
    )
    with psycopg.connect(temp_database, autocommit=True) as conn:
        apply_migrations(conn, directory)
        conn.execute(
            "INSERT INTO snapshots (id, source, revision, manifest)"
            " VALUES ('s', 'test', 'r', '{}')"
        )
        conn.execute(
            "INSERT INTO documents (snapshot_id, doc_id, canonical_doc_id, title,"
            " raw_text, raw_sha256, text, text_sha256)"
            " VALUES ('s', 'd', 'd', 't', 'x', 'x', 'x', 'x')"
        )
        conn.execute(
            "INSERT INTO chunk_sets (id, snapshot_id, variant, config,"
            " config_sha256) VALUES ('cs', 's', 'sections-v1', '{}', 'x')"
        )
        for ordinal, text in enumerate(_LEGACY_TEXTS):
            conn.execute(
                "INSERT INTO chunks (id, chunk_set_id, snapshot_id, doc_id,"
                " ordinal, headings, start_offset, end_offset, text, text_sha256)"
                " VALUES (%s, 'cs', 's', 'd', %s, '{}', 0, 1, %s, %s)",
                (f"c{ordinal}", ordinal, text, f"sha-{ordinal}"),
            )
        conn.execute(
            "INSERT INTO embedding_configs (id, config, config_sha256)"
            " VALUES ('e', '{}', 'x')"
        )
        conn.execute(
            "INSERT INTO chunk_embeddings (embedding_config_id, chunk_id,"
            " chunk_set_id, text_sha256, embedding) VALUES"
            " ('e', 'c0', 'cs', 'sha-0', array_fill(0.5, ARRAY[1024])::vector)"
        )
        bm25_before = _ranking(conn, bm25.format(column="text"))
        fts_before = _ranking(conn, fts)

        shutil.copy(MIGRATIONS_DIR / latest.name, latest)
        assert apply_migrations(conn, directory) == ["0009_chunk_search_text"]

        rows = conn.execute(
            "SELECT context, search_text = text, search_sha256 = text_sha256"
            " FROM chunks"
        ).fetchall()
        assert rows == [(None, True, True)] * len(_LEGACY_TEXTS)
        assert bm25_before and fts_before
        assert _ranking(conn, bm25.format(column="search_text")) == bm25_before
        assert _ranking(conn, fts) == fts_before
        # Indeks BM25 nie zawiera starych wersji wierszy po UPDATE.
        assert conn.execute(
            "SELECT count(*) FROM chunks WHERE id @@@ pdb.all()"
        ).fetchone() == (len(_LEGACY_TEXTS),)
        assert conn.execute(
            "SELECT c.id FROM chunks c JOIN chunk_embeddings e"
            " ON e.chunk_id = c.id AND e.search_sha256 = c.search_sha256"
        ).fetchall() == [("c0",)]
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
            ).fetchall()
        }
        assert {
            "chunks_search_idx",
            "chunks_tsv_idx",
            "chunk_embeddings_search_sha256_idx",
        } <= indexes
        assert "chunk_embeddings_text_sha256_idx" not in indexes

        # Kontekst wchodzi do `search_text` i `tsv`, a `text` się nie zmienia.
        conn.execute("UPDATE chunks SET context = 'Quasar guide.' WHERE id = 'c3'")
        assert conn.execute(
            "SELECT text, search_text,"
            " tsv @@ websearch_to_tsquery('english', 'quasar')"
            " FROM chunks WHERE id = 'c3'"
        ).fetchone() == (
            _LEGACY_TEXTS[3],
            f"Quasar guide.\n\n{_LEGACY_TEXTS[3]}",
            True,
        )


def test_schema_has_tables_and_indexes(temp_database: str) -> None:
    with psycopg.connect(temp_database, autocommit=True) as conn:
        apply_migrations(conn, MIGRATIONS_DIR)
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            ).fetchall()
        }
        indexes = {
            row[0]: row[1]
            for row in conn.execute(
                "SELECT c.relname, am.amname FROM pg_index i"
                " JOIN pg_class c ON c.oid = i.indexrelid"
                " JOIN pg_am am ON am.oid = c.relam"
                " WHERE i.indrelid = 'chunks'::regclass"
            ).fetchall()
        }
    assert {
        "schema_migrations",
        "snapshots",
        "documents",
        "chunk_sets",
        "chunks",
    } <= tables
    assert "chunks_search_idx" in indexes
    assert "gin" in indexes.values()


def test_tokenizer_stems_and_drops_stopwords(temp_database: str) -> None:
    with psycopg.connect(temp_database, autocommit=True) as conn:
        apply_migrations(conn, MIGRATIONS_DIR)
        row = conn.execute(
            "SELECT 'Running the servers'::pdb.simple("
            "'stemmer=english', 'stopwords_language=english')::text[]"
        ).fetchone()
    assert row is not None
    assert row[0] == ["run", "server"]
