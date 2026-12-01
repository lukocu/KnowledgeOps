"""Izolowane źródła eksperymentu cache odpowiedzi (S-14) w tymczasowej bazie.

Każda para (ramię, scenariusz) dostaje własną, tymczasową bazę z fragmentami
bieżącej rewizji scenariusza. Graf czyta ją zwykłym wyszukiwaniem SQL
aplikacji, a zmiana rewizji zmienia dane tej bazy między żądaniami. Baza
z `DATABASE_URL` służy tylko do `CREATE DATABASE` i `DROP DATABASE`: moduł nie
zapisuje niczego w jej tabelach.
"""

import hashlib
import secrets
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from typing import Any, Protocol

import psycopg
from psycopg import IsolationLevel, sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

from app.db import AsyncPool, create_pool
from app.embeddings import EmbeddingConfig
from app.embeddings_index import EmbedDocumentsFn, vector_literal
from app.evals.answer_cache import (
    ActiveChunk,
    CorpusState,
    CorpusView,
    SourceVersion,
    digest,
    text_sha256,
)
from app.evals.answer_cache_dataset import AnswerCacheDataset, Passage, Scenario
from app.migrations import MIGRATIONS_DIR, apply_migrations
from app.settings import Settings

DATABASE_PREFIX = "kops_s14_cache_"
SNAPSHOT_ID = "answer-cache-s14-isolated"
SEARCH_INDEX = "chunks_search_idx"
CORPUS_NOTICE = (
    "Izolowana tymczasowa baza zawiera tylko fragmenty bieżącej rewizji scenariusza."
    " Czasy wyszukiwania i liczenia hashy źródeł są niższe niż na pełnym korpusie"
    " TechQA, a ranking na tak małym zbiorze nie mówi o jakości retrieval. Zmiana"
    " wersji indeksu jest kontrolowana: nowa etykieta w bazie i przebudowa indeksu"
    " BM25 bez zmiany tekstu."
)

_INDEXES_SQL = """
SELECT indexname, indexdef FROM pg_indexes
WHERE tablename IN ('chunks', 'chunk_embeddings') ORDER BY indexname
"""
_EXTENSIONS_SQL = """
SELECT extname, extversion FROM pg_extension
WHERE extname IN ('pg_search', 'vector') ORDER BY extname
"""
# Treść czytana z wierszy bazy; zapisane hashe są tylko jednym z hashowanych pól.
_STATE_SQL = """
SELECT c.id, c.doc_id, c.ordinal, c.headings, c.text, c.search_text,
       c.search_sha256, d.title, d.is_synthetic, d.doc_date, d.product_version,
       d.audience, e.embedding_config_id, e.search_sha256, md5(e.embedding::text)
FROM chunks c
JOIN documents d ON d.snapshot_id = c.snapshot_id AND d.doc_id = c.doc_id
LEFT JOIN chunk_embeddings e ON e.chunk_id = c.id
WHERE c.chunk_set_id = %(chunk_set_id)s
ORDER BY c.id COLLATE "C", e.embedding_config_id COLLATE "C"
"""
_CHUNK_SQL = """
SELECT id, chunk_set_id, snapshot_id, doc_id, text FROM chunks
WHERE id = %(chunk_id)s AND chunk_set_id = %(chunk_set_id)s
"""

# Rezerwuje i rozlicza wywołania embeddingów korpusu: (wywołania, znaki).
ChargeFn = Callable[[int, int], None]


class CorpusError(RuntimeError):
    """Stan izolowanej bazy nie zgadza się z manifestem."""


class ScenarioCorpus(CorpusView, Protocol):
    """Odizolowane źródła jednej sekwencji jednego ramienia."""

    @property
    def pool(self) -> AsyncPool: ...

    @property
    def revision_id(self) -> str: ...

    def active_chunks(self) -> list[tuple[str, Passage]]: ...

    async def switch_revision(self, revision_id: str) -> None:
        """Kończy zmianę stanu przed następnym żądaniem (poza zegarem)."""
        ...


class CorpusProvider(Protocol):
    notice: str

    async def environment(self) -> dict[str, Any]:
        """Wersje usług danych; wchodzą do konfiguracji przebiegu."""
        ...

    def open(
        self, scenario: Scenario, charge: ChargeFn
    ) -> AbstractAsyncContextManager[ScenarioCorpus]:
        """Świeże źródła od pierwszej rewizji, sprzątane przy wyjściu."""
        ...


@contextmanager
def isolated_database(base_url: str) -> Iterator[str]:
    """Tymczasowa baza obok bazy z `base_url`; usuwana także po błędzie.

    Zwykłe wywołania synchroniczne, więc sprzątanie działa również podczas
    anulowania zadania.
    """
    name = f"{DATABASE_PREFIX}{secrets.token_hex(6)}"
    with psycopg.connect(base_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_conninfo(base_url, dbname=name)
    finally:
        try:
            with psycopg.connect(base_url, autocommit=True) as admin:
                admin.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                        sql.Identifier(name)
                    )
                )
        except psycopg.Error as exc:
            raise CorpusError(
                f"nie usunięto tymczasowej bazy {name}; usuń ją ręcznie"
            ) from exc


def migrations_sha256() -> str:
    return digest(
        {
            path.name: hashlib.sha256(
                path.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            for path in sorted(MIGRATIONS_DIR.glob("*.sql"))
        }
    )


class DatabaseCorpus:
    """Widok stanu i źródło retrieval jednej tymczasowej bazy."""

    def __init__(
        self,
        *,
        dataset: AnswerCacheDataset,
        scenario: Scenario,
        settings: Settings,
        url: str,
        pool: AsyncPool,
        embed_corpus: Callable[[list[str], ChargeFn], list[list[float]]] | None,
        charge: ChargeFn,
    ) -> None:
        self._dataset = dataset
        self._scenario = scenario
        self._settings = settings
        self._url = url
        self._pool = pool
        self._embed_corpus = embed_corpus
        self._charge = charge
        self._revision_id: str | None = None

    @property
    def pool(self) -> AsyncPool:
        return self._pool

    @property
    def revision_id(self) -> str:
        if self._revision_id is None:
            raise CorpusError("nie załadowano żadnej rewizji")
        return self._revision_id

    @property
    def url(self) -> str:
        return self._url

    def active_chunks(self) -> list[tuple[str, Passage]]:
        revision = self._scenario.revision(self.revision_id)
        return [
            (self._dataset.chunk_id(passage), passage)
            for passage in self._dataset.revision_passages(revision)
        ]

    async def switch_revision(self, revision_id: str) -> None:
        if revision_id == self._revision_id:
            return
        previous = (
            None
            if self._revision_id is None
            else self._scenario.revision(self._revision_id)
        )
        revision = self._scenario.revision(revision_id)
        passages = self._dataset.revision_passages(revision)
        vectors = (
            None
            if self._embed_corpus is None
            else self._embed_corpus([p.text for p in passages], self._charge)
        )
        with psycopg.connect(self._url, autocommit=True) as conn:
            with conn.transaction():
                self._write_revision(conn, revision.index_version, passages, vectors)
            if (
                previous is not None
                and previous.index_version != revision.index_version
            ):
                conn.execute(
                    sql.SQL("REINDEX INDEX {}").format(sql.Identifier(SEARCH_INDEX))
                )
            conn.execute("ANALYZE chunks")
        self._revision_id = revision_id
        await self._verify_loaded()

    def _write_revision(
        self,
        conn: psycopg.Connection,
        index_version: str,
        passages: list[Passage],
        vectors: list[list[float]] | None,
    ) -> None:
        chunk_set_id = self._dataset.chunk_set_id
        conn.execute("DELETE FROM chunk_embeddings")
        conn.execute("DELETE FROM snapshots WHERE id = %s", (SNAPSHOT_ID,))
        conn.execute(
            "INSERT INTO snapshots (id, source, revision, manifest)"
            " VALUES (%s, 'answer-cache-manifest', %s, %s)",
            (SNAPSHOT_ID, self._dataset.snapshot_id, Jsonb({})),
        )
        config = {"index_version": index_version}
        conn.execute(
            "INSERT INTO chunk_sets (id, snapshot_id, variant, config, config_sha256,"
            " chunk_count, state_sha256) VALUES (%s, %s, 'answer-cache', %s, %s, %s,"
            " NULL)",
            (chunk_set_id, SNAPSHOT_ID, Jsonb(config), digest(config), len(passages)),
        )
        documents: dict[str, list[Passage]] = {}
        for passage in passages:
            documents.setdefault(passage.doc_id, []).append(passage)
        offsets: dict[str, int] = {}
        for doc_id, parts in documents.items():
            parts.sort(key=lambda p: p.ordinal)
            position = 0
            for passage in parts:
                offsets[passage.passage_id] = position
                position += len(passage.text) + 2
            body = "\n\n".join(p.text for p in parts)
            conn.execute(
                "INSERT INTO documents (snapshot_id, doc_id, canonical_doc_id, title,"
                " raw_text, raw_sha256, text, text_sha256)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    SNAPSHOT_ID,
                    doc_id,
                    doc_id,
                    parts[0].title,
                    body,
                    text_sha256(body),
                    body,
                    text_sha256(body),
                ),
            )
        if vectors is not None:
            embedding_config = EmbeddingConfig.from_settings(self._settings)
            conn.execute(
                "INSERT INTO embedding_configs (id, config, config_sha256)"
                " VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING",
                (
                    embedding_config.config_id,
                    Jsonb(embedding_config.model_dump(mode="json")),
                    embedding_config.config_sha256(),
                ),
            )
        for position, passage in enumerate(passages):
            chunk_id = self._dataset.chunk_id(passage)
            start = offsets[passage.passage_id]
            sha = text_sha256(passage.text)
            conn.execute(
                "INSERT INTO chunks (id, chunk_set_id, snapshot_id, doc_id, ordinal,"
                " headings, start_offset, end_offset, text, text_sha256, context,"
                " search_sha256) VALUES (%s, %s, %s, %s, %s, '{}', %s, %s, %s, %s,"
                " NULL, %s)",
                (
                    chunk_id,
                    chunk_set_id,
                    SNAPSHOT_ID,
                    passage.doc_id,
                    passage.ordinal,
                    start,
                    start + len(passage.text),
                    passage.text,
                    sha,
                    sha,
                ),
            )
            if vectors is not None:
                conn.execute(
                    "INSERT INTO chunk_embeddings (embedding_config_id, chunk_id,"
                    " chunk_set_id, search_sha256, embedding)"
                    " VALUES (%s, %s, %s, %s, %s::vector)",
                    (
                        EmbeddingConfig.from_settings(self._settings).config_id,
                        chunk_id,
                        chunk_set_id,
                        sha,
                        vector_literal(vectors[position]),
                    ),
                )

    async def _verify_loaded(self) -> None:
        for chunk_id, passage in self.active_chunks():
            found = await self.read_chunk(chunk_id)
            if found is None or found.text != passage.text:
                raise CorpusError(f"baza nie zawiera rewizji z manifestu: {chunk_id}")

    async def read_state(self) -> CorpusState | None:
        """Hashe liczone z treści bazy przy każdym odczycie; `None` bez danych."""
        chunk_set_id = self._dataset.chunk_set_id
        async with self._pool.connection() as conn:
            # Jeden spójny obraz bazy dla wszystkich zapytań o stan.
            await conn.set_isolation_level(IsolationLevel.REPEATABLE_READ)
            try:
                async with conn.transaction():
                    cursor = await conn.execute(
                        "SELECT config->>'index_version' FROM chunk_sets WHERE id = %s",
                        (chunk_set_id,),
                    )
                    label = await cursor.fetchone()
                    cursor = await conn.execute(
                        _STATE_SQL, {"chunk_set_id": chunk_set_id}
                    )
                    rows = await cursor.fetchall()
                    cursor = await conn.execute(_INDEXES_SQL)
                    indexes = await cursor.fetchall()
                    cursor = await conn.execute(_EXTENSIONS_SQL)
                    extensions = await cursor.fetchall()
            finally:
                await conn.set_isolation_level(None)
        if label is None or not label[0] or not rows:
            return None
        content: dict[str, list[Any]] = {}
        state: list[list[Any]] = []
        for row in rows:
            (chunk_id, doc_id, ordinal, headings, text, search_text) = row[:6]
            search_sha256, title, *metadata = row[6:12]
            content[chunk_id] = [
                chunk_id,
                doc_id,
                title,
                list(headings),
                text_sha256(text),
                *metadata,
            ]
            state.append(
                [
                    chunk_id,
                    ordinal,
                    text_sha256(text),
                    text_sha256(search_text),
                    search_sha256,
                    *row[12:],
                ]
            )
        return CorpusState(
            sources=(
                SourceVersion(
                    chunk_set_id=chunk_set_id,
                    content_sha256=digest(list(content.values())),
                ),
            ),
            index_version=(
                f"{label[0]}+"
                + digest([[list(r) for r in indexes], [list(r) for r in extensions]])[
                    :12
                ]
            ),
            chunk_set_state_sha256=digest(state),
        )

    async def read_chunk(self, chunk_id: str) -> ActiveChunk | None:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                _CHUNK_SQL,
                {"chunk_id": chunk_id, "chunk_set_id": self._dataset.chunk_set_id},
            )
            row = await cursor.fetchone()
        return None if row is None else ActiveChunk(*row)


class DatabaseCorpusProvider:
    """Tworzy izolowane bazy; wektory korpusu liczy raz dla całego przebiegu.

    Wspólne wektory sprawiają, że wszystkie ramiona przeszukują te same dane.
    """

    notice = CORPUS_NOTICE

    def __init__(
        self,
        *,
        dataset: AnswerCacheDataset,
        settings: Settings,
        base_url: str,
        embed_documents_fn: EmbedDocumentsFn | None,
    ) -> None:
        if settings.retrieval_method != "bm25" and embed_documents_fn is None:
            raise ValueError("retrieval z wektorami wymaga embeddera korpusu")
        if (
            settings.effective_chunk_set_id() != dataset.chunk_set_id
            or settings.include_synthetic
        ):
            raise ValueError("ustawienia muszą wskazywać wyłącznie zestaw manifestu")
        self._dataset = dataset
        self._settings = settings
        self._base_url = base_url
        self._embed_documents_fn = embed_documents_fn
        self._vectors: dict[str, list[float]] = {}

    def _embed_corpus(self, texts: list[str], charge: ChargeFn) -> list[list[float]]:
        assert self._embed_documents_fn is not None
        missing = list(dict.fromkeys(t for t in texts if t not in self._vectors))
        if missing:
            charge(1, sum(len(text) for text in missing))
            vectors = self._embed_documents_fn(missing)
            self._vectors.update(zip(missing, vectors, strict=True))
        return [self._vectors[text] for text in texts]

    async def environment(self) -> dict[str, Any]:
        with isolated_database(self._base_url) as url:
            with psycopg.connect(url, autocommit=True) as conn:
                apply_migrations(conn, MIGRATIONS_DIR)
                version = conn.execute("SHOW server_version").fetchone()
                extensions = conn.execute(_EXTENSIONS_SQL).fetchall()
        assert version is not None
        return {
            "corpus": "isolated_database",
            "postgres": str(version[0]),
            "extensions": {str(name): str(found) for name, found in extensions},
            "migrations_sha256": migrations_sha256(),
        }

    @asynccontextmanager
    async def open(
        self, scenario: Scenario, charge: ChargeFn
    ) -> AsyncIterator[DatabaseCorpus]:
        with isolated_database(self._base_url) as url:
            with psycopg.connect(url, autocommit=True) as conn:
                apply_migrations(conn, MIGRATIONS_DIR)
            pool = create_pool(url)
            try:
                await pool.open(wait=True)
                corpus = DatabaseCorpus(
                    dataset=self._dataset,
                    scenario=scenario,
                    settings=self._settings,
                    url=url,
                    pool=pool,
                    embed_corpus=(
                        None
                        if self._settings.retrieval_method == "bm25"
                        else self._embed_corpus
                    ),
                    charge=charge,
                )
                await corpus.switch_revision(scenario.revisions[0].revision_id)
                yield corpus
            finally:
                await pool.close()
