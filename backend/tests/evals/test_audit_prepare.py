"""Przygotowanie kandydatów zestawu testowego audytu (dane wymyślone)."""

import hashlib
import json
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest

from app import cli
from app.evals.audit_dataset import (
    PILOT_DOC_IDS,
    PILOT_QUESTION_IDS,
    freeze_audit_dataset,
    load_audit_dataset,
)
from app.evals.audit_prepare import (
    CANDIDATES_MARKDOWN_FILENAME,
    INSTRUCTIONS_MARKDOWN_FILENAME,
    TEMPLATE_JSON_FILENAME,
    AuditPrepareReport,
    eligible_records_by_document,
    prepare_audit_test_candidates,
    select_audit_candidates,
)
from app.evals.dataset import DatasetError, TechQARecord
from app.techqa.importer import Manifest

_FILENAMES = (
    CANDIDATES_MARKDOWN_FILENAME,
    INSTRUCTIONS_MARKDOWN_FILENAME,
    TEMPLATE_JSON_FILENAME,
)
_PILOT_DOC = "swg21996508"


def _record(
    record_id: str,
    doc_id: str,
    *,
    question: str | None = None,
    impossible: bool = False,
) -> dict[str, Any]:
    return {
        "id": record_id,
        "question": question or f"Invented question {record_id}?",
        "answer": "-" if impossible else f"Invented answer {record_id}",
        "is_impossible": impossible,
        "contexts": [] if impossible else [{"filename": f"{doc_id}.txt"}],
    }


def _records() -> list[dict[str, Any]]:
    return [
        *[_record(f"Q{n:02d}", f"doc-{n:02d}") for n in range(30)],
        # Drugie pytanie do dokumentu i pytanie do jego identycznej kopii.
        _record("Q30", "doc-00"),
        _record("Q31", "doc-00-copy"),
        # Pilotaż: pytanie z nowym dokumentem, dokument pilotażu i jego kopia.
        *[
            _record(question_id, f"doc-pilot-q-{index}")
            for index, question_id in enumerate(sorted(PILOT_QUESTION_IDS))
        ],
        *[
            _record(f"P-DOC-{index}", doc_id)
            for index, doc_id in enumerate(sorted(PILOT_DOC_IDS))
        ],
        _record("P-COPY", "pilot-copy"),
        # Bez odpowiedzi i konflikt etykiet identycznego pytania.
        _record("U01", "", impossible=True),
        _record("K01", "doc-conflict", question="Conflicting invented question?"),
        _record("K02", "", question="Conflicting invented question?", impossible=True),
        _record("E01", "doc-empty"),
    ]


def _canonical_map() -> dict[str, str]:
    doc_ids = [
        context["filename"].removesuffix(".txt")
        for record in _records()
        for context in record["contexts"]
    ]
    mapping = {doc_id: doc_id for doc_id in doc_ids}
    return mapping | {"doc-00-copy": "doc-00", "pilot-copy": _PILOT_DOC}


class _Cursor:
    def __init__(self, rows: list[tuple[str, ...]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[tuple[str, ...]]:
        return self._rows


class _FakeConn:
    """Tylko dwa zapytania o dokumenty; inne (np. wyszukiwanie) kończą test."""

    def __init__(self, *, reverse: bool = False) -> None:
        self._reverse = reverse

    def execute(self, query: str, params: tuple[Any, ...]) -> _Cursor:
        assert "FROM documents" in query
        mapping = _canonical_map()
        if "canonical_doc_id" in query:
            rows: list[tuple[str, ...]] = [
                (doc_id, canonical, f"Invented title {doc_id}")
                for doc_id, canonical in mapping.items()
            ]
        else:
            rows = [
                (doc_id, "" if doc_id == "doc-empty" else f"Invented body {doc_id}")
                for doc_id in params[1]
            ]
        return _Cursor(sorted(rows, reverse=self._reverse))


def _techqa(tmp_path: Path) -> tuple[Path, Manifest]:
    techqa_dir = tmp_path / "techqa"
    techqa_dir.mkdir(exist_ok=True)
    raw = json.dumps(_records()).encode("utf-8")
    (techqa_dir / "train.json").write_bytes(raw)
    manifest = Manifest(
        source="test/invented",
        revision="deadbeef",
        files={"train.json": hashlib.sha256(raw).hexdigest()},
        expected_documents=len(_canonical_map()),
    )
    return techqa_dir, manifest


def _prepare(
    tmp_path: Path, out_name: str = "out", *, reverse: bool = False, **kwargs: Any
) -> AuditPrepareReport:
    techqa_dir, manifest = _techqa(tmp_path)
    return prepare_audit_test_candidates(
        cast(psycopg.Connection, _FakeConn(reverse=reverse)),
        techqa_dir=techqa_dir,
        out_dir=tmp_path / out_name,
        manifest=manifest,
        **{"size": 25} | kwargs,
    )


def _contents(directory: Path) -> dict[str, bytes]:
    return {name: (directory / name).read_bytes() for name in _FILENAMES}


def _parsed_records() -> list[TechQARecord]:
    return [TechQARecord.model_validate(record) for record in _records()]


def test_pilot_unanswerable_and_conflicting_records_are_excluded() -> None:
    grouped = eligible_records_by_document(_parsed_records(), _canonical_map())

    assert set(grouped) == {f"doc-{n:02d}" for n in range(30)} | {"doc-empty"}
    assert [record.id for record in grouped["doc-00"]] == ["Q00", "Q30", "Q31"]


def test_pilot_question_is_excluded_also_under_another_id() -> None:
    records = [
        TechQARecord.model_validate(_record(record_id, doc_id, question="Same?"))
        for record_id, doc_id in (("A-FIRST", "doc-01"), ("TRAIN_Q000", "doc-02"))
    ]

    assert eligible_records_by_document(records, _canonical_map()) == {}


def test_document_missing_in_database_is_reported() -> None:
    record = TechQARecord.model_validate(_record("Q99", "doc-unknown"))

    with pytest.raises(DatasetError, match="import-techqa"):
        eligible_records_by_document([record], _canonical_map())


def test_selection_is_repeatable_and_independent_of_input_order() -> None:
    grouped = eligible_records_by_document(_parsed_records(), _canonical_map())
    reordered = {
        doc_id: list(reversed(group)) for doc_id, group in reversed(grouped.items())
    }

    first = select_audit_candidates(grouped, size=20, seed=7)

    assert select_audit_candidates(reordered, size=20, seed=7) == first
    assert select_audit_candidates(grouped, size=20, seed=8) != first
    assert len({candidate.doc_id for candidate in first}) == 20


def test_too_few_documents_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="Za mało dokumentów"):
        _prepare(tmp_path, size=31)

    assert not (tmp_path / "out").exists()


def test_two_preparations_give_identical_files(tmp_path: Path) -> None:
    report = _prepare(tmp_path, "first")
    _prepare(tmp_path, "second", reverse=True)

    first = _contents(tmp_path / "first")
    assert first == _contents(tmp_path / "second")
    assert all(b"\r" not in content for content in first.values())
    assert report.candidates == 25
    # Dokument bez treści nie może być kandydatem.
    assert report.eligible_documents == 30
    sheet = first[CANDIDATES_MARKDOWN_FILENAME].decode("utf-8")
    assert sheet.count("- `source_question_id`:") == 25
    assert "Invented body doc-" in sheet
    assert "doc-empty" not in sheet
    assert "pilot" not in sheet


def test_empty_template_cannot_be_frozen_and_names_cases(tmp_path: Path) -> None:
    report = _prepare(tmp_path)
    template = json.loads(report.template_path.read_text(encoding="utf-8"))
    target = tmp_path / "frozen.json"

    assert len(template["items"]) == 24
    assert all(item["expected_note_verdict"] == "" for item in template["items"])
    with pytest.raises(DatasetError) as error:
        freeze_audit_dataset(
            report.template_path, target, approved_at="2026-01-02", known_doc_ids=[]
        )

    message = str(error.value)
    assert "T01, pole expected_note_verdict: pole jest puste; dozwolone" in message
    assert "T24, teza T24-C1, pole excerpt: pole jest puste" in message
    assert "pole label_origin: pole jest puste" in message
    assert not target.exists()


def test_filled_template_freezes_without_restructuring(tmp_path: Path) -> None:
    report = _prepare(tmp_path)
    template = json.loads(report.template_path.read_text(encoding="utf-8"))
    template["label_origin"] = "invented labels"
    verdicts = [
        ("full", "supported"),
        ("partial", None),
        ("contradiction", "contradicted"),
        ("insufficient", "insufficient"),
    ]
    for index, item in enumerate(template["items"]):
        note_verdict, claim_verdict = verdicts[index % 4]
        item |= {
            "source_question_id": f"Q{index}",
            "doc_ids": [f"doc-{index}"],
            "case_description": "The invented lamp stays dark.",
            "resolution_note": "Replace the bulb. Paint it green.",
            "expected_note_verdict": note_verdict,
        }
        item["claims"][0] |= {
            "excerpt": "Replace the bulb",
            "expected_verdict": claim_verdict or "supported",
        }
        if claim_verdict is None:
            item["claims"].append(
                {
                    "id": f"{item['id']}-C2",
                    "excerpt": "Paint it green",
                    "expected_verdict": "insufficient",
                }
            )
    report.template_path.write_text(json.dumps(template), encoding="utf-8")
    documents = {f"doc-{n}": f"doc-{n}" for n in range(24)}
    target = tmp_path / "frozen.json"

    freeze_audit_dataset(
        report.template_path,
        target,
        approved_at="2026-01-02",
        known_doc_ids=documents,
        canonical_doc_map=documents,
        manifest=_techqa(tmp_path)[1],
    )

    frozen = load_audit_dataset(target, split="test", manifest=_techqa(tmp_path)[1])
    assert frozen.dataset.model_dump(mode="json") == template | {
        "approved_at": "2026-01-02"
    }


@pytest.mark.parametrize("filename", _FILENAMES)
def test_changed_file_is_kept_without_force_and_backed_up_with_it(
    tmp_path: Path, filename: str
) -> None:
    _prepare(tmp_path)
    out_dir = tmp_path / "out"
    original = _contents(out_dir)
    changed = out_dir / filename
    changed.write_bytes(original[filename] + b"edited by hand\n")
    edited = _contents(out_dir)

    with pytest.raises(FileExistsError, match="--force"):
        _prepare(tmp_path)
    assert _contents(out_dir) == edited

    report = _prepare(tmp_path, overwrite=True)

    assert _contents(out_dir) == original
    assert [path.read_bytes() for path in report.backup_paths] == [edited[filename]]


def test_unchanged_files_are_rewritten_without_backups(tmp_path: Path) -> None:
    _prepare(tmp_path)

    assert _prepare(tmp_path).backup_paths == []


def test_cli_passes_arguments_to_preparation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Path, Path | None, bool]] = []

    def fake(out_dir: Path, data_dir: Path | None, force: bool) -> int:
        calls.append((out_dir, data_dir, force))
        return 0

    monkeypatch.setattr(cli, "_eval_prepare_audit_test", fake)

    assert cli.main(["eval-prepare-audit-test", "--force"]) == 0
    assert calls == [(Path("../data/evals"), None, True)]
