"""Zamrożony podkorpus eksperymentu z chunkingiem (S-12): przygotowanie i odczyt.

Plik zawiera tylko identyfikatory dokumentów, więc można go commitować. Składa się
ze złotych dokumentów pytań, trudnych rozpraszaczy (sąsiedzi BM25) i losowego
dopełnienia dokumentami kanonicznymi.
"""

import hashlib
import json
import random
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal, Self

import psycopg
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.evals.dataset import (
    DatasetError,
    load_verified_dataset_with_metadata,
)
from app.evals.prepare import fetch_document_metadata
from app.evals.retrieval_dataset import (
    DEFAULT_ABSTENTION_DATASET_PATH,
    DEFAULT_RETRIEVAL_DATASET_PATH,
    load_retrieval_dataset_with_metadata,
)
from app.techqa.importer import Manifest, SnapshotSubset, load_manifest
from app.techqa.search import BM25_ORDER_BY, BM25_WHERE

DEFAULT_SUBSET_PATH = Path("evals/chunking/subset.json")
DEFAULT_SUBSET_SIZE = 6000
DEFAULT_SUBSET_NEIGHBORS = 20
DEFAULT_SUBSET_SEED = 1201

# Warunek i kolejność są te same co w wyszukiwaniu aplikacji; `id` rozstrzyga remisy
# wyniku BM25.
_NEIGHBOR_SQL = f"""
SELECT doc_id
FROM chunks
WHERE {BM25_WHERE}
ORDER BY {BM25_ORDER_BY}
LIMIT %(k)s
"""
# Ile fragmentów pobrać na start na każdy szukany dokument.
_CHUNKS_PER_DOCUMENT = 5


class SubsetParameters(BaseModel):
    """Parametry wyboru; razem z listą dokumentów tworzą `subset_sha256`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    size: int = Field(ge=1)
    neighbors: int = Field(ge=1)
    seed: int
    # Zestaw i stan, na których policzono sąsiadów BM25.
    neighbors_chunk_set_id: str
    neighbors_chunk_set_state_sha256: str | None


class SubsetCounts(BaseModel):
    """Liczności grup; każdy dokument należy do pierwszej grupy, do której trafił."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    questions: int  # pytania, dla których szukano sąsiadów
    gold: int
    neighbors: int
    random: int


def subset_sha256(doc_ids: Sequence[str], parameters: SubsetParameters) -> str:
    """SHA-256 kanonicznego JSON-a listy dokumentów i parametrów."""
    canonical = json.dumps(
        {"doc_ids": list(doc_ids), "parameters": parameters.model_dump(mode="json")},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class SubsetFile(BaseModel):
    """Kontrakt pliku `backend/evals/chunking/subset.json`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    parent_snapshot_id: str
    parameters: SubsetParameters
    counts: SubsetCounts
    subset_sha256: str
    doc_ids: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        if self.doc_ids != sorted(set(self.doc_ids)):
            raise ValueError("doc_ids muszą być posortowane i bez powtórzeń")
        counted = self.counts.gold + self.counts.neighbors + self.counts.random
        if counted != len(self.doc_ids):
            raise ValueError("liczności grup nie sumują się do liczby doc_ids")
        if self.subset_sha256 != subset_sha256(self.doc_ids, self.parameters):
            raise ValueError("subset_sha256 nie odpowiada liście i parametrom")
        return self

    def to_snapshot_subset(self) -> SnapshotSubset:
        return SnapshotSubset(
            parent_snapshot_id=self.parent_snapshot_id,
            subset_sha256=self.subset_sha256,
            doc_ids=frozenset(self.doc_ids),
        )


def load_subset(path: Path) -> SubsetFile:
    """Wczytuje plik podkorpusu i sprawdza jego spójność oraz hash."""
    if not path.is_file():
        raise DatasetError(f"Brak pliku podkorpusu {path}")
    try:
        return SubsetFile.model_validate_json(path.read_text(encoding="utf-8-sig"))
    except (ValidationError, UnicodeDecodeError) as exc:
        raise DatasetError(f"Nieprawidłowy plik podkorpusu {path}: {exc}") from exc


def top_bm25_documents(
    conn: psycopg.Connection, query: str, *, chunk_set_id: str, count: int
) -> list[str]:
    """Do `count` różnych dokumentów w kolejności ich najlepszego fragmentu."""
    limit = count * _CHUNKS_PER_DOCUMENT
    while True:
        rows = conn.execute(
            _NEIGHBOR_SQL,
            {"query": query, "chunk_set_ids": [chunk_set_id], "k": limit},
        ).fetchall()
        documents = list(dict.fromkeys(str(row[0]) for row in rows))
        if len(documents) >= count or len(rows) < limit:
            return documents[:count]
        # Kilka dokumentów zajęło całą listę fragmentów: trzeba sięgnąć głębiej.
        limit *= 4


def _questions_and_gold(
    *,
    techqa_dir: Path,
    retrieval_dataset_path: Path,
    abstention_dataset_path: Path,
    manifest: Manifest,
) -> tuple[Mapping[str, str], set[str]]:
    """Pytania (`question_id` -> treść) i złote dokumenty obu zestawów.

    Odpowiadalne pytanie bez `canonical_doc_id` nie ma złotego dokumentu, ale
    dostaje sąsiadów BM25 jak pozostałe.
    """
    questions: dict[str, str] = {}
    gold: set[str] = set()
    splits: tuple[Literal["dev", "test"], ...] = ("dev", "test")
    for split in splits:
        retrieval = load_retrieval_dataset_with_metadata(
            retrieval_dataset_path, techqa_dir, split=split, manifest=manifest
        )
        if retrieval.metadata.snapshot_id != manifest.snapshot_id:
            raise DatasetError("Zestaw wyszukiwania dotyczy innej migawki")
        for item in retrieval.items:
            questions[item.question_id] = item.question
            gold.add(item.gold_doc_id)
    abstention = load_verified_dataset_with_metadata(
        abstention_dataset_path, techqa_dir, split="all", manifest=manifest
    )
    for entry in abstention.items:
        if entry.verified_label != "answerable_in_corpus":
            continue
        questions[entry.question_id] = entry.question
        if entry.canonical_doc_id is not None:
            gold.add(entry.canonical_doc_id)
    return questions, gold


def prepare_chunking_subset(
    conn: psycopg.Connection,
    *,
    techqa_dir: Path,
    out_path: Path,
    chunk_set_id: str,
    retrieval_dataset_path: Path = DEFAULT_RETRIEVAL_DATASET_PATH,
    abstention_dataset_path: Path = DEFAULT_ABSTENTION_DATASET_PATH,
    size: int = DEFAULT_SUBSET_SIZE,
    neighbors: int = DEFAULT_SUBSET_NEIGHBORS,
    seed: int = DEFAULT_SUBSET_SEED,
    manifest: Manifest | None = None,
    overwrite: bool = False,
) -> SubsetFile:
    """Wyznacza podkorpus z bazy z pełną migawką i zapisuje go do `out_path`.

    Bazy nie zmienia. Złote dokumenty i sąsiedzi wchodzą zawsze: gdy jest ich
    więcej niż `size`, podkorpus jest większy i nie ma losowego dopełnienia.
    """
    if out_path.exists() and not overwrite:
        raise FileExistsError(
            f"Plik podkorpusu już istnieje: {out_path}. Podkorpus jest zamrożony;"
            " użyj flagi --force (overwrite=True), aby go zastąpić."
        )
    if size < 1 or neighbors < 1:
        raise ValueError("size i neighbors muszą być dodatnie")

    active_manifest = manifest if manifest is not None else load_manifest()
    questions, gold = _questions_and_gold(
        techqa_dir=techqa_dir,
        retrieval_dataset_path=retrieval_dataset_path,
        abstention_dataset_path=abstention_dataset_path,
        manifest=active_manifest,
    )

    row = conn.execute(
        "SELECT snapshot_id, state_sha256 FROM chunk_sets WHERE id = %s",
        (chunk_set_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"nieznany zestaw fragmentów: {chunk_set_id}")
    if row[0] != active_manifest.snapshot_id:
        raise DatasetError(
            f"Zestaw {chunk_set_id} nie należy do pełnej migawki"
            f" {active_manifest.snapshot_id}"
        )
    parameters = SubsetParameters(
        size=size,
        neighbors=neighbors,
        seed=seed,
        neighbors_chunk_set_id=chunk_set_id,
        neighbors_chunk_set_state_sha256=row[1],
    )

    canonical_doc_map, _ = fetch_document_metadata(conn, active_manifest.snapshot_id)
    canonical = {
        doc_id for doc_id, target in canonical_doc_map.items() if doc_id == target
    }
    invalid_gold = sorted(gold - canonical)
    if invalid_gold:
        raise DatasetError(
            f"Złote dokumenty spoza dokumentów kanonicznych migawki"
            f" ({len(invalid_gold)}), np. {', '.join(invalid_gold[:5])}"
        )

    found: set[str] = set()
    for question_id in sorted(questions):
        found.update(
            top_bm25_documents(
                conn,
                questions[question_id],
                chunk_set_id=chunk_set_id,
                count=neighbors,
            )
        )
    distractors = found - gold
    mandatory = gold | distractors

    pool = sorted(canonical - mandatory)
    needed = min(max(0, size - len(mandatory)), len(pool))
    sampled = random.Random(f"{seed}:chunking-subset").sample(pool, needed)

    doc_ids = sorted(mandatory.union(sampled))
    subset = SubsetFile(
        parent_snapshot_id=active_manifest.snapshot_id,
        parameters=parameters,
        counts=SubsetCounts(
            questions=len(questions),
            gold=len(gold),
            neighbors=len(distractors),
            random=len(sampled),
        ),
        subset_sha256=subset_sha256(doc_ids, parameters),
        doc_ids=doc_ids,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(subset.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return subset
