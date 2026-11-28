"""Zestawy ewaluacji audytu (dev i test): format, walidacja i zamrażanie."""

import hashlib
import json
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_core import ErrorDetails

from app.api.audits import CreateAuditRequest
from app.auditing.rules import aggregate_note_verdict
from app.auditing.schemas import ClaimVerdict, NoteVerdict
from app.evals.dataset import DatasetError, Split
from app.techqa.importer import Manifest, load_manifest

NOTE_VERDICTS: tuple[NoteVerdict, ...] = get_args(NoteVerdict)

# Struktura zestawu testowego: po tyle samo przypadków na każdą ocenę notatki.
TEST_ITEMS_PER_NOTE_VERDICT = 6
TEST_ITEMS_TOTAL = TEST_ITEMS_PER_NOTE_VERDICT * len(NOTE_VERDICTS)

# Pytania i dokumenty pilotażu (docs/pilotaz-audytu-techqa.md); test ich nie używa.
PILOT_QUESTION_IDS = frozenset({"TRAIN_Q000", "TRAIN_Q001", "TRAIN_Q012"})
PILOT_DOC_IDS = frozenset({"swg21996508", "swg21675316", "swg21648497"})

_FROZEN_CONFIG = ConfigDict(frozen=True, extra="forbid")


class AuditExpectedClaim(BaseModel):
    """Teza wzorcowa: dosłowny fragment notatki i oczekiwana ocena."""

    model_config = _FROZEN_CONFIG

    id: str = Field(min_length=1)
    excerpt: str = Field(min_length=1)
    expected_verdict: ClaimVerdict


class AuditEvalItem(BaseModel):
    """Jeden przypadek: sprawa, notatka, przypisane dokumenty i etykiety."""

    model_config = _FROZEN_CONFIG

    id: str = Field(min_length=1)
    source_question_id: str = Field(min_length=1)
    doc_ids: list[str] = Field(min_length=1)
    case_description: str
    resolution_note: str
    expected_note_verdict: NoteVerdict
    claims: list[AuditExpectedClaim] = Field(min_length=1)


class AuditDatasetFile(BaseModel):
    """Kontrakt plików `backend/evals/audit-<split>-dataset.json` i ich szkiców."""

    model_config = _FROZEN_CONFIG

    schema_version: Literal[1] = 1
    split: Split
    snapshot_id: str
    label_origin: str = Field(min_length=1)
    # `None` tylko w szkicu; datę ustawia zamrożenie po zgodzie właściciela.
    approved_at: str | None = None
    items: list[AuditEvalItem] = Field(min_length=1)


class LoadedAuditDataset(BaseModel):
    """Zamrożony zestaw wraz z hashem."""

    model_config = ConfigDict(frozen=True)

    dataset: AuditDatasetFile
    dataset_sha256: str


class AuditFreezeSummary(BaseModel):
    """Podsumowanie walidacji i zapisu zamrożonego zestawu."""

    model_config = ConfigDict(frozen=True)

    target_path: Path
    split: Split
    approved_at: str
    total_items: int
    total_claims: int
    note_verdict_counts: dict[NoteVerdict, int]
    claim_verdict_counts: dict[ClaimVerdict, int]
    dataset_sha256: str


def default_audit_dataset_path(split: Split) -> Path:
    return Path(f"evals/audit-{split}-dataset.json")


def audit_dataset_sha256(dataset: AuditDatasetFile) -> str:
    """SHA-256 kanonicznego JSON-a: BOM, wcięcia i końce wierszy nie mają znaczenia."""
    canonical = json.dumps(
        dataset.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _read_json(path: Path) -> Any:
    if not path.is_file():
        raise DatasetError(f"Brak pliku zestawu audytu {path}")
    try:
        # `utf-8-sig`: edytory Windows potrafią dopisać BOM przy ręcznej edycji.
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise DatasetError(f"Nieprawidłowy JSON zestawu {path}: {exc}") from exc


def _entry_at(entries: Any, index: int) -> tuple[Any, str | None]:
    """Element listy z surowego JSON-a i jego `id`, jeśli da się je odczytać."""
    entry = None
    if isinstance(entries, list) and index < len(entries):
        entry = entries[index]
    entry_id = entry.get("id") if isinstance(entry, dict) else None
    return entry, entry_id if isinstance(entry_id, str) and entry_id else None


def _schema_problem(raw: Any, error: ErrorDetails) -> str:
    """Opis błędu schematu dla osoby edytującej JSON: przypadek, teza i pole."""
    location = list(error["loc"])
    prefix: list[str] = []
    if len(location) > 1 and location[0] == "items" and isinstance(location[1], int):
        items = raw.get("items") if isinstance(raw, dict) else None
        item, item_id = _entry_at(items, location[1])
        prefix.append(item_id or f"przypadek nr {location[1] + 1} na liście items")
        location = location[2:]
        if len(location) > 1 and location[0] == "claims":
            index = location[1]
            if isinstance(index, int):
                claims = item.get("claims") if isinstance(item, dict) else None
                _, claim_id = _entry_at(claims, index)
                prefix.append(f"teza {claim_id or f'nr {index + 1}'}")
                location = location[2:]
    if location:
        prefix.append("pole " + ".".join(str(part) for part in location))

    kind = error["type"]
    if kind == "missing":
        message = "brak wymaganego pola"
    elif kind == "extra_forbidden":
        message = "nieznane pole; usuń je albo popraw nazwę"
    elif kind == "string_too_short":
        message = "pole jest puste"
    elif kind == "too_short":
        message = "lista nie może być pusta"
    elif kind == "literal_error":
        value = error["input"]
        found = "pole jest puste" if value == "" else f"niedozwolona wartość {value!r}"
        message = f"{found}; dozwolone: {error.get('ctx', {}).get('expected')}"
    else:
        message = error["msg"]
    return f"{', '.join(prefix)}: {message}" if prefix else message


def _parse(raw: Any, path: Path) -> AuditDatasetFile:
    try:
        return AuditDatasetFile.model_validate(raw)
    except ValidationError as exc:
        problems = [_schema_problem(raw, error) for error in exc.errors()]
        raise DatasetError(
            f"Nieprawidłowy schemat zestawu {path}:\n- " + "\n- ".join(problems)
        ) from exc


def read_audit_dataset(path: Path) -> AuditDatasetFile:
    """Wczytuje szkic albo zamrożony zestaw i sprawdza tylko schemat."""
    return _parse(_read_json(path), path)


def _duplicates(values: list[str]) -> list[str]:
    return sorted(value for value, count in Counter(values).items() if count > 1)


def _text_problems(item: AuditEvalItem) -> list[str]:
    """Teksty muszą przejść walidację API bez zmian (limity i przycinanie)."""
    try:
        request = CreateAuditRequest(
            case_description=item.case_description,
            resolution_note=item.resolution_note,
        )
    except ValidationError as exc:
        return [
            f"{item.id}: {'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        ]
    return [
        f"{item.id}: {name} ma białe znaki na początku lub końcu"
        for name in ("case_description", "resolution_note")
        if getattr(request, name) != getattr(item, name)
    ]


def _claim_problems(item: AuditEvalItem) -> list[str]:
    problems: list[str] = []
    spans: list[tuple[int, int, str]] = []
    for claim in item.claims:
        if claim.excerpt != claim.excerpt.strip():
            problems.append(
                f"{item.id}: excerpt tezy {claim.id} ma białe znaki na brzegach"
            )
            continue
        start = item.resolution_note.find(claim.excerpt)
        if start < 0:
            problems.append(
                f"{item.id}: excerpt tezy {claim.id} nie występuje w resolution_note"
            )
        elif item.resolution_note.find(claim.excerpt, start + 1) >= 0:
            problems.append(
                f"{item.id}: excerpt tezy {claim.id} występuje w notatce więcej niż"
                " raz, więc jego pozycja jest niejednoznaczna"
            )
        else:
            spans.append((start, start + len(claim.excerpt), claim.id))

    furthest_end, furthest_id = 0, ""
    for start, end, claim_id in sorted(spans):
        if start < furthest_end:
            problems.append(
                f"{item.id}: fragmenty tez {furthest_id} i {claim_id} nakładają się"
            )
        if end > furthest_end:
            furthest_end, furthest_id = end, claim_id
    return problems


def _shared_between_cases(pairs: Sequence[tuple[str, str]]) -> dict[str, list[str]]:
    """Z par `(wartość, id przypadku)`: wartości użyte w więcej niż jednym wpisie."""
    cases: dict[str, list[str]] = {}
    for value, item_id in pairs:
        cases.setdefault(value, []).append(item_id)
    return {value: ids for value, ids in sorted(cases.items()) if len(ids) > 1}


def _test_split_problems(items: Sequence[AuditEvalItem]) -> list[str]:
    """Uzgodniona struktura zestawu testowego (identyczne kopie sprawdza
    `validate_audit_documents`, bo wymaga to mapy dokumentów z bazy)."""
    problems: list[str] = []
    if len(items) != TEST_ITEMS_TOTAL:
        problems.append(
            f"Zestaw testowy musi mieć dokładnie {TEST_ITEMS_TOTAL} przypadki, a ma"
            f" {len(items)}"
        )
    for verdict in NOTE_VERDICTS:
        ids = [item.id for item in items if item.expected_note_verdict == verdict]
        if len(ids) != TEST_ITEMS_PER_NOTE_VERDICT:
            problems.append(
                f"Ocena notatki {verdict!r} wymaga dokładnie"
                f" {TEST_ITEMS_PER_NOTE_VERDICT} przypadków, a ma {len(ids)}:"
                f" {', '.join(ids) or 'brak'}"
            )

    questions: list[tuple[str, str]] = []
    documents: list[tuple[str, str]] = []
    for item in items:
        question_id = item.source_question_id.strip()
        questions.append((question_id, item.id))
        if question_id in PILOT_QUESTION_IDS:
            problems.append(
                f"{item.id}: source_question_id {question_id} należy do pilotażu"
            )
        if any(not doc_id.strip() for doc_id in item.doc_ids):
            problems.append(f"{item.id}: puste pole w doc_ids")
        # Powtórzenie w obrębie jednego przypadku zgłasza osobna kontrola.
        for doc_id in dict.fromkeys(value.strip() for value in item.doc_ids):
            if not doc_id:
                continue
            documents.append((doc_id, item.id))
            if doc_id in PILOT_DOC_IDS:
                problems.append(f"{item.id}: dokument {doc_id} należy do pilotażu")
    for label, pairs in (
        ("source_question_id", questions),
        ("dokument", documents),
    ):
        problems.extend(
            f"{', '.join(ids)}: ten sam {label} {value}; każdy przypadek wymaga innego"
            for value, ids in _shared_between_cases(pairs).items()
        )
    return problems


def validate_audit_dataset(
    dataset: AuditDatasetFile, *, manifest: Manifest | None = None
) -> None:
    """Kontrola struktury (bez bazy). Błąd wymienia wszystkie znalezione problemy."""
    active_manifest = manifest if manifest is not None else load_manifest()
    problems: list[str] = []
    if dataset.snapshot_id != active_manifest.snapshot_id:
        problems.append(
            f"snapshot_id w zestawie ({dataset.snapshot_id!r}) różni się od manifestu"
            f" ({active_manifest.snapshot_id!r})"
        )
    for label, ids in (
        ("przypadków", [item.id for item in dataset.items]),
        ("tez", [claim.id for item in dataset.items for claim in item.claims]),
    ):
        if repeated := _duplicates(ids):
            problems.append(f"Powtórzone ID {label}: {', '.join(repeated)}")

    for item in dataset.items:
        if repeated := _duplicates(item.doc_ids):
            problems.append(f"{item.id}: powtórzone doc_ids: {', '.join(repeated)}")
        problems.extend(_text_problems(item))
        problems.extend(_claim_problems(item))
        aggregated = aggregate_note_verdict(
            [claim.expected_verdict for claim in item.claims]
        )
        if item.expected_note_verdict != aggregated:
            problems.append(
                f"{item.id}: expected_note_verdict={item.expected_note_verdict!r}, a z"
                f" ocen tez wynika {aggregated!r}"
            )
    if dataset.split == "test":
        problems.extend(_test_split_problems(dataset.items))
    if problems:
        raise DatasetError("Błędy zestawu audytu:\n- " + "\n- ".join(problems))


def _test_copy_problems(
    dataset: AuditDatasetFile, canonical_doc_map: Mapping[str, str]
) -> list[str]:
    """Identyczna kopia to ten sam dokument: pod innym `doc_id` też jest zakazana."""
    pilot = {canonical_doc_map.get(doc_id, doc_id) for doc_id in PILOT_DOC_IDS}
    problems: list[str] = []
    uses: dict[str, dict[str, str]] = {}  # kanoniczny -> {id przypadku: doc_id}
    for item in dataset.items:
        for doc_id in item.doc_ids:
            canonical = canonical_doc_map.get(doc_id, doc_id)
            if canonical in pilot and doc_id not in PILOT_DOC_IDS:
                problems.append(
                    f"{item.id}: dokument {doc_id} to identyczna kopia dokumentu"
                    " pilotażu"
                )
            uses.setdefault(canonical, {}).setdefault(item.id, doc_id)
    for cases in uses.values():
        # Ten sam `doc_id` w dwóch przypadkach zgłasza już kontrola struktury.
        if len(cases) > 1 and len(set(cases.values())) > 1:
            listed = ", ".join(
                f"{item_id} ({doc_id})" for item_id, doc_id in cases.items()
            )
            problems.append(f"{listed}: identyczne kopie tego samego dokumentu")
    return problems


def validate_audit_documents(
    dataset: AuditDatasetFile,
    known_doc_ids: Collection[str],
    *,
    canonical_doc_map: Mapping[str, str] | None = None,
) -> None:
    """Sprawdza, że przypisane dokumenty są w korpusie migawki zestawu.

    Zestaw testowy wymaga też `canonical_doc_map` (`doc_id` -> dokument kanoniczny),
    żeby wykryć identyczne kopie dokumentów.
    """
    known = set(known_doc_ids)
    if not known:
        raise DatasetError(
            f"Brak dokumentów migawki {dataset.snapshot_id} w bazie; uruchom"
            " import-techqa"
        )
    missing = [
        f"{item.id}: {doc_id}"
        for item in dataset.items
        for doc_id in item.doc_ids
        if doc_id not in known
    ]
    if missing:
        raise DatasetError(f"Dokumentów nie ma w korpusie: {'; '.join(missing)}")
    if dataset.split != "test":
        return
    if canonical_doc_map is None:
        raise DatasetError(
            "Zestaw testowy wymaga mapy dokumentów kanonicznych do wykrycia kopii"
        )
    if problems := _test_copy_problems(dataset, canonical_doc_map):
        raise DatasetError("Błędy zestawu audytu:\n- " + "\n- ".join(problems))


def _check_date(value: str) -> None:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise DatasetError("approved_at musi mieć format RRRR-MM-DD") from exc
    if parsed.isoformat() != value:
        raise DatasetError("approved_at musi mieć format RRRR-MM-DD")


def freeze_audit_dataset(
    draft_path: Path,
    target_path: Path | None = None,
    *,
    approved_at: str,
    known_doc_ids: Collection[str],
    canonical_doc_map: Mapping[str, str] | None = None,
    manifest: Manifest | None = None,
) -> AuditFreezeSummary:
    """Waliduje plik roboczy i zapisuje zamrożony zestaw; nigdy nie nadpisuje.

    `approved_at` podaje operator po zgodzie na etykiety. Poza tym polem treść
    pliku roboczego się nie zmienia.
    """
    _check_date(approved_at)
    draft = read_audit_dataset(draft_path)
    if draft.approved_at is not None and draft.approved_at != approved_at:
        raise DatasetError(
            f"Plik roboczy ma approved_at={draft.approved_at!r}, a podano"
            f" {approved_at!r}"
        )
    frozen = draft.model_copy(update={"approved_at": approved_at})
    validate_audit_dataset(frozen, manifest=manifest)
    validate_audit_documents(frozen, known_doc_ids, canonical_doc_map=canonical_doc_map)

    target = (
        target_path
        if target_path is not None
        else default_audit_dataset_path(frozen.split)
    )
    content = (
        json.dumps(frozen.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
    except FileExistsError as exc:
        raise DatasetError(
            f"Zamrożony zestaw {target} już istnieje; nie wolno go nadpisać"
        ) from exc

    note_counts = Counter(item.expected_note_verdict for item in frozen.items)
    claim_counts = Counter(
        claim.expected_verdict for item in frozen.items for claim in item.claims
    )
    return AuditFreezeSummary(
        target_path=target,
        split=frozen.split,
        approved_at=approved_at,
        total_items=len(frozen.items),
        total_claims=claim_counts.total(),
        note_verdict_counts={
            verdict: note_counts[verdict] for verdict in NOTE_VERDICTS
        },
        claim_verdict_counts={
            verdict: claim_counts[verdict] for verdict in get_args(ClaimVerdict)
        },
        dataset_sha256=audit_dataset_sha256(frozen),
    )


def load_audit_dataset(
    path: Path, *, split: Split, manifest: Manifest | None = None
) -> LoadedAuditDataset:
    """Wczytuje zamrożony zestaw oczekiwanego podziału i waliduje strukturę."""
    dataset = read_audit_dataset(path)
    if dataset.split != split:
        raise DatasetError(
            f"Zestaw {path} dotyczy splitu {dataset.split}, a nie {split}"
        )
    if dataset.approved_at is None:
        raise DatasetError(f"Zestaw {path} nie jest zamrożony: brak approved_at")
    _check_date(dataset.approved_at)
    validate_audit_dataset(dataset, manifest=manifest)
    return LoadedAuditDataset(
        dataset=dataset, dataset_sha256=audit_dataset_sha256(dataset)
    )
