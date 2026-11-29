"""Budowa i pokrycie wektorów fragmentów (`chunk_embeddings`), zwykły SQL."""

import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import batched

import psycopg
from psycopg.types.json import Jsonb

from app.embeddings import EmbeddingConfig, EmbeddingUnavailableError
from app.settings import Settings

# Muszą odpowiadać migracji 0007: typ kolumny i parametry indeksu HNSW. Zapytania
# nie używają indeksu (wyszukiwanie jest dokładne, patrz `app.retrieval`), więc jego
# parametry nie wchodzą do hasha konfiguracji przebiegu, wbrew komentarzowi w 0007.
VECTOR_DIMENSIONS = 1024
HNSW_M = 16
HNSW_EF_CONSTRUCTION = 64

# Stały klucz blokady doradczej: jednocześnie działa tylko jedna budowa.
BUILD_LOCK_KEY = 7_204_003

EmbedDocumentsFn = Callable[[list[str]], list[list[float]]]

_REGISTER_CONFIG_SQL = """
INSERT INTO embedding_configs (id, config, config_sha256)
VALUES (%s, %s, %s)
ON CONFLICT (id) DO NOTHING
"""

# Kodowany jest `chunks.search_text` (z ewentualnym kontekstem z LLM), więc ważność
# i ponowne użycie wektora wyznacza `search_sha256`.
# Fragmenty bez aktualnego wektora: brak wiersza albo wektor innego tekstu.
_PENDING_SQL = """
SELECT c.id, c.search_sha256
FROM chunks c
LEFT JOIN chunk_embeddings e
  ON e.embedding_config_id = %(config_id)s AND e.chunk_id = c.id
 AND e.search_sha256 = c.search_sha256 AND e.chunk_set_id = c.chunk_set_id
WHERE c.chunk_set_id = ANY(%(chunk_set_ids)s) AND e.chunk_id IS NULL
ORDER BY c.id COLLATE "C"
"""

_COVERAGE_SQL = """
SELECT count(*), count(e.chunk_id)
FROM chunks c
LEFT JOIN chunk_embeddings e
  ON e.embedding_config_id = %(config_id)s AND e.chunk_id = c.id
 AND e.search_sha256 = c.search_sha256 AND e.chunk_set_id = c.chunk_set_id
WHERE c.chunk_set_id = ANY(%(chunk_set_ids)s)
"""

# Kopia wektorów do ponownego użycia sprzed pierwszego zapisu: nadpisanie wiersza
# (np. po przesunięciu numerów fragmentów) nie może zgubić potrzebnego wektora.
_CREATE_REUSE_SQL = f"""
CREATE TEMP TABLE embedding_reuse (
    search_sha256 text PRIMARY KEY,
    embedding vector({VECTOR_DIMENSIONS}) NOT NULL
)
"""

_FILL_REUSE_SQL = """
INSERT INTO embedding_reuse (search_sha256, embedding)
SELECT DISTINCT ON (search_sha256) search_sha256, embedding
FROM chunk_embeddings
WHERE embedding_config_id = %(config_id)s AND search_sha256 = ANY(%(hashes)s)
ORDER BY search_sha256, chunk_id COLLATE "C"
"""

_ON_CONFLICT = """
ON CONFLICT (embedding_config_id, chunk_id) DO UPDATE SET
    chunk_set_id = EXCLUDED.chunk_set_id,
    search_sha256 = EXCLUDED.search_sha256,
    embedding = EXCLUDED.embedding,
    embedded_at = now()
"""

_REUSE_SQL = f"""
INSERT INTO chunk_embeddings
    (embedding_config_id, chunk_id, chunk_set_id, search_sha256, embedding)
SELECT %(config_id)s, c.id, c.chunk_set_id, c.search_sha256, r.embedding
FROM chunks c
JOIN embedding_reuse r ON r.search_sha256 = c.search_sha256
WHERE c.id = ANY(%(chunk_ids)s)
{_ON_CONFLICT}
"""

_TEXTS_SQL = """
SELECT search_sha256, search_text FROM chunks WHERE id = ANY(%(chunk_ids)s)
"""

# Warunek na search_sha256: wektor trafia tylko do fragmentu o zakodowanym tekście.
_INSERT_SQL = f"""
INSERT INTO chunk_embeddings
    (embedding_config_id, chunk_id, chunk_set_id, search_sha256, embedding)
SELECT %(config_id)s, c.id, c.chunk_set_id, c.search_sha256, %(embedding)s::vector
FROM chunks c
WHERE c.id = %(chunk_id)s AND c.search_sha256 = %(search_sha256)s
{_ON_CONFLICT}
"""

_REMOVE_STALE_SQL = """
DELETE FROM chunk_embeddings e
WHERE e.embedding_config_id = %(config_id)s
  AND e.chunk_set_id = ANY(%(chunk_set_ids)s)
  AND NOT EXISTS (
      SELECT 1 FROM chunks c
      WHERE c.id = e.chunk_id AND c.chunk_set_id = e.chunk_set_id
  )
"""


class EmbeddingBuildError(RuntimeError):
    """Budowy nie da się bezpiecznie wykonać; zapisane paczki zostają."""


@dataclass(frozen=True)
class BuildProgress:
    """Postęp po zapisaniu paczki; `total` to fragmenty wymagające wektora."""

    done: int
    total: int
    embedded: int
    reused: int
    elapsed_s: float


@dataclass(frozen=True)
class BuildReport:
    """`embedded + reused + skipped_current` to liczba fragmentów w zestawach.

    `embedded` to teksty zakodowane przez `embed_fn`; fragment, który dostał wektor
    bez osobnego kodowania (także drugi o tym samym tekście), liczy się do `reused`.
    """

    embedded: int
    reused: int
    skipped_current: int
    removed_stale: int
    duration_s: float


@dataclass(frozen=True)
class Coverage:
    total: int
    current: int
    missing: int


def vector_literal(vector: Sequence[float]) -> str:
    """Literał tekstowy pgvector `[…]`; bez dodatkowej zależności."""
    if len(vector) != VECTOR_DIMENSIONS:
        raise EmbeddingUnavailableError(
            f"wektor ma {len(vector)} wymiarów zamiast {VECTOR_DIMENSIONS}"
        )
    if not all(math.isfinite(value) for value in vector):
        raise EmbeddingUnavailableError("wektor zawiera wartości nieskończone lub NaN")
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"


def _require_chunk_sets(conn: psycopg.Connection, chunk_set_ids: list[str]) -> None:
    """Nieznany zestaw to błąd: inaczej czyszczenie usunęłoby wszystkie jego wektory,
    a pokrycie pokazałoby `missing = 0`."""
    if not chunk_set_ids:
        raise ValueError("lista zestawów fragmentów jest pusta")
    rows = conn.execute(
        "SELECT id FROM chunk_sets WHERE id = ANY(%s)", (chunk_set_ids,)
    ).fetchall()
    unknown = sorted(set(chunk_set_ids) - {row[0] for row in rows})
    if unknown:
        raise LookupError(f"nieznany zestaw fragmentów: {', '.join(unknown)}")


def _register_config(conn: psycopg.Connection, config: EmbeddingConfig) -> None:
    sha256 = config.config_sha256()
    with conn.transaction():
        conn.execute(
            _REGISTER_CONFIG_SQL,
            (config.config_id, Jsonb(config.model_dump(mode="json")), sha256),
        )
        row = conn.execute(
            "SELECT config_sha256 FROM embedding_configs WHERE id = %s",
            (config.config_id,),
        ).fetchone()
    if row is None or row[0] != sha256:
        raise EmbeddingBuildError(
            f"konfiguracja {config.config_id} jest zapisana z innym hashem;"
            " jej wektorów nie wolno mieszać z obecnymi ustawieniami"
        )


def build_embeddings(
    conn: psycopg.Connection,
    *,
    settings: Settings,
    chunk_set_ids: Sequence[str],
    batch_size: int,
    embed_fn: EmbedDocumentsFn,
    progress: Callable[[BuildProgress], None] | None = None,
) -> BuildReport:
    """Uzupełnia wektory zestawów; ponowne uruchomienie koduje tylko braki.

    Połączenie musi być w trybie autocommit: każda paczka to osobna transakcja,
    więc przerwanie nie traci zapisanego postępu.
    """
    if batch_size < 1:
        raise ValueError("batch_size musi być dodatni")
    if not conn.autocommit:
        raise ValueError("build_embeddings wymaga połączenia z autocommit")
    if settings.embedding_dimensions != VECTOR_DIMENSIONS:
        raise EmbeddingBuildError(
            f"EMBEDDING_DIMENSIONS={settings.embedding_dimensions}, a kolumna ma"
            f" {VECTOR_DIMENSIONS} wymiarów"
        )
    started = time.perf_counter()
    set_ids = list(dict.fromkeys(chunk_set_ids))
    _require_chunk_sets(conn, set_ids)

    row = conn.execute("SELECT pg_try_advisory_lock(%s)", (BUILD_LOCK_KEY,)).fetchone()
    if row is None or not row[0]:
        raise EmbeddingBuildError("inna budowa wektorów jest w toku")
    try:
        config = EmbeddingConfig.from_settings(settings)
        _register_config(conn, config)
        scope = {"config_id": config.config_id, "chunk_set_ids": set_ids}

        coverage = embedding_coverage(
            conn, embedding_config_id=config.config_id, chunk_set_ids=set_ids
        )
        pending: list[tuple[str, str]] = [
            (str(chunk_id), str(sha))
            for chunk_id, sha in conn.execute(_PENDING_SQL, scope).fetchall()
        ]

        conn.execute("DROP TABLE IF EXISTS pg_temp.embedding_reuse")
        conn.execute(_CREATE_REUSE_SQL)
        conn.execute(
            _FILL_REUSE_SQL,
            {
                "config_id": config.config_id,
                "hashes": list({sha for _, sha in pending}),
            },
        )
        reusable = {
            row[0]
            for row in conn.execute(
                "SELECT search_sha256 FROM embedding_reuse"
            ).fetchall()
        }

        embedded = 0
        reused = 0

        def report_progress() -> None:
            if progress is not None:
                progress(
                    BuildProgress(
                        done=embedded + reused,
                        total=len(pending),
                        embedded=embedded,
                        reused=reused,
                        elapsed_s=time.perf_counter() - started,
                    )
                )

        reuse_ids = [chunk_id for chunk_id, sha in pending if sha in reusable]
        for id_batch in batched(reuse_ids, batch_size, strict=False):
            with conn.transaction():
                cursor = conn.execute(
                    _REUSE_SQL,
                    {"config_id": config.config_id, "chunk_ids": list(id_batch)},
                )
            reused += cursor.rowcount
            report_progress()

        # Każdy tekst kodowany raz, także gdy ma go wiele fragmentów.
        to_embed: dict[str, list[str]] = {}
        for chunk_id, sha in pending:
            if sha not in reusable:
                to_embed.setdefault(sha, []).append(chunk_id)

        for sha_batch in batched(to_embed, batch_size, strict=False):
            texts: dict[str, str] = dict(
                conn.execute(
                    _TEXTS_SQL,
                    {"chunk_ids": [to_embed[sha][0] for sha in sha_batch]},
                ).fetchall()
            )
            if any(sha not in texts for sha in sha_batch):
                raise EmbeddingBuildError(
                    "fragmenty zmieniły się w trakcie budowy; uruchom ją ponownie"
                )
            vectors = embed_fn([texts[sha] for sha in sha_batch])
            if len(vectors) != len(sha_batch):
                raise EmbeddingUnavailableError(
                    f"embed_fn zwróciło {len(vectors)} wektorów"
                    f" dla {len(sha_batch)} tekstów"
                )
            rows: list[dict[str, str]] = []
            for sha, vector in zip(sha_batch, vectors, strict=True):
                literal = vector_literal(vector)
                rows.extend(
                    {
                        "config_id": config.config_id,
                        "chunk_id": chunk_id,
                        "search_sha256": sha,
                        "embedding": literal,
                    }
                    for chunk_id in to_embed[sha]
                )
            with conn.transaction(), conn.cursor() as cursor:
                cursor.executemany(_INSERT_SQL, rows)
                written = cursor.rowcount
            embedded += len(sha_batch)
            reused += written - len(sha_batch)
            report_progress()

        # Na końcu, bo usuwane wiersze mogły być źródłem ponownego użycia.
        with conn.transaction():
            removed_stale = conn.execute(_REMOVE_STALE_SQL, scope).rowcount
        conn.execute("DROP TABLE pg_temp.embedding_reuse")
        if pending or removed_stale:
            conn.execute("ANALYZE chunk_embeddings")
    finally:
        if not conn.broken:
            conn.execute("SELECT pg_advisory_unlock(%s)", (BUILD_LOCK_KEY,))

    return BuildReport(
        embedded=embedded,
        reused=reused,
        skipped_current=coverage.current,
        removed_stale=removed_stale,
        duration_s=time.perf_counter() - started,
    )


def embedding_coverage(
    conn: psycopg.Connection,
    *,
    embedding_config_id: str,
    chunk_set_ids: Sequence[str],
) -> Coverage:
    """Ile fragmentów zestawów ma aktualny wektor; `LookupError` bez zestawu."""
    set_ids = list(dict.fromkeys(chunk_set_ids))
    _require_chunk_sets(conn, set_ids)
    row = conn.execute(
        _COVERAGE_SQL,
        {"config_id": embedding_config_id, "chunk_set_ids": set_ids},
    ).fetchone()
    assert row is not None
    total, current = int(row[0]), int(row[1])
    return Coverage(total=total, current=current, missing=total - current)


def missing_vector_warnings(conn: psycopg.Connection, settings: Settings) -> list[str]:
    """Ostrzeżenia o aktywnych zestawach z niepełnym pokryciem wektorów.

    Wyszukiwanie pomija fragmenty bez aktualnego wektora bez błędu, więc brak
    części wektorów inaczej byłby niewidoczny. Niezaimportowany zestaw pomijamy:
    nie ma w nim czego przeszukiwać.
    """
    if settings.retrieval_method == "bm25":
        return []
    config_id = EmbeddingConfig.from_settings(settings).config_id
    active = [settings.effective_chunk_set_id()]
    if settings.include_synthetic:
        active.append(settings.effective_synthetic_chunk_set_id())
    imported = {
        str(row[0])
        for row in conn.execute(
            "SELECT id FROM chunk_sets WHERE id = ANY(%s)", (active,)
        ).fetchall()
    }
    warnings: list[str] = []
    for chunk_set_id in active:
        if chunk_set_id not in imported:
            continue
        coverage = embedding_coverage(
            conn, embedding_config_id=config_id, chunk_set_ids=[chunk_set_id]
        )
        if coverage.missing:
            warnings.append(
                f"Brakuje {coverage.missing} z {coverage.total} wektorów"
                f" {config_id} w zestawie {chunk_set_id}. Wyszukiwanie"
                f" {settings.retrieval_method} je pomija. Uruchom build-embeddings."
            )
    return warnings
