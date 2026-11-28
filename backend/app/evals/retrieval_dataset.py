"""Zestaw pytań do porównania wyszukiwania: przygotowanie, przegląd, zamrożenie
zestawu i zamrożenie decyzji o kandydacie i progu."""

import hashlib
import json
import math
import random
import textwrap
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal, get_args

import psycopg
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.evals.dataset import (
    DEFAULT_DEV_RATIO,
    DEFAULT_SPLIT_SEED,
    AbstentionDatasetFile,
    DatasetError,
    Split,
    TechQARecord,
    assign_splits,
    deduplicate_and_filter,
    find_duplicate_groups,
    load_techqa_records,
    resolve_canonical_doc_id,
)
from app.evals.prepare import fetch_document_metadata
from app.techqa.importer import Manifest, load_manifest
from app.techqa.search import FTS_OR_TSQUERY

REVIEW_MARKDOWN_FILENAME = "retrieval-gold-review.md"
TEMPLATE_JSON_FILENAME = "retrieval-labels-template.json"
DEFAULT_RETRIEVAL_DATASET_PATH = Path("evals/retrieval-dataset.json")
DEFAULT_ABSTENTION_DATASET_PATH = Path("evals/abstention-dataset.json")

DEFAULT_REVIEW_SAMPLE = 40
DEFAULT_REVIEW_SEED = 20261125

FRAGMENT_CHARS = 1000
_WRAP_COLUMNS = 100

# Zamrożony plik jest commitowany, więc notatka nie może przenosić treści TechQA.
MAX_NOTE_CHARS = 500
VERBATIM_NOTE_CHARS = 40

GoldReview = Literal["valid", "invalid", "unclear"]
_GOLD_REVIEW_VALUES: tuple[str, ...] = get_args(GoldReview)

# Kandydaci na domyślną metodę w kolejności rozstrzygania remisu (prostsza wygrywa).
# FTS to tylko punkt odniesienia.
CandidateMethod = Literal["bm25", "vector", "hybrid"]
CANDIDATE_METHODS: tuple[CandidateMethod, ...] = get_args(CandidateMethod)
BASELINE_METHOD: CandidateMethod = "bm25"
PRIMARY_K = 8
PRIMARY_METRIC: Literal["recall_chunks@8"] = "recall_chunks@8"

# Fragment złotego dokumentu najlepiej pasujący (FTS-OR) do pytania z odpowiedzią.
_BEST_CHUNK_SQL = f"""
SELECT text
FROM chunks, (SELECT {FTS_OR_TSQUERY} AS q) AS terms
WHERE chunk_set_id = %(chunk_set_id)s AND doc_id = %(doc_id)s
ORDER BY ts_rank_cd(tsv, q) DESC NULLS LAST, ordinal
LIMIT 1
"""

_TEMPLATE_INSTRUCTIONS = (
    "Uzupełnij tylko pozycje z polem review_number (są na początku listy, w tej samej"
    " kolejności co w retrieval-gold-review.md). gold_review: valid | invalid |"
    " unclear. reviewer_note: własnymi słowami, bez cytatów z TechQA. reviewed_at:"
    " opcjonalnie RRRR-MM-DD."
    " Pozostałych pozycji i pól nie zmieniaj."
)


class RetrievalEntry(BaseModel):
    """Pozycja zamrożonego zestawu: same identyfikatory i etykiety, bez treści."""

    model_config = ConfigDict(frozen=True)

    question_id: str
    split: Split
    gold_doc_id: str = Field(min_length=1)  # kanoniczny doc_id
    gold_review: GoldReview | None = None  # None poza próbką przeglądu
    reviewer_note: str = ""
    reviewed_at: str = ""


class RetrievalDatasetFile(BaseModel):
    """Kontrakt zamrożonego pliku `backend/evals/retrieval-dataset.json`."""

    model_config = ConfigDict(frozen=True)

    schema_version: Literal[1] = 1
    snapshot_id: str
    train_json_sha256: str
    split_seed: int = DEFAULT_SPLIT_SEED
    dev_ratio: float = DEFAULT_DEV_RATIO
    excluded_conflict_ids: list[str] = Field(default_factory=list)
    review_sample_seed: int = DEFAULT_REVIEW_SEED
    items: list[RetrievalEntry]
    # Zamrożona decyzja o kandydacie i progu; zapisywana po przebiegu dev.
    decision: dict[str, Any] | None = None


class RetrievalItem(BaseModel):
    """Aktywne pytanie ewaluacji wyszukiwania po złączeniu z `train.json`."""

    model_config = ConfigDict(frozen=True)

    question_id: str
    split: Split
    gold_doc_id: str
    gold_review: GoldReview | None = None
    question: str
    answer: str


class ReviewSampleCounts(BaseModel):
    """Etykiety próbki przeglądu w całym zamrożonym zestawie."""

    model_config = ConfigDict(frozen=True)

    n: int
    valid: int
    invalid: int
    unclear: int


class RetrievalDecision(BaseModel):
    """Decyzja zamrożona po przebiegu dev, przed przebiegiem testowym."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    candidate_method: CandidateMethod
    primary_metric: Literal["recall_chunks@8"] = PRIMARY_METRIC
    threshold: float = Field(ge=0, le=1)
    config_sha256: str
    dev_run: str
    frozen_at: str


class DecisionOutcome(BaseModel):
    """Wynik reguły z testu: która metoda ma być domyślna i dlaczego."""

    model_config = ConfigDict(frozen=True)

    default_method: CandidateMethod
    candidate_confirmed: bool
    reason: str


class DevRunEvidence(BaseModel):
    """Dane przebiegu potrzebne do zamrożenia decyzji."""

    model_config = ConfigDict(frozen=True)

    run_name: str
    split: Split
    config_sha256: str
    dataset_sha256: str
    # metoda -> question_id -> (złoty doc_id, trafienie w `PRIMARY_METRIC`)
    hits: dict[str, dict[str, tuple[str, bool]]]


class RetrievalDatasetMetadata(BaseModel):
    """Metadane wczytanego splitu do raportów ewaluacji."""

    model_config = ConfigDict(frozen=True)

    schema_version: int
    snapshot_id: str
    train_json_sha256: str
    split_seed: int
    dev_ratio: float
    excluded_conflict_ids: list[str]
    review_sample_seed: int
    split: Split
    total_items: int
    invalid_count: int
    unclear_count: int
    active_count: int
    review_sample: ReviewSampleCounts
    # Grupy identycznych pytań w `train.json` według kodu deduplikacji.
    duplicate_question_groups: int
    # Hash zestawu bez pola `decision` (patrz `retrieval_dataset_sha256`).
    dataset_sha256: str
    decision: dict[str, Any] | None


class LoadedRetrievalDataset(BaseModel):
    """Aktywne pytania splitu wraz z metadanymi (w tym liczbą wykluczonych)."""

    model_config = ConfigDict(frozen=True)

    metadata: RetrievalDatasetMetadata
    items: list[RetrievalItem]


class PrepareReport(BaseModel):
    """Podsumowanie przygotowania zestawu i próbki do przeglądu."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str
    chunk_set_id: str
    total_records: int
    deduplicated_records: int
    conflict_groups: int
    excluded_conflict_ids: int
    dev_items: int
    test_items: int
    distinct_gold_docs: int
    review_sample: int
    split_matches_abstention: int  # liczba wspólnych question_id o zgodnym splicie
    review_markdown_path: Path
    template_json_path: Path
    backup_paths: list[Path]


class FreezeSummary(BaseModel):
    """Podsumowanie walidacji i zapisu zamrożonego zestawu."""

    model_config = ConfigDict(frozen=True)

    target_path: Path
    total_items: int
    dev_items: int
    test_items: int
    review_sample: int
    valid_count: int
    invalid_count: int
    unclear_count: int
    split_matches_abstention: int

    @property
    def valid_rate(self) -> float:
        """Odsetek poprawnych powiązań w próbce (`valid` / cała próbka)."""
        return self.valid_count / self.review_sample


def select_review_sample(
    items: Iterable[RetrievalEntry], *, size: int, seed: int
) -> list[str]:
    """Losuje bez zwracania `size` pytań dev; wynik posortowany po `question_id`.

    Pozycja na zwróconej liście (od 1) to numer pytania w materiałach przeglądu.
    """
    if size < 1:
        raise ValueError("Próbka przeglądu musi być dodatnia")
    pool = sorted(item.question_id for item in items if item.split == "dev")
    if size > len(pool):
        raise DatasetError(
            f"Próbka przeglądu ({size}) jest większa niż split dev ({len(pool)})"
        )
    return sorted(random.Random(f"{seed}:retrieval-review").sample(pool, size))


def _read_json(path: Path, label: str) -> Any:
    if not path.is_file():
        raise DatasetError(f"Brak pliku {label} {path}")
    try:
        # `utf-8-sig`: edytory Windows potrafią dopisać BOM przy ręcznej edycji.
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise DatasetError(f"Nieprawidłowy JSON {label} {path}: {exc}") from exc


def assert_split_matches_abstention(
    dataset: RetrievalDatasetFile, abstention_dataset_path: Path
) -> int:
    """Sprawdza, że wspólne `question_id` mają ten sam split co w zestawie S-06.

    Zwraca liczbę porównanych pytań.
    """
    raw = _read_json(abstention_dataset_path, "zestawu abstynencji")
    try:
        abstention = AbstentionDatasetFile.model_validate(raw)
    except ValidationError as exc:
        raise DatasetError(
            f"Nieprawidłowy schemat {abstention_dataset_path}: {exc}"
        ) from exc

    abstention_splits = {entry.question_id: entry.split for entry in abstention.items}
    common = [item for item in dataset.items if item.question_id in abstention_splits]
    mismatched = sorted(
        item.question_id
        for item in common
        if item.split != abstention_splits[item.question_id]
    )
    if mismatched:
        raise DatasetError(
            f"Split niezgodny z zestawem S-06 dla {len(mismatched)} pytań, np."
            f" {', '.join(mismatched[:5])}"
        )
    return len(common)


def _validate_dataset(
    dataset: RetrievalDatasetFile,
    records: Sequence[TechQARecord],
    manifest: Manifest,
) -> dict[str, TechQARecord]:
    """Waliduje spójność zestawu z `train.json` i manifestem (bez bazy)."""
    if dataset.snapshot_id != manifest.snapshot_id:
        raise DatasetError(
            f"snapshot_id w zestawie ({dataset.snapshot_id!r}) różni się od manifestu"
            f" ({manifest.snapshot_id!r})"
        )
    expected_sha = manifest.files.get("train.json")
    if dataset.train_json_sha256 != expected_sha:
        raise DatasetError(
            f"train_json_sha256 w zestawie ({dataset.train_json_sha256}) różni się od"
            f" manifestu ({expected_sha})"
        )

    seen_ids: set[str] = set()
    for item in dataset.items:
        if item.question_id in seen_ids:
            raise DatasetError(f"Duplikat question_id w zestawie: {item.question_id}")
        seen_ids.add(item.question_id)

    dev_docs = {item.gold_doc_id for item in dataset.items if item.split == "dev"}
    test_docs = {item.gold_doc_id for item in dataset.items if item.split == "test"}
    leaked_docs = sorted(dev_docs & test_docs)
    if leaked_docs:
        raise DatasetError(
            "Wykryto przeciek canonical_doc_id między dev i test:"
            f" {', '.join(leaked_docs[:5])}"
        )

    deduped, conflict_groups = deduplicate_and_filter(list(records))
    conflict_ids = sorted(
        record_id for group in conflict_groups for record_id in group.record_ids
    )
    if sorted(dataset.excluded_conflict_ids) != conflict_ids:
        raise DatasetError("excluded_conflict_ids nie zgadza się z train.json")

    answerable = {record.id: record for record in deduped if not record.is_impossible}
    unexpected = sorted(seen_ids - answerable.keys())
    missing = sorted(answerable.keys() - seen_ids)
    if unexpected or missing:
        raise DatasetError(
            "Zestaw nie odpowiada pytaniom z odpowiedzią po deduplikacji:"
            f" nadmiarowe {len(unexpected)} {unexpected[:5]},"
            f" brakujące {len(missing)} {missing[:5]}"
        )

    # Mapę kanoniczną odtwarza sam zestaw: ten sam dokument z `contexts` musi mieć
    # zawsze ten sam złoty dokument, a podział liczony z tej mapy musi się zgadzać.
    canonical_doc_map: dict[str, str] = {}
    for item in dataset.items:
        doc_id = answerable[item.question_id].primary_doc_id
        if doc_id is None:
            raise DatasetError(f"Brak dokumentu w contexts dla {item.question_id}")
        if canonical_doc_map.setdefault(doc_id, item.gold_doc_id) != item.gold_doc_id:
            raise DatasetError(
                f"Niespójny gold_doc_id dla {item.question_id}: ten sam dokument"
                " źródłowy ma różne dokumenty kanoniczne"
            )
    splits = assign_splits(
        deduped,
        canonical_doc_map=canonical_doc_map,
        dev_ratio=dataset.dev_ratio,
        seed=dataset.split_seed,
    )
    wrong_split = sorted(
        item.question_id
        for item in dataset.items
        if item.split != splits[item.question_id]
    )
    if wrong_split:
        raise DatasetError(
            f"Split w zestawie różni się od przeliczonego dla {len(wrong_split)}"
            f" pytań, np. {', '.join(wrong_split[:5])}"
        )
    return answerable


def wrapped_block(text: str) -> list[str]:
    """Blok kodu z zawiniętymi wierszami: treść TechQA nie psuje układu Markdown."""
    wrapped = [
        part
        for line in text.strip().splitlines()
        for part in (
            textwrap.wrap(
                line,
                width=_WRAP_COLUMNS,
                replace_whitespace=False,
                break_long_words=False,
                break_on_hyphens=False,
            )
            or [""]
        )
    ]
    fence = "```"
    while any(fence in line for line in wrapped):
        fence += "`"
    return [f"{fence}text", *wrapped, fence]


def _fragment(text: str) -> str:
    """Początek fragmentu, ok. `FRAGMENT_CHARS` znaków, ucięty na granicy słowa."""
    stripped = text.strip()
    if len(stripped) <= FRAGMENT_CHARS:
        return stripped
    head = stripped[: FRAGMENT_CHARS + 1]
    cut = max(head.rfind(" "), head.rfind("\n"))
    return stripped[: cut if cut > 0 else FRAGMENT_CHARS].rstrip() + " […]"


def _render_review_markdown(
    *,
    snapshot_id: str,
    chunk_set_id: str,
    seed: int,
    entries: Sequence[tuple[TechQARecord, str, str, str | None]],
) -> str:
    """`entries`: rekord, złoty doc_id, tytuł i fragment (w kolejności numeracji)."""
    total = len(entries)
    lines: list[str] = [
        "# Przegląd powiązań pytanie–dokument (próbka dev)",
        "",
        f"- Migawka: `{snapshot_id}`",
        f"- Zestaw fragmentów: `{chunk_set_id}`",
        f"- Liczba pozycji: {total} (losowanie z dev, seed {seed})",
        "",
        "## Instrukcja",
        "",
        f"Etykiety wpisz w `{TEMPLATE_JSON_FILENAME}`, w polu `gold_review` pozycji o"
        " tym samym numerze (`review_number`) i `question_id`. Te pozycje są na"
        " początku listy `items`. Dozwolone wartości:",
        "",
        "- `valid`: złoty dokument zawiera odpowiedź na pytanie,",
        "- `invalid`: złoty dokument nie odpowiada na pytanie (pozycja wypadnie z"
        " metryk),",
        "- `unclear`: nie da się rozstrzygnąć (pozycja zostaje w metrykach i jest"
        " liczona osobno).",
        "",
        "`reviewer_note` (opcjonalnie) napisz własnymi słowami. Nie kopiuj treści"
        " pytania, odpowiedzi ani dokumentu: notatka trafia do repozytorium."
        f" Limit to {MAX_NOTE_CHARS} znaków. `reviewed_at` (opcjonalnie) w formacie"
        " RRRR-MM-DD.",
        "",
        "Fragment to tylko pomoc: najlepiej pasujący do pytania i odpowiedzi chunk"
        f" złotego dokumentu, przycięty do ok. {FRAGMENT_CHARS} znaków. Cały dokument"
        " to plik `corpus/<doc_id>.txt` w `corpus.zip` migawki TechQA.",
        "",
    ]
    for number, (record, gold_doc_id, title, chunk_text) in enumerate(entries, 1):
        lines.extend([f"## {number}/{total}: {record.id}", "", "**Pytanie:**", ""])
        lines.extend(wrapped_block(record.question))
        lines.extend(["", "**Odpowiedź referencyjna:**", ""])
        lines.extend(wrapped_block(record.answer))
        lines.extend(["", f"**Złoty dokument:** `{gold_doc_id}`", ""])
        lines.extend(wrapped_block(title))
        lines.extend(["", "**Fragment:**", ""])
        if chunk_text is None:
            lines.append("_Dokument nie ma fragmentów w tym zestawie._")
        else:
            lines.extend(wrapped_block(_fragment(chunk_text)))
        lines.append("")
    return "\n".join(lines)


def backup_file(path: Path) -> Path:
    """Kopiuje plik pod pierwszą wolną nazwę `<nazwa>.bak<n><rozszerzenie>`."""
    number = 1
    while True:
        target = path.with_name(f"{path.stem}.bak{number}{path.suffix}")
        try:
            with target.open("xb") as handle:
                handle.write(path.read_bytes())
        except FileExistsError:
            number += 1
            continue
        return target


def prepare_retrieval_dataset(
    conn: psycopg.Connection,
    *,
    techqa_dir: Path,
    chunk_set_id: str,
    out_dir: Path,
    review_sample: int = DEFAULT_REVIEW_SAMPLE,
    seed: int = DEFAULT_REVIEW_SEED,
    abstention_dataset_path: Path = DEFAULT_ABSTENTION_DATASET_PATH,
    manifest: Manifest | None = None,
    overwrite: bool = False,
) -> PrepareReport:
    """Buduje zestaw z podziałem S-06 i zapisuje materiały przeglądu próbki dev.

    Istniejących plików nie nadpisuje, bo mogą zawierać ręcznie wpisane etykiety.
    Z `overwrite=True` najpierw robi ich kopie zapasowe.
    """
    review_markdown_path = out_dir / REVIEW_MARKDOWN_FILENAME
    template_json_path = out_dir / TEMPLATE_JSON_FILENAME
    existing = [
        path for path in (template_json_path, review_markdown_path) if path.exists()
    ]
    if existing and not overwrite:
        raise FileExistsError(
            "Pliki przeglądu już istnieją:"
            f" {', '.join(str(path) for path in existing)}. Mogą zawierać ręcznie"
            " wpisane etykiety. Użyj flagi --force (overwrite=True), aby je zastąpić;"
            " wcześniej powstaną kopie zapasowe."
        )

    active_manifest = manifest if manifest is not None else load_manifest()
    records = load_techqa_records(techqa_dir, manifest=active_manifest)
    deduped, conflict_groups = deduplicate_and_filter(records)
    excluded_conflict_ids = sorted(
        record_id for group in conflict_groups for record_id in group.record_ids
    )

    canonical_doc_map, doc_titles = fetch_document_metadata(
        conn, active_manifest.snapshot_id
    )
    splits = assign_splits(
        deduped,
        canonical_doc_map=canonical_doc_map,
        dev_ratio=DEFAULT_DEV_RATIO,
        seed=DEFAULT_SPLIT_SEED,
    )

    answerable = {record.id: record for record in deduped if not record.is_impossible}
    entries: list[RetrievalEntry] = []
    for question_id, record in answerable.items():
        doc_id = record.primary_doc_id
        gold_doc_id = resolve_canonical_doc_id(record, canonical_doc_map)
        if doc_id is None or gold_doc_id is None or len(set(record.doc_ids)) != 1:
            raise DatasetError(
                f"Pytanie {question_id} nie ma dokładnie jednego dokumentu w contexts"
            )
        if doc_id not in canonical_doc_map:
            raise DatasetError(
                f"Dokumentu {doc_id} ({question_id}) nie ma w bazie dla migawki"
                f" {active_manifest.snapshot_id}"
            )
        entries.append(
            RetrievalEntry(
                question_id=question_id,
                split=splits[question_id],
                gold_doc_id=gold_doc_id,
            )
        )

    dataset = RetrievalDatasetFile(
        snapshot_id=active_manifest.snapshot_id,
        train_json_sha256=active_manifest.files["train.json"],
        split_seed=DEFAULT_SPLIT_SEED,
        dev_ratio=DEFAULT_DEV_RATIO,
        excluded_conflict_ids=excluded_conflict_ids,
        review_sample_seed=seed,
        items=entries,
    )
    compared = assert_split_matches_abstention(dataset, abstention_dataset_path)
    sample_ids = select_review_sample(entries, size=review_sample, seed=seed)
    entries_by_id = {entry.question_id: entry for entry in entries}

    review_entries: list[tuple[TechQARecord, str, str, str | None]] = []
    for question_id in sample_ids:
        record = answerable[question_id]
        gold_doc_id = entries_by_id[question_id].gold_doc_id
        row = conn.execute(
            _BEST_CHUNK_SQL,
            {
                "query": f"{record.question}\n{record.answer}",
                "chunk_set_id": chunk_set_id,
                "doc_id": gold_doc_id,
            },
        ).fetchone()
        review_entries.append(
            (
                record,
                gold_doc_id,
                doc_titles.get(gold_doc_id, ""),
                None if row is None else str(row[0]),
            )
        )
    if all(chunk_text is None for *_, chunk_text in review_entries):
        raise DatasetError(
            f"Zestaw fragmentów {chunk_set_id} nie ma fragmentów złotych dokumentów"
        )

    # Pozycje próbki są na początku szablonu, w kolejności numeracji z Markdown.
    numbers = {question_id: number for number, question_id in enumerate(sample_ids, 1)}
    ordered = sorted(
        entries,
        key=lambda entry: (
            numbers.get(entry.question_id, len(numbers) + 1),
            entry.question_id,
        ),
    )
    template_items: list[dict[str, Any]] = []
    for entry in ordered:
        number = numbers.get(entry.question_id)
        template_items.append(
            {
                **({} if number is None else {"review_number": number}),
                "question_id": entry.question_id,
                "gold_review": None,
                "reviewer_note": "",
                "reviewed_at": "",
                "split": entry.split,
                "gold_doc_id": entry.gold_doc_id,
            }
        )
    template_payload: dict[str, Any] = {
        "instructions": _TEMPLATE_INSTRUCTIONS,
        **dataset.model_dump(mode="json", exclude={"items", "decision"}),
        "items": template_items,
    }
    review_markdown = _render_review_markdown(
        snapshot_id=active_manifest.snapshot_id,
        chunk_set_id=chunk_set_id,
        seed=seed,
        entries=review_entries,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    backup_paths = [backup_file(path) for path in existing]
    review_markdown_path.write_text(review_markdown, encoding="utf-8")
    template_json_path.write_text(
        json.dumps(template_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    dev_items = sum(1 for entry in entries if entry.split == "dev")
    return PrepareReport(
        snapshot_id=active_manifest.snapshot_id,
        chunk_set_id=chunk_set_id,
        total_records=len(records),
        deduplicated_records=len(deduped),
        conflict_groups=len(conflict_groups),
        excluded_conflict_ids=len(excluded_conflict_ids),
        dev_items=dev_items,
        test_items=len(entries) - dev_items,
        distinct_gold_docs=len({entry.gold_doc_id for entry in entries}),
        review_sample=len(sample_ids),
        split_matches_abstention=compared,
        review_markdown_path=review_markdown_path,
        template_json_path=template_json_path,
        backup_paths=backup_paths,
    )


def _check_review_values(raw_items: Sequence[Any]) -> None:
    """Czytelny błąd dla literówki w `gold_review`, zanim zadziała schemat."""
    bad = [
        f"{item.get('question_id')}: {item.get('gold_review')!r}"
        for item in raw_items
        if isinstance(item, dict)
        and item.get("gold_review") is not None
        and item.get("gold_review") not in _GOLD_REVIEW_VALUES
    ]
    if bad:
        raise DatasetError(
            f"Niedozwolone wartości gold_review ({len(bad)}), dozwolone:"
            f" {', '.join(_GOLD_REVIEW_VALUES)}. Np. {'; '.join(bad[:5])}"
        )


def _parse_dataset(raw: Any, path: Path) -> RetrievalDatasetFile:
    try:
        return RetrievalDatasetFile.model_validate(raw)
    except ValidationError as exc:
        raise DatasetError(f"Nieprawidłowy schemat zestawu {path}: {exc}") from exc


def _normalized(text: str) -> str:
    return " ".join(text.split()).casefold()


def _copies_source(note: str, record: TechQARecord) -> bool:
    """Czy notatka zawiera dosłowny ciąg z pytania, odpowiedzi lub dokumentu."""
    normalized = _normalized(note)
    if len(normalized) < VERBATIM_NOTE_CHARS:
        return False
    sources = [
        _normalized(source)
        for source in (
            record.question,
            record.answer,
            *(context.text for context in record.contexts),
        )
    ]
    return any(
        normalized[start : start + VERBATIM_NOTE_CHARS] in source
        for start in range(len(normalized) - VERBATIM_NOTE_CHARS + 1)
        for source in sources
    )


def _validate_review(
    dataset: RetrievalDatasetFile,
    records_by_id: dict[str, TechQARecord],
    sample_ids: Sequence[str],
) -> None:
    """Komplet etykiet w próbce, brak etykiet poza nią i notatki bez treści TechQA."""
    items_by_id = {item.question_id: item for item in dataset.items}
    missing = [
        f"{number}. {question_id}"
        for number, question_id in enumerate(sample_ids, 1)
        if items_by_id[question_id].gold_review is None
    ]
    if missing:
        raise DatasetError(
            f"Brak etykiety gold_review dla {len(missing)} z {len(sample_ids)}"
            f" pozycji próbki: {', '.join(missing)}"
        )

    sampled = set(sample_ids)
    outside = sorted(
        item.question_id
        for item in dataset.items
        if item.question_id not in sampled
        and (item.gold_review is not None or item.reviewer_note or item.reviewed_at)
    )
    if outside:
        raise DatasetError(
            f"Etykiety lub notatki poza próbką przeglądu ({len(outside)}), np."
            f" {', '.join(outside[:5])}"
        )

    for question_id in sample_ids:
        item = items_by_id[question_id]
        if len(item.reviewer_note) > MAX_NOTE_CHARS:
            raise DatasetError(
                f"reviewer_note dla {question_id} przekracza {MAX_NOTE_CHARS} znaków"
            )
        if _copies_source(item.reviewer_note, records_by_id[question_id]):
            raise DatasetError(
                f"reviewer_note dla {question_id} cytuje treść TechQA (co najmniej"
                f" {VERBATIM_NOTE_CHARS} znaków). Napisz notatkę własnymi słowami."
            )
        if item.reviewed_at:
            try:
                date.fromisoformat(item.reviewed_at)
            except ValueError as exc:
                raise DatasetError(
                    f"reviewed_at dla {question_id} musi mieć format RRRR-MM-DD"
                ) from exc


def _has_decision(path: Path) -> bool:
    if not path.is_file():
        return False
    raw = _read_json(path, "zamrożonego zestawu")
    return isinstance(raw, dict) and raw.get("decision") is not None


def validate_and_freeze_retrieval_dataset(
    template_path: Path,
    target_path: Path,
    techqa_dir: Path,
    *,
    review_sample: int = DEFAULT_REVIEW_SAMPLE,
    abstention_dataset_path: Path = DEFAULT_ABSTENTION_DATASET_PATH,
    manifest: Manifest | None = None,
) -> FreezeSummary:
    """Waliduje uzupełniony szablon i zapisuje zamrożony zestaw bez treści TechQA."""
    if _has_decision(target_path):
        raise DatasetError(
            f"Plik {target_path} ma już zamrożoną decyzję (decision); ponowne"
            " zamrożenie zestawu by ją usunęło"
        )

    raw = _read_json(template_path, "szablonu")
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        raise DatasetError(
            f"Plik szablonu {template_path} musi być obiektem JSON z listą items"
        )
    _check_review_values(raw["items"])
    dataset = _parse_dataset(raw, template_path)

    active_manifest = manifest if manifest is not None else load_manifest()
    records = load_techqa_records(techqa_dir, manifest=active_manifest)
    records_by_id = _validate_dataset(dataset, records, active_manifest)
    compared = assert_split_matches_abstention(dataset, abstention_dataset_path)
    sample_ids = select_review_sample(
        dataset.items, size=review_sample, seed=dataset.review_sample_seed
    )
    _validate_review(dataset, records_by_id, sample_ids)

    frozen = dataset.model_copy(
        update={
            "excluded_conflict_ids": sorted(set(dataset.excluded_conflict_ids)),
            "items": sorted(dataset.items, key=lambda item: item.question_id),
            "decision": None,
        }
    )
    target_path.parent.mkdir(parents=True, exist_ok=True)
    # Stałe końce wierszy: hash pliku wchodzi do konfiguracji przebiegu ewaluacji.
    target_path.write_text(
        json.dumps(frozen.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    def _count(label: GoldReview) -> int:
        return sum(1 for item in frozen.items if item.gold_review == label)

    dev_items = sum(1 for item in frozen.items if item.split == "dev")
    return FreezeSummary(
        target_path=target_path,
        total_items=len(frozen.items),
        dev_items=dev_items,
        test_items=len(frozen.items) - dev_items,
        review_sample=len(sample_ids),
        valid_count=_count("valid"),
        invalid_count=_count("invalid"),
        unclear_count=_count("unclear"),
        split_matches_abstention=compared,
    )


def retrieval_dataset_sha256(raw: Mapping[str, Any]) -> str:
    """SHA-256 kanonicznego JSON-a zestawu bez pola `decision`.

    Zapis decyzji nie może zmienić hasha, bo przebieg testowy porównuje swój hash
    konfiguracji z hashem przebiegu dev sprzed zamrożenia. Końce wierszy, BOM
    i wcięcia pliku też nie mają znaczenia.
    """
    canonical = json.dumps(
        {key: value for key, value in raw.items() if key != "decision"},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _review_sample_counts(items: Sequence[RetrievalEntry]) -> ReviewSampleCounts:
    labels = [item.gold_review for item in items if item.gold_review is not None]
    return ReviewSampleCounts(
        n=len(labels),
        valid=labels.count("valid"),
        invalid=labels.count("invalid"),
        unclear=labels.count("unclear"),
    )


def load_retrieval_dataset_with_metadata(
    path: Path,
    techqa_dir: Path,
    *,
    split: Split,
    manifest: Manifest | None = None,
) -> LoadedRetrievalDataset:
    """Wczytuje zamrożony zestaw i zwraca pytania splitu bez pozycji `invalid`."""
    raw = _read_json(path, "zestawu")
    dataset = _parse_dataset(raw, path)
    active_manifest = manifest if manifest is not None else load_manifest()
    records = load_techqa_records(techqa_dir, manifest=active_manifest)
    records_by_id = _validate_dataset(dataset, records, active_manifest)

    scoped = [item for item in dataset.items if item.split == split]
    items = [
        RetrievalItem(
            question_id=item.question_id,
            split=item.split,
            gold_doc_id=item.gold_doc_id,
            gold_review=item.gold_review,
            question=records_by_id[item.question_id].question,
            answer=records_by_id[item.question_id].answer,
        )
        for item in scoped
        if item.gold_review != "invalid"
    ]
    metadata = RetrievalDatasetMetadata(
        schema_version=dataset.schema_version,
        snapshot_id=dataset.snapshot_id,
        train_json_sha256=dataset.train_json_sha256,
        split_seed=dataset.split_seed,
        dev_ratio=dataset.dev_ratio,
        excluded_conflict_ids=list(dataset.excluded_conflict_ids),
        review_sample_seed=dataset.review_sample_seed,
        split=split,
        total_items=len(scoped),
        invalid_count=len(scoped) - len(items),
        unclear_count=sum(1 for item in scoped if item.gold_review == "unclear"),
        active_count=len(items),
        review_sample=_review_sample_counts(dataset.items),
        duplicate_question_groups=len(find_duplicate_groups(records)),
        dataset_sha256=retrieval_dataset_sha256(raw),
        decision=dataset.decision,
    )
    return LoadedRetrievalDataset(metadata=metadata, items=items)


def parse_decision(raw: Mapping[str, Any] | None) -> RetrievalDecision | None:
    """`None` bez decyzji; `DatasetError`, gdy zapisana decyzja jest niepełna."""
    if raw is None:
        return None
    try:
        return RetrievalDecision.model_validate(raw)
    except ValidationError as exc:
        raise DatasetError(f"Nieprawidłowe pole decision w zestawie: {exc}") from exc


def select_candidate_method(hit_counts: Mapping[str, int]) -> CandidateMethod:
    """Kandydat o największej liczbie trafień (ta sama próba dla każdej metody).

    Remis rozstrzyga kolejność `CANDIDATE_METHODS`; pozostałe metody są pomijane.
    """
    missing = [method for method in CANDIDATE_METHODS if method not in hit_counts]
    if missing:
        raise DatasetError(f"Przebieg dev nie ma metod: {', '.join(missing)}")
    # `max` zwraca pierwszy z równych elementów.
    return max(CANDIDATE_METHODS, key=lambda method: hit_counts[method])


def apply_decision_rule(
    decision: RetrievalDecision, test_primary: Mapping[str, float]
) -> DecisionOutcome:
    """Reguła na teście; `test_primary` to `PRIMARY_METRIC` każdej metody.

    Domyślna metoda zmienia się na kandydata tylko wtedy, gdy kandydat to nie
    `bm25`, jest na teście ściśle lepszy od `bm25` i osiąga próg.
    """
    candidate = decision.candidate_method
    if candidate == BASELINE_METHOD:
        return DecisionOutcome(
            default_method=BASELINE_METHOD,
            candidate_confirmed=False,
            reason="Kandydatem z dev jest bm25, więc domyślna metoda się nie zmienia.",
        )
    value = test_primary[candidate]
    baseline = test_primary[BASELINE_METHOD]
    failures: list[str] = []
    if not value > baseline:
        failures.append(f"nie jest wyższy niż bm25 ({baseline:.4f})")
    if not value >= decision.threshold:
        failures.append(f"nie osiąga progu {decision.threshold:.4f}")
    summary = f"{PRIMARY_METRIC} kandydata {candidate} na teście ({value:.4f})"
    if failures:
        return DecisionOutcome(
            default_method=BASELINE_METHOD,
            candidate_confirmed=False,
            reason=f"{summary} {' i '.join(failures)}; zostaje bm25.",
        )
    return DecisionOutcome(
        default_method=candidate,
        candidate_confirmed=True,
        reason=(
            f"{summary} jest wyższy niż bm25 ({baseline:.4f}) i osiąga próg"
            f" {decision.threshold:.4f}."
        ),
    )


def freeze_retrieval_decision(
    dataset_path: Path,
    *,
    evidence: DevRunEvidence,
    threshold: float,
    now: datetime | None = None,
) -> RetrievalDecision:
    """Zapisuje `decision` w zamrożonym zestawie; nie wybiera progu i nie nadpisuje.

    Zmienia wyłącznie pole `decision`, więc `retrieval_dataset_sha256` zostaje.
    """
    if not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise DatasetError(
            f"Próg {PRIMARY_METRIC} musi być ułamkiem z przedziału [0, 1]"
        )
    raw = _read_json(dataset_path, "zamrożonego zestawu")
    dataset = _parse_dataset(raw, dataset_path)
    if dataset.decision is not None:
        raise DatasetError(
            f"Plik {dataset_path} ma już zamrożoną decyzję (decision); nie wolno jej"
            " zmieniać"
        )
    if evidence.split != "dev":
        raise DatasetError(
            f"Decyzję można zamrozić tylko na przebiegu dev, a {evidence.run_name}"
            f" dotyczy splitu {evidence.split}"
        )
    if evidence.dataset_sha256 != retrieval_dataset_sha256(raw):
        raise DatasetError(
            f"Przebieg {evidence.run_name} użył innej wersji zestawu niż {dataset_path}"
        )

    expected = {
        item.question_id: item.gold_doc_id
        for item in dataset.items
        if item.split == "dev" and item.gold_review != "invalid"
    }
    for method, hits in evidence.hits.items():
        if {key: gold for key, (gold, _) in hits.items()} != expected:
            raise DatasetError(
                f"Pytania metody {method} w przebiegu {evidence.run_name} nie"
                " odpowiadają aktywnym pytaniom dev zestawu"
            )

    candidate = select_candidate_method(
        {
            method: sum(hit for _, hit in hits.values())
            for method, hits in evidence.hits.items()
        }
    )
    moment = now if now is not None else datetime.now(UTC)
    decision = RetrievalDecision(
        candidate_method=candidate,
        threshold=threshold,
        config_sha256=evidence.config_sha256,
        dev_run=evidence.run_name,
        frozen_at=moment.isoformat(),
    )
    raw["decision"] = decision.model_dump(mode="json")
    dataset_path.write_text(
        json.dumps(raw, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return decision


def load_retrieval_dataset(
    path: Path,
    techqa_dir: Path,
    *,
    split: Split,
    manifest: Manifest | None = None,
) -> list[RetrievalItem]:
    """Wczytuje aktywne pytania splitu (bez `invalid`)."""
    return load_retrieval_dataset_with_metadata(
        path, techqa_dir, split=split, manifest=manifest
    ).items
