"""Czy BM25 jednego zestawu zależy od reszty indeksu (S-12, research, pytanie 8).

Zależy: statystyki pg_search obejmują cały indeks `chunks_search_idx`, więc filtr
po `chunk_set_id` zawęża wyniki, ale nie izoluje wartości `pdb.score`. Testy
dokumentują to zachowanie. Gdy przestaną przechodzić (np. po aktualizacji
pg_search), trzeba przejrzeć procedurę w
`context/changes/chunking-experiment/runbook.md`.
"""

from pathlib import Path

import psycopg
import pytest

from app.techqa.chunking import ChunkerConfig
from app.techqa.importer import import_snapshot
from app.techqa.search import search_chunks
from tests.techqa.helpers import CHUNK_SET_ID, build_snapshot

pytestmark = pytest.mark.db

# Jedno słowo, kilka słów i zapytanie, w którym na tych danych zmienia się kolejność.
REORDERED_QUERY = "server below build connector"
QUERIES = ("error", "error server database installation", REORDERED_QUERY)
# Dużo krótkich fragmentów: zmienia liczbę wierszy indeksu i ich średnią długość.
SECOND_CONFIG = ChunkerConfig(variant="chars-v1", max_chars=200, overlap_chars=40)

Hits = list[tuple[str, float]]


def _hits(conn: psycopg.Connection, query: str, chunk_set_id: str) -> Hits:
    return [
        (hit.chunk_id, hit.score)
        for hit in search_chunks(
            conn, query, method="bm25", chunk_set_id=chunk_set_id, k=100
        )
    ]


def _first_set(conn: psycopg.Connection) -> dict[str, Hits]:
    return {query: _hits(conn, query, CHUNK_SET_ID) for query in QUERIES}


def _indexed_rows(conn: psycopg.Connection) -> int:
    row = conn.execute("SELECT count(*) FROM chunks WHERE id @@@ pdb.all()").fetchone()
    assert row is not None
    return int(row[0])


def _rebuild_index(conn: psycopg.Connection) -> None:
    """Indeks tylko z żywych wierszy, jak w świeżej bazie."""
    conn.execute("VACUUM chunks")
    conn.execute("REINDEX INDEX chunks_search_idx")


def _assert_every_score_differs(before: Hits, after: Hits) -> None:
    old, new = dict(before), dict(after)
    assert old.keys() == new.keys()  # filtr po zestawie dalej działa
    for chunk_id, score in old.items():
        assert new[chunk_id] != pytest.approx(score, rel=1e-3), chunk_id


def test_second_chunk_set_changes_bm25_of_first(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    data_dir, manifest = build_snapshot(tmp_path)
    first = import_snapshot(conn, data_dir, manifest, ChunkerConfig())
    alone = _first_set(conn)
    assert all(alone.values())
    # Kontrola: bez zmian w indeksie wynik się powtarza.
    assert _first_set(conn) == alone

    second = import_snapshot(conn, data_dir, manifest, SECOND_CONFIG)
    together = _first_set(conn)

    # Drugi zestaw trafił do tego samego indeksu.
    assert _indexed_rows(conn) == first.chunks + second.chunks
    assert _hits(conn, "error", second.chunk_set_id)
    for query in QUERIES:
        _assert_every_score_differs(alone[query], together[query])
    assert [chunk_id for chunk_id, _ in together[REORDERED_QUERY]] != [
        chunk_id for chunk_id, _ in alone[REORDERED_QUERY]
    ]

    # Przyczyną są statystyki indeksu: bez drugiego zestawu wyniki wracają.
    conn.execute("DELETE FROM chunk_sets WHERE id = %s", (second.chunk_set_id,))
    _rebuild_index(conn)
    assert _first_set(conn) == alone


def test_deleted_rows_change_bm25_until_cleanup(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    """Ponowny import tego samego zestawu też zmienia wyniki: usunięte wiersze
    liczą się do statystyk, dopóki indeks ich nie usunie."""
    data_dir, manifest = build_snapshot(tmp_path)
    first = import_snapshot(conn, data_dir, manifest, ChunkerConfig())
    fresh = _first_set(conn)
    # Autovacuum nie może posprzątać między ponownym importem a pomiarem.
    conn.execute("ALTER TABLE chunks SET (autovacuum_enabled = false)")

    again = import_snapshot(conn, data_dir, manifest, ChunkerConfig())
    reimported = _first_set(conn)

    assert again.state_sha256 == first.state_sha256
    assert reimported != fresh

    _rebuild_index(conn)
    assert _first_set(conn) == fresh
