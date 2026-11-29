"""Import migawki TechQA: weryfikacja, deduplikacja, transakcja, hash stanu."""

import hashlib
import json
import re
import statistics
import time
import zipfile
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import psycopg
from psycopg.types.json import Jsonb

from app.techqa.chunking import (
    Chunk,
    ChunkBuilder,
    ChunkerConfig,
    SourceDocument,
    chunk_document,
)
from app.techqa.normalize import normalize_body
from app.techqa.parse import parse_document

MANIFEST_PATH = Path(__file__).resolve().parent / "manifest.json"

# Stały klucz blokady doradczej importu TechQA.
IMPORT_LOCK_KEY = 7_204_001
_ENTRY_PATTERN = re.compile(r"^corpus/([^/]+)\.txt$")
_COPY_DOCUMENTS = (
    "COPY documents (snapshot_id, doc_id, canonical_doc_id, title, raw_text,"
    " raw_sha256, text, text_sha256) FROM STDIN"
)
_COPY_CHUNKS = (
    "COPY chunks (id, chunk_set_id, snapshot_id, doc_id, ordinal, headings,"
    " start_offset, end_offset, text, text_sha256, context, search_sha256)"
    " FROM STDIN"
)

Comparison = Literal["pierwszy import", "identyczny", "różny"]


class ImportFailure(Exception):
    """Weryfikacja lub zapis importu nie powiodły się; baza zostaje bez zmian."""


@dataclass(frozen=True)
class Manifest:
    source: str
    revision: str
    files: dict[str, str]
    expected_documents: int

    @property
    def snapshot_id(self) -> str:
        return f"techqa@{self.revision}"

    def chunk_set_id(self, config: ChunkerConfig) -> str:
        return f"{self.snapshot_id}/{config.variant}"


def load_manifest(path: Path = MANIFEST_PATH) -> Manifest:
    data = json.loads(path.read_text(encoding="utf-8"))
    return Manifest(
        source=data["source"],
        revision=data["revision"],
        files=dict(data["files"]),
        expected_documents=int(data["expected_documents"]),
    )


@dataclass(frozen=True)
class SnapshotSubset:
    """Podkorpus pełnej migawki, importowany pod własnym identyfikatorem.

    Plik podkorpusu czyta i sprawdza `app.techqa.subset.load_subset`.
    """

    parent_snapshot_id: str
    subset_sha256: str
    doc_ids: frozenset[str]

    @property
    def snapshot_id(self) -> str:
        return f"{self.parent_snapshot_id}~sub-{self.subset_sha256[:12]}"


@dataclass(frozen=True)
class _Target:
    """Migawka zapisywana w bazie: pełna z manifestu albo jej podkorpus."""

    manifest: Manifest
    subset: SnapshotSubset | None = None

    @property
    def snapshot_id(self) -> str:
        if self.subset is None:
            return self.manifest.snapshot_id
        return self.subset.snapshot_id

    @property
    def parent_snapshot_id(self) -> str | None:
        return None if self.subset is None else self.subset.parent_snapshot_id

    @property
    def subset_sha256(self) -> str | None:
        return None if self.subset is None else self.subset.subset_sha256

    def chunk_set_id(self, config: ChunkerConfig) -> str:
        return f"{self.snapshot_id}/{config.variant}"


@dataclass(frozen=True)
class TrainCheck:
    records: int
    references: int
    distinct_documents: int
    missing: int


@dataclass
class ImportReport:
    snapshot_id: str
    chunk_set_id: str
    files: int
    documents: int
    canonical_documents: int
    duplicate_groups: list[tuple[str, list[str]]]
    chunks: int
    chunks_median_per_document: float
    chunks_max_per_document: int
    documents_without_chunks: list[str]
    train: TrainCheck
    timings: dict[str, float] = field(default_factory=dict)
    state_sha256: str = ""
    comparison: Comparison = "pierwszy import"


@dataclass(frozen=True)
class _Document:
    doc_id: str
    canonical_doc_id: str
    title: str
    raw_text: str
    raw_sha256: str
    text: str
    text_sha256: str


@dataclass(frozen=True)
class PreparedImport:
    """Zweryfikowane dokumenty i fragmenty gotowe do zapisu przez `write_import`."""

    target: _Target
    config: ChunkerConfig
    files: int
    documents: list[_Document]
    chunks_by_doc: dict[str, list[Chunk]]
    duplicates: dict[str, list[str]]
    train: TrainCheck
    timings: dict[str, float]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _verify_files(data_dir: Path, manifest: Manifest) -> None:
    revision_file = data_dir / "revision.txt"
    if not revision_file.is_file():
        raise ImportFailure(f"Brak pliku {revision_file}")
    revision = revision_file.read_text(encoding="utf-8").strip()
    if revision != manifest.revision:
        raise ImportFailure(
            f"Rewizja {revision!r} z revision.txt różni się od manifestu"
            f" {manifest.revision!r}"
        )
    for name, expected in manifest.files.items():
        path = data_dir / name
        if not path.is_file():
            raise ImportFailure(f"Brak pliku {path}")
        actual = _sha256_file(path)
        if actual != expected:
            raise ImportFailure(
                f"SHA-256 pliku {name} ({actual}) różni się od manifestu ({expected})"
            )


def _read_corpus(zip_path: Path) -> list[tuple[str, bytes]]:
    """Zwraca (doc_id, bajty) posortowane po doc_id; katalogi pomijane."""
    entries: dict[str, bytes] = {}
    try:
        archive_file = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise ImportFailure(f"Uszkodzony plik zip {zip_path.name}: {exc}") from exc
    with archive_file as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            match = _ENTRY_PATTERN.fullmatch(info.filename)
            if match is None:
                raise ImportFailure(
                    f"Nieoczekiwany wpis w corpus.zip: {info.filename!r}"
                )
            doc_id = match.group(1)
            if doc_id in entries:
                raise ImportFailure(f"Powtórzony wpis w corpus.zip: {info.filename!r}")
            entries[doc_id] = archive.read(info)
    return sorted(entries.items())


def _check_train(train_path: Path, doc_ids: set[str]) -> TrainCheck:
    try:
        records = json.loads(train_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ImportFailure(f"Nieprawidłowy plik {train_path.name}: {exc}") from exc
    references: list[str] = []
    for record in records:
        for context in record.get("contexts") or []:
            if "filename" not in context:
                raise ImportFailure(
                    f"Rekord {record.get('id')!r} w {train_path.name}"
                    " ma kontekst bez pola filename"
                )
            filename = str(context["filename"])
            references.append(filename.removesuffix(".txt"))
    missing = sorted({ref for ref in references if ref not in doc_ids})
    if missing:
        raise ImportFailure(
            f"train.json odwołuje się do {len(missing)} nieistniejących dokumentów,"
            f" np. {', '.join(missing[:5])}"
        )
    return TrainCheck(
        records=len(records),
        references=len(references),
        distinct_documents=len(set(references)),
        missing=0,
    )


def _build_documents(
    corpus: list[tuple[str, bytes]], only: frozenset[str] | None = None
) -> list[_Document]:
    """Dokumenty korpusu, a z `only` tylko wskazane.

    `canonical_doc_id` zawsze wynika z całego korpusu, więc podkorpus nie może
    uznać kopii za dokument kanoniczny.
    """
    raw_hashes: dict[str, str] = {}
    groups: dict[str, list[str]] = defaultdict(list)
    for doc_id, raw in corpus:
        raw_sha = hashlib.sha256(raw).hexdigest()
        raw_hashes[doc_id] = raw_sha
        groups[raw_sha].append(doc_id)
    # Korpus jest posortowany po doc_id, więc ids[0] to najmniejszy doc_id grupy.
    canonical_of = {doc_id: ids[0] for ids in groups.values() for doc_id in ids}

    documents: list[_Document] = []
    for doc_id, raw in corpus:
        if only is not None and doc_id not in only:
            continue
        try:
            raw_text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ImportFailure(
                f"Plik {doc_id}.txt nie jest poprawnym UTF-8: {exc}"
            ) from exc
        try:
            parsed = parse_document(raw_text)
        except ValueError as exc:
            raise ImportFailure(f"Plik {doc_id}.txt: {exc}") from exc
        text = normalize_body(parsed.body)
        documents.append(
            _Document(
                doc_id=doc_id,
                canonical_doc_id=canonical_of[doc_id],
                title=parsed.title,
                raw_text=raw_text,
                raw_sha256=raw_hashes[doc_id],
                text=text,
                text_sha256=_sha(text),
            )
        )
    return documents


def _check_subset_documents(documents: list[_Document], subset: SnapshotSubset) -> None:
    """Każdy dokument z pliku podkorpusu jest w korpusie, a kopie mają oryginał."""
    found = {document.doc_id for document in documents}
    if len(documents) != len(subset.doc_ids):
        missing = sorted(subset.doc_ids - found)
        raise ImportFailure(
            f"Liczba dokumentów znalezionych w corpus.zip ({len(documents)}) różni"
            f" się od liczby w pliku podkorpusu ({len(subset.doc_ids)}); brakuje np."
            f" {', '.join(missing[:5])}"
        )
    orphans = sorted(
        document.doc_id
        for document in documents
        if document.canonical_doc_id not in found
    )
    if orphans:
        raise ImportFailure(
            f"Podkorpus ma kopie bez dokumentu kanonicznego ({len(orphans)}), np."
            f" {', '.join(orphans[:5])}"
        )


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _insert_chunk_set(
    conn: psycopg.Connection, target: _Target, config: ChunkerConfig
) -> None:
    conn.execute(
        "INSERT INTO chunk_sets (id, snapshot_id, variant, config, config_sha256,"
        " chunk_count, state_sha256) VALUES (%s, %s, %s, %s, %s, NULL, NULL)",
        (
            target.chunk_set_id(config),
            target.snapshot_id,
            config.variant,
            Jsonb(config.to_dict()),
            config.config_sha256(),
        ),
    )


def _ensure_snapshot(
    conn: psycopg.Connection, target: _Target, documents: list[_Document]
) -> None:
    """Tworzy migawkę z dokumentami albo sprawdza zgodność istniejącej.

    Istniejącej migawki nie zmienia: korzystają z niej inne zestawy fragmentów.
    """
    manifest = target.manifest
    snapshot_id = target.snapshot_id
    row = conn.execute(
        "SELECT source, revision, manifest, parent_snapshot_id, subset_sha256"
        " FROM snapshots WHERE id = %s",
        (snapshot_id,),
    ).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO snapshots (id, source, revision, manifest,"
            " parent_snapshot_id, subset_sha256) VALUES (%s, %s, %s, %s, %s, %s)",
            (
                snapshot_id,
                manifest.source,
                manifest.revision,
                Jsonb(manifest.files),
                target.parent_snapshot_id,
                target.subset_sha256,
            ),
        )
        with conn.cursor() as cursor, cursor.copy(_COPY_DOCUMENTS) as copy:
            for d in documents:
                copy.write_row(
                    (
                        snapshot_id,
                        d.doc_id,
                        d.canonical_doc_id,
                        d.title,
                        d.raw_text,
                        d.raw_sha256,
                        d.text,
                        d.text_sha256,
                    )
                )
        return
    hint = (
        " Niczego nie usunięto. Aby zbudować migawkę od nowa, usuń jej wiersz z"
        " tabeli snapshots (usuwa to też wszystkie jej zestawy fragmentów)."
    )
    if tuple(row) != (
        manifest.source,
        manifest.revision,
        manifest.files,
        target.parent_snapshot_id,
        target.subset_sha256,
    ):
        raise ImportFailure(
            f"Migawka {snapshot_id} w bazie ma inne źródło, rewizję lub hashe plików"
            f" niż manifest albo inny opis podkorpusu.{hint}"
        )
    stored = {
        found[0]: tuple(found[1:])
        for found in conn.execute(
            "SELECT doc_id, canonical_doc_id, title, raw_sha256, text_sha256"
            " FROM documents WHERE snapshot_id = %s",
            (snapshot_id,),
        ).fetchall()
    }
    expected = {
        d.doc_id: (d.canonical_doc_id, d.title, d.raw_sha256, d.text_sha256)
        for d in documents
    }
    differing = sorted(
        doc_id
        for doc_id in stored.keys() | expected.keys()
        if stored.get(doc_id) != expected.get(doc_id)
    )
    if differing:
        raise ImportFailure(
            f"Dokumenty migawki {snapshot_id} w bazie różnią się od importowanych"
            f" ({len(differing)}, np. {', '.join(differing[:5])}).{hint}"
        )


def _state_hash(
    conn: psycopg.Connection, target: _Target, config: ChunkerConfig
) -> str:
    """SHA-256 posortowanych wierszy z bazy (bez znaczników czasu)."""
    digest = hashlib.sha256()

    def feed(value: Any) -> None:
        digest.update(_canonical_json(value).encode("utf-8"))
        digest.update(b"\n")

    feed(["manifest", asdict(target.manifest)])
    # Tylko dla podkorpusu: hash stanu pełnej migawki się nie zmienia.
    if target.subset is not None:
        feed(["subset", target.parent_snapshot_id, target.subset_sha256])
    feed(["config", config.to_dict()])
    with conn.cursor(name="state_hash_documents") as cursor:
        cursor.execute(
            "SELECT doc_id, canonical_doc_id, title, raw_sha256, text_sha256"
            ' FROM documents WHERE snapshot_id = %s ORDER BY doc_id COLLATE "C"',
            (target.snapshot_id,),
        )
        for row in cursor:
            feed(["document", *row])
    with conn.cursor(name="state_hash_chunks") as cursor:
        cursor.execute(
            "SELECT id, doc_id, ordinal, headings, start_offset, end_offset,"
            " text_sha256, search_sha256 FROM chunks WHERE chunk_set_id = %s"
            ' ORDER BY id COLLATE "C"',
            (target.chunk_set_id(config),),
        )
        for *chunk_values, search_sha256 in cursor:
            # `search_sha256` wchodzi tylko, gdy różni się od `text_sha256`, więc
            # hash stanu zestawów bez kontekstu zostaje bez zmian.
            if search_sha256 != chunk_values[-1]:
                chunk_values.append(search_sha256)
            feed(["chunk", *chunk_values])
    return digest.hexdigest()


def prepare_import(
    data_dir: Path,
    manifest: Manifest,
    config: ChunkerConfig,
    subset: SnapshotSubset | None = None,
    build_chunks: ChunkBuilder | None = None,
) -> PreparedImport:
    """Weryfikuje pliki i dzieli dokumenty na fragmenty; nie używa bazy.

    Z `subset` powstaje osobna migawka tylko z dokumentami podkorpusu; pliki są
    weryfikowane w całości. Warianty z LLM wymagają `build_chunks`. Wywołania modelu
    dzieją się tutaj, więc długa budowa nie trzyma transakcji ani połączenia.
    """
    if config.uses_llm and build_chunks is None:
        raise ImportFailure(
            f"Wariant {config.variant} wymaga budowy z modelem (build_chunks)"
        )
    target = _Target(manifest, subset)
    if subset is not None and subset.parent_snapshot_id != manifest.snapshot_id:
        raise ImportFailure(
            f"Podkorpus dotyczy migawki {subset.parent_snapshot_id}, a manifest"
            f" opisuje {manifest.snapshot_id}"
        )
    timings: dict[str, float] = {}

    started = time.perf_counter()
    _verify_files(data_dir, manifest)
    corpus = _read_corpus(data_dir / "corpus.zip")
    # Dla podkorpusu liczbę dokumentów sprawdza `_check_subset_documents`.
    if subset is None and len(corpus) != manifest.expected_documents:
        raise ImportFailure(
            f"Liczba dokumentów w corpus.zip ({len(corpus)}) różni się od"
            f" oczekiwanej ({manifest.expected_documents})"
        )
    train = _check_train(data_dir / "train.json", {doc_id for doc_id, _ in corpus})
    timings["weryfikacja"] = time.perf_counter() - started

    started = time.perf_counter()
    files = len(corpus)
    documents = _build_documents(corpus, None if subset is None else subset.doc_ids)
    del corpus
    if subset is not None:
        _check_subset_documents(documents, subset)
    canonical: list[_Document] = []
    duplicates: dict[str, list[str]] = defaultdict(list)
    for document in documents:
        if document.doc_id == document.canonical_doc_id:
            canonical.append(document)
        else:
            duplicates[document.canonical_doc_id].append(document.doc_id)
    if build_chunks is not None and config.uses_llm:
        built = build_chunks(
            [SourceDocument(d.doc_id, d.title, d.text) for d in canonical], config
        )
        if built.keys() != {d.doc_id for d in canonical}:
            raise ImportFailure(
                "Budowa fragmentów nie zwróciła wyniku dla każdego dokumentu"
            )
        chunks_by_doc = {d.doc_id: built[d.doc_id] for d in canonical}
    else:
        chunks_by_doc = {d.doc_id: chunk_document(d.text, config) for d in canonical}
    timings["normalizacja i chunking"] = time.perf_counter() - started

    return PreparedImport(
        target=target,
        config=config,
        files=files,
        documents=documents,
        chunks_by_doc=chunks_by_doc,
        duplicates=dict(duplicates),
        train=train,
        timings=timings,
    )


def write_import(conn: psycopg.Connection, prepared: PreparedImport) -> ImportReport:
    """Zapisuje przygotowany zestaw fragmentów jedną transakcją.

    Migawka i dokumenty powstają przy pierwszym imporcie. Później import zastępuje
    tylko zestaw wariantu z konfiguracji; pozostałe zestawy zostają.
    """
    target = prepared.target
    config = prepared.config
    documents = prepared.documents
    chunks_by_doc = prepared.chunks_by_doc
    timings = dict(prepared.timings)
    chunk_set_id = target.chunk_set_id(config)
    per_document = [len(chunks) for chunks in chunks_by_doc.values()]

    started = time.perf_counter()
    with conn.transaction():
        # Blokada: dwa równoległe importy nie mogą czytać nieaktualnego stanu.
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (IMPORT_LOCK_KEY,))
        # 1. poprzedni hash stanu (brak wiersza oznacza pierwszy import)
        row = conn.execute(
            "SELECT state_sha256 FROM chunk_sets WHERE id = %s", (chunk_set_id,)
        ).fetchone()
        had_previous = row is not None
        previous = row[0] if row else None
        # 2.
        conn.execute("SET LOCAL work_mem = '64MB'")
        # 3. migawka i dokumenty (wspólne dla wszystkich zestawów)
        _ensure_snapshot(conn, target, documents)
        # 4. usunięcie poprzedniego stanu tylko tego zestawu
        conn.execute("DELETE FROM chunks WHERE chunk_set_id = %s", (chunk_set_id,))
        conn.execute("DELETE FROM chunk_sets WHERE id = %s", (chunk_set_id,))
        # 5.
        _insert_chunk_set(conn, target, config)
        # 6.
        with conn.cursor() as cursor, cursor.copy(_COPY_CHUNKS) as copy:
            for doc_id, chunks in chunks_by_doc.items():
                for chunk in chunks:
                    copy.write_row(
                        (
                            f"{chunk_set_id}/{doc_id}/{chunk.ordinal}",
                            chunk_set_id,
                            target.snapshot_id,
                            doc_id,
                            chunk.ordinal,
                            list(chunk.headings),
                            chunk.start,
                            chunk.end,
                            chunk.text,
                            _sha(chunk.text),
                            chunk.context,
                            _sha(chunk.search_text),
                        )
                    )
        timings["zapis"] = time.perf_counter() - started
        # 7.
        started = time.perf_counter()
        state_sha256 = _state_hash(conn, target, config)
        timings["hash stanu"] = time.perf_counter() - started
        # 8.
        count_row = conn.execute(
            "SELECT count(*) FROM chunks WHERE chunk_set_id = %s", (chunk_set_id,)
        ).fetchone()
        if count_row is None:
            raise ImportFailure("Nie udało się policzyć fragmentów zestawu")
        chunk_count = int(count_row[0])
        conn.execute(
            "UPDATE chunk_sets SET chunk_count = %s, state_sha256 = %s,"
            " built_at = now() WHERE id = %s",
            (chunk_count, state_sha256, chunk_set_id),
        )
    # 9. commit następuje przy wyjściu z bloku transaction()

    comparison: Comparison
    if not had_previous or previous is None:
        comparison = "pierwszy import"
    elif previous == state_sha256:
        comparison = "identyczny"
    else:
        comparison = "różny"

    return ImportReport(
        snapshot_id=target.snapshot_id,
        chunk_set_id=chunk_set_id,
        files=prepared.files,
        documents=len(documents),
        canonical_documents=len(chunks_by_doc),
        duplicate_groups=sorted(
            (canonical, sorted(copies))
            for canonical, copies in prepared.duplicates.items()
        ),
        chunks=chunk_count,
        chunks_median_per_document=float(statistics.median(per_document))
        if per_document
        else 0.0,
        chunks_max_per_document=max(per_document, default=0),
        documents_without_chunks=sorted(
            doc_id for doc_id, chunks in chunks_by_doc.items() if not chunks
        ),
        train=prepared.train,
        timings=timings,
        state_sha256=state_sha256,
        comparison=comparison,
    )


def import_snapshot(
    conn: psycopg.Connection,
    data_dir: Path,
    manifest: Manifest,
    config: ChunkerConfig,
    subset: SnapshotSubset | None = None,
    build_chunks: ChunkBuilder | None = None,
) -> ImportReport:
    """Weryfikuje migawkę i buduje jeden zestaw fragmentów: `prepare_import`,
    a potem `write_import`."""
    prepared = prepare_import(data_dir, manifest, config, subset, build_chunks)
    return write_import(conn, prepared)
