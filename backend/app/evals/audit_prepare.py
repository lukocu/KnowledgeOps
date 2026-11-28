"""Kandydaci i pusty szablon zestawu testowego audytu.

Bez modelu, grafu audytu i wyszukiwania. Przygotowanie niczego nie ocenia: sprawy,
tezy i etykiety wpisuje wyłącznie człowiek. Wyniki zawierają treść TechQA, więc
należą tylko do `data/evals/`. Nie mają znaczników czasu: ten sam seed i te same
dane dają identyczne pliki.
"""

import json
import random
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import psycopg
from pydantic import BaseModel, ConfigDict

from app.api.audits import MAX_CASE_TEXT_LENGTH
from app.evals.audit_dataset import (
    PILOT_DOC_IDS,
    PILOT_QUESTION_IDS,
    TEST_ITEMS_PER_NOTE_VERDICT,
    TEST_ITEMS_TOTAL,
)
from app.evals.dataset import (
    DatasetError,
    TechQARecord,
    deduplicate_and_filter,
    load_techqa_records,
)
from app.evals.prepare import fetch_document_metadata
from app.evals.retrieval_dataset import backup_file, wrapped_block
from app.settings import Settings
from app.techqa.importer import Manifest, load_manifest

CANDIDATES_MARKDOWN_FILENAME = "audit-test-candidates.md"
TEMPLATE_JSON_FILENAME = "audit-test-template.json"
INSTRUCTIONS_MARKDOWN_FILENAME = "audit-test-instructions.md"

DEFAULT_AUDIT_TEST_SEED = 20261128
DEFAULT_AUDIT_TEST_CANDIDATES = 60

_DOCUMENT_TEXTS_SQL = (
    "SELECT doc_id, text FROM documents WHERE snapshot_id = %s AND doc_id = ANY(%s)"
)


class AuditCandidate(BaseModel):
    """Pytanie i jego dokument, z którego człowiek może zbudować sprawę testową."""

    model_config = ConfigDict(frozen=True)

    question_id: str
    doc_id: str  # kanoniczny: tylko taki dokument ma fragmenty w bazie
    question: str
    answer: str


class AuditPrepareReport(BaseModel):
    """Podsumowanie przygotowania kandydatów."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str
    seed: int
    total_records: int
    deduplicated_records: int
    eligible_records: int
    eligible_documents: int
    candidates: int
    candidates_path: Path
    template_path: Path
    instructions_path: Path
    backup_paths: list[Path]


def eligible_records_by_document(
    records: Sequence[TechQARecord], canonical_doc_map: Mapping[str, str]
) -> dict[str, list[TechQARecord]]:
    """Dokument kanoniczny -> pytania z odpowiedzią spoza pilotażu.

    Najpierw deduplikacja całego `train.json`, potem filtry. Pytanie pilotażu jest
    wykluczone po ID i po treści (deduplikacja mogła zostawić je pod innym ID),
    a dokument pilotażu razem z identycznymi kopiami.
    """
    deduplicated, _ = deduplicate_and_filter(list(records))
    pilot_questions = {
        record.normalized_question
        for record in records
        if record.id in PILOT_QUESTION_IDS
    }
    pilot_documents = {
        canonical_doc_map.get(doc_id, doc_id) for doc_id in PILOT_DOC_IDS
    }

    grouped: dict[str, list[TechQARecord]] = {}
    for record in deduplicated:
        if record.is_impossible:
            continue
        if (
            record.id in PILOT_QUESTION_IDS
            or record.normalized_question in pilot_questions
        ):
            continue
        doc_id = record.primary_doc_id
        if doc_id is None or len(set(record.doc_ids)) != 1:
            raise DatasetError(
                f"Pytanie {record.id} nie ma dokładnie jednego dokumentu w contexts"
            )
        if doc_id not in canonical_doc_map:
            raise DatasetError(
                f"Dokumentu {doc_id} ({record.id}) nie ma w bazie; uruchom"
                " import-techqa"
            )
        canonical = canonical_doc_map[doc_id]
        if canonical in pilot_documents:
            continue
        grouped.setdefault(canonical, []).append(record)
    return grouped


def select_audit_candidates(
    grouped: Mapping[str, Sequence[TechQARecord]], *, size: int, seed: int
) -> list[AuditCandidate]:
    """Losuje `size` dokumentów i po jednym pytaniu; kolejność wejścia nie gra roli."""
    if size < 1:
        raise ValueError("Liczba kandydatów musi być dodatnia")
    if size > len(grouped):
        raise DatasetError(
            f"Za mało dokumentów na {size} kandydatów: dostępnych jest {len(grouped)}"
        )
    rng = random.Random(f"{seed}:audit-test-candidates")
    candidates: list[AuditCandidate] = []
    for doc_id in rng.sample(sorted(grouped), size):
        record = rng.choice(sorted(grouped[doc_id], key=lambda entry: entry.id))
        candidates.append(
            AuditCandidate(
                question_id=record.id,
                doc_id=doc_id,
                question=record.question,
                answer=record.answer,
            )
        )
    return candidates


def _empty_template(snapshot_id: str) -> dict[str, Any]:
    """Tylko pola schematu zestawu: wypełniony szablon zamraża się bez przeróbek."""
    return {
        "schema_version": 1,
        "split": "test",
        "snapshot_id": snapshot_id,
        "label_origin": "",
        "approved_at": None,
        "items": [
            {
                "id": f"T{number:02d}",
                "source_question_id": "",
                "doc_ids": [""],
                "case_description": "",
                "resolution_note": "",
                "expected_note_verdict": "",
                "claims": [
                    {"id": f"T{number:02d}-C1", "excerpt": "", "expected_verdict": ""}
                ],
            }
            for number in range(1, TEST_ITEMS_TOTAL + 1)
        ],
    }


def _render_instructions() -> str:
    max_claims = Settings.model_fields["audit_max_claims"].default
    lines = [
        "# Jak oznaczyć zestaw testowy audytu",
        "",
        f"Przygotuj {TEST_ITEMS_TOTAL} nowe sprawy, po"
        f" {TEST_ITEMS_PER_NOTE_VERDICT} na każdą ocenę notatki. Sprawy, tezy i"
        " etykiety piszesz samodzielnie: bez pomocy modelu i bez oglądania wyników"
        " audytu dla tych spraw. Zrób to przed obejrzeniem wyników dev.",
        "",
        "## Pliki",
        "",
        f"- `{CANDIDATES_MARKDOWN_FILENAME}`: kandydaci (pytanie, jego identyfikator,"
        " `doc_id`, odpowiedź referencyjna TechQA i cała treść dokumentu). To"
        " materiał do czytania. Nie musisz brać kandydatów po kolei ani wszystkich.",
        f"- `{TEMPLATE_JSON_FILENAME}`: tylko ten plik wypełniasz. Zawiera treść,"
        " która po zamrożeniu trafi do repozytorium.",
        "",
        "Nie wklejaj fragmentów dokumentów ani pytań TechQA do szablonu. Opis"
        " sprawy, notatkę i `label_origin` napisz własnymi słowami.",
        "",
        "## Zasady oceny",
        "",
        "Każdą tezę oceniasz **tylko względem dokumentu przypisanego do sprawy**."
        " Inne dokumenty korpusu i własna wiedza nie są dowodem.",
        "",
        "Ocena tezy (`expected_verdict`):",
        "",
        "- `supported`: dokument zawiera dowód na tezę,",
        "- `contradicted`: teza jest sprzeczna z dokumentem w tym samym zakresie"
        " (ten sam produkt, wersja, platforma i warunki),",
        "- `insufficient`: dokument nie daje wystarczającego dowodu do oceny tezy."
        " Brak dowodu nie jest sprzecznością i nie znaczy, że informacji nie ma w"
        " całym TechQA.",
        "",
        "Ocena notatki (`expected_note_verdict`) wynika z ocen jej tez. Zastosuj"
        " pierwszą pasującą regułę, bo inną wartość walidacja odrzuci:",
        "",
        "1. co najmniej jedna teza `contradicted`: `contradiction`,",
        "2. wszystkie tezy `supported`: `full`,",
        "3. co najmniej jedna teza `supported` (pozostałe `insufficient`): `partial`,",
        "4. w pozostałych przypadkach: `insufficient`.",
        "",
        "## Pola szablonu",
        "",
        "- `label_origin`: jedno zdanie o pochodzeniu etykiet (kto je utworzył i że"
        " ręcznie).",
        "- `schema_version`, `split`, `snapshot_id`: nie zmieniaj.",
        "- `approved_at`: zostaw `null`; datę ustawi polecenie zamrażające.",
        "- `id` przypadku (`T01`, `T02`, ...): zostaw. Numer nie narzuca kategorii.",
        "- `source_question_id`: identyfikator pytania z arkusza.",
        "- `doc_ids`: `doc_id` z tego samego kandydata, bez `.txt`.",
        "- `case_description`: opis sprawy.",
        "- `resolution_note`: notatka o rozwiązaniu, którą oceni audyt.",
        "- `expected_note_verdict`: `full`, `partial`, `contradiction` albo"
        " `insufficient`.",
        "- `claims`: tezy notatki, co najmniej jedna. Każda ma `id`, `excerpt` i"
        " `expected_verdict` (`supported`, `contradicted` albo `insufficient`).",
        "",
        "Kolejną tezę dodajesz jako następny obiekt w `claims`, po przecinku, z"
        " nowym `id` (w przypadku `T01` będzie to `T01-C2`). Identyfikatory"
        " przypadków i tez nie mogą się powtarzać w całym pliku.",
        "",
        "## Teksty",
        "",
        "- `case_description` i `resolution_note` pisz po angielsku (analiza w MVP"
        " działa po angielsku).",
        "- Opis sprawy nie może podpowiadać oczekiwanej oceny.",
        f"- Każdy z tych dwóch tekstów ma od 1 do {MAX_CASE_TEXT_LENGTH} znaków, bez"
        " spacji i nowych linii na początku i końcu.",
        f"- Audyt wyodrębnia z notatki najwyżej {max_claims} tez.",
        "",
        "`excerpt` to fragment `resolution_note`, nie dokumentu:",
        "",
        "- przepisany znak w znak (wielkość liter, interpunkcja, odstępy), bez"
        " białych znaków na brzegach,",
        "- występuje w notatce dokładnie raz (jeśli się powtarza, wydłuż go),",
        "- nie nakłada się na `excerpt` innej tezy tej samej notatki.",
        "",
        "## Struktura zestawu",
        "",
        f"- dokładnie {TEST_ITEMS_TOTAL} przypadki,",
        f"- po {TEST_ITEMS_PER_NOTE_VERDICT} przypadków z oceną notatki `full`,"
        " `partial`, `contradiction` i `insufficient`,",
        "- każdy przypadek ma inne `source_question_id` i inny dokument (identyczne"
        " kopie to ten sam dokument),",
        "- bez pytań i dokumentów pilotażu: "
        + ", ".join(f"`{value}`" for value in sorted(PILOT_QUESTION_IDS))
        + ", "
        + ", ".join(f"`{value}`" for value in sorted(PILOT_DOC_IDS))
        + " (także ich identycznych kopii).",
        "",
        "## Edycja JSON",
        "",
        'Cudzysłów wewnątrz tekstu zapisz jako `\\"`, ukośnik wsteczny jako `\\\\`,'
        " a nową linię jako `\\n`. Nie dodawaj komentarzy ani przecinka po ostatnim"
        " elemencie. Zapisz plik w UTF-8.",
        "",
        "## Sprawdzenie i zamrożenie",
        "",
        "Gdy wszystkie sprawy są gotowe, uruchom w katalogu głównym repozytorium"
        " (PowerShell; baza musi działać: `docker compose up -d db`). Zamiast"
        " `RRRR-MM-DD` wpisz datę, z którą zatwierdzasz etykiety:",
        "",
        "```powershell",
        "docker compose build backend",
        "docker compose run --rm"
        ' -v "${PWD}/data/evals:/data/evals"'
        ' -v "${PWD}/backend/evals:/app/evals"'
        " backend python -m app.cli eval-freeze-audit-dataset"
        f" --input /data/evals/{TEMPLATE_JSON_FILENAME} --approved-at RRRR-MM-DD",
        "```",
        "",
        "To polecenie jest też walidatorem. Przy błędzie niczego nie zapisuje i podaje"
        " przypadek do poprawienia, więc możesz je uruchamiać wielokrotnie."
        " Sprawdza etapami (format pól, potem reguły zestawu, na końcu dokumenty),"
        " więc po poprawkach mogą pojawić się następne błędy. Nie ocenia, czy"
        " etykiety są trafne, ani języka tekstów.",
        "",
        "**Udane uruchomienie od razu zamraża zestaw** w"
        " `backend/evals/audit-test-dataset.json` i tego pliku nie nadpisze."
        " Sprawdź więc wszystkie etykiety, zanim poprawisz ostatni błąd.",
        "",
    ]
    return "\n".join(lines)


def _render_candidates_markdown(
    *,
    snapshot_id: str,
    seed: int,
    candidates: Sequence[AuditCandidate],
    titles: Mapping[str, str],
    texts: Mapping[str, str],
) -> str:
    total = len(candidates)
    lines = [
        "# Kandydaci do zestawu testowego audytu",
        "",
        f"- Migawka: `{snapshot_id}`",
        f"- Liczba kandydatów: {total} (seed {seed}), każdy z innym dokumentem",
        f"- Zasady oceny i pola szablonu: `{INSTRUCTIONS_MARKDOWN_FILENAME}`",
        "",
        "Treść dokumentu to tekst z bazy (po normalizacji importu), z zawiniętymi"
        " długimi wierszami. Surowy plik: `data/raw/techqa/corpus/<doc_id>.txt`."
        " Odpowiedź referencyjna pochodzi z TechQA i jest tylko pomocą w czytaniu,"
        " nie etykietą.",
        "",
    ]
    for number, candidate in enumerate(candidates, 1):
        lines.extend(
            [
                f"## {number}/{total}: {candidate.question_id}",
                "",
                f"- `source_question_id`: `{candidate.question_id}`",
                f"- `doc_ids`: `{candidate.doc_id}`",
            ]
        )
        for heading, content in (
            ("Pytanie", candidate.question),
            ("Odpowiedź referencyjna", candidate.answer),
            ("Tytuł dokumentu", titles[candidate.doc_id]),
            ("Treść dokumentu", texts[candidate.doc_id]),
        ):
            lines.extend(["", f"**{heading}:**", ""])
            lines.extend(wrapped_block(content))
        lines.append("")
    return "\n".join(lines)


def prepare_audit_test_candidates(
    conn: psycopg.Connection,
    *,
    techqa_dir: Path,
    out_dir: Path,
    size: int = DEFAULT_AUDIT_TEST_CANDIDATES,
    seed: int = DEFAULT_AUDIT_TEST_SEED,
    manifest: Manifest | None = None,
    overwrite: bool = False,
) -> AuditPrepareReport:
    """Zapisuje arkusz kandydatów, instrukcję i pusty szablon zestawu testowego.

    Pliku różniącego się od tego, co by powstało (np. wypełnionego szablonu), nie
    nadpisuje. Z `overwrite=True` najpierw robi jego kopię zapasową.
    """
    active_manifest = manifest if manifest is not None else load_manifest()
    snapshot_id = active_manifest.snapshot_id
    records = load_techqa_records(techqa_dir, manifest=active_manifest)
    deduplicated, _ = deduplicate_and_filter(records)
    canonical_doc_map, titles = fetch_document_metadata(conn, snapshot_id)
    grouped = eligible_records_by_document(records, canonical_doc_map)

    rows = conn.execute(_DOCUMENT_TEXTS_SQL, (snapshot_id, sorted(grouped))).fetchall()
    # Dokument bez treści nie ma fragmentów, więc audyt nie miałby czego przeszukać.
    texts = {str(doc_id): str(text) for doc_id, text in rows if str(text).strip()}
    grouped = {doc_id: group for doc_id, group in grouped.items() if doc_id in texts}
    candidates = select_audit_candidates(grouped, size=size, seed=seed)

    candidates_path = out_dir / CANDIDATES_MARKDOWN_FILENAME
    template_path = out_dir / TEMPLATE_JSON_FILENAME
    instructions_path = out_dir / INSTRUCTIONS_MARKDOWN_FILENAME
    template_json = json.dumps(
        _empty_template(snapshot_id), indent=2, ensure_ascii=False
    )
    contents = {
        candidates_path: _render_candidates_markdown(
            snapshot_id=snapshot_id,
            seed=seed,
            candidates=candidates,
            titles=titles,
            texts=texts,
        ),
        instructions_path: _render_instructions(),
        template_path: template_json + "\n",
    }
    # Bajty, a nie tekst: na Windows tryb tekstowy zmieniłby końce wierszy.
    encoded = {path: content.encode("utf-8") for path, content in contents.items()}
    changed = [
        path
        for path, content in encoded.items()
        if path.exists() and path.read_bytes() != content
    ]
    if changed and not overwrite:
        raise FileExistsError(
            "Pliki różnią się od nowo przygotowanych:"
            f" {', '.join(str(path) for path in changed)}. Szablon może być już"
            " wypełniony. Użyj flagi --force (overwrite=True), aby je zastąpić;"
            " wcześniej powstaną kopie zapasowe."
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    backup_paths = [backup_file(path) for path in changed]
    for path, content in encoded.items():
        path.write_bytes(content)

    return AuditPrepareReport(
        snapshot_id=snapshot_id,
        seed=seed,
        total_records=len(records),
        deduplicated_records=len(deduplicated),
        eligible_records=sum(len(group) for group in grouped.values()),
        eligible_documents=len(grouped),
        candidates=len(candidates),
        candidates_path=candidates_path,
        template_path=template_path,
        instructions_path=instructions_path,
        backup_paths=backup_paths,
    )
