"""Testy zestawu wyszukiwania: próbka, split S-06, przegląd i zamrożenie."""

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest

from app.evals.dataset import DatasetError
from app.evals.retrieval_dataset import (
    PrepareReport,
    load_retrieval_dataset,
    load_retrieval_dataset_with_metadata,
    prepare_retrieval_dataset,
    validate_and_freeze_retrieval_dataset,
)
from app.techqa.chunking import ChunkerConfig
from app.techqa.importer import Manifest, import_snapshot
from tests.techqa.helpers import CHUNK_SET_ID, build_snapshot

SAMPLE = 5
SOURCE_ANSWER = "Restart the message broker after clearing the stale lock file number"


class _FakeCursor:
    def __init__(self, rows: list[tuple[str, ...]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[tuple[str, ...]]:
        return self._rows

    def fetchone(self) -> tuple[str, ...] | None:
        return self._rows[0] if self._rows else None


class _FakeConn:
    def __init__(self, doc_rows: list[tuple[str, str, str]]) -> None:
        self._doc_rows = doc_rows

    def execute(self, query: str, params: Any) -> _FakeCursor:
        if "FROM documents" in query:
            return _FakeCursor(list(self._doc_rows))
        assert "FROM chunks" in query
        return _FakeCursor([(f"Chunk of {params['doc_id']} " + "word " * 400,)])


def _record(
    record_id: str, doc: str | None, *, question: str | None = None
) -> dict[str, Any]:
    return {
        "id": record_id,
        "question": question or f"Question about {record_id}?",
        "answer": "-" if doc is None else f"{SOURCE_ANSWER} {record_id}",
        "is_impossible": doc is None,
        "contexts": []
        if doc is None
        else [{"filename": f"{doc}.txt", "text": f"Body of {doc}"}],
    }


def _build_techqa(tmp_path: Path) -> tuple[Path, Manifest, _FakeConn]:
    records = [_record(f"Q{idx:02d}", f"doc_{idx:02d}") for idx in range(1, 31)]
    records.append(_record("Q31", "doc_copy"))  # kopia doc_01
    records.append(_record("U01", None))
    records.append(_record("C01", "doc_02", question="Conflict?"))
    records.append(_record("C02", None, question="Conflict?"))

    techqa_dir = tmp_path / "techqa"
    techqa_dir.mkdir(exist_ok=True)
    raw = json.dumps(records).encode("utf-8")
    (techqa_dir / "train.json").write_bytes(raw)
    manifest = Manifest(
        source="test/synth",
        revision="deadbeef",
        files={"train.json": hashlib.sha256(raw).hexdigest()},
        expected_documents=30,
    )
    doc_rows = [
        ("doc_copy", "doc_01", "Copy title"),
        *[(f"doc_{i:02d}", f"doc_{i:02d}", f"Title {i}") for i in range(1, 31)],
    ]
    return techqa_dir, manifest, _FakeConn(doc_rows)


def _write_abstention(path: Path, splits: dict[str, str]) -> Path:
    payload = {
        "schema_version": 1,
        "snapshot_id": "techqa@deadbeef",
        "train_json_sha256": "0" * 64,
        "items": [
            {
                "question_id": question_id,
                "split": split,
                "original_is_impossible": False,
                "verified_label": "answerable_in_corpus",
            }
            for question_id, split in splits.items()
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class _Prepared:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.techqa_dir, self.manifest, self.conn = _build_techqa(tmp_path)
        self.abstention = _write_abstention(tmp_path / "abstention.json", {})
        self.frozen = tmp_path / "frozen" / "retrieval-dataset.json"

    def prepare(self, out: str = "out", **kwargs: Any) -> PrepareReport:
        return prepare_retrieval_dataset(
            cast(psycopg.Connection, self.conn),
            techqa_dir=self.techqa_dir,
            chunk_set_id="set",
            out_dir=self.tmp_path / out,
            abstention_dataset_path=self.abstention,
            manifest=self.manifest,
            review_sample=SAMPLE,
            **kwargs,
        )

    def freeze(self, template_path: Path) -> Any:
        return validate_and_freeze_retrieval_dataset(
            template_path,
            self.frozen,
            self.techqa_dir,
            review_sample=SAMPLE,
            abstention_dataset_path=self.abstention,
            manifest=self.manifest,
        )


@pytest.fixture
def prepared(tmp_path: Path) -> _Prepared:
    return _Prepared(tmp_path)


def _read(path: Path) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


def _sample(template: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in template["items"] if "review_number" in item]


def _label_sample(template: dict[str, Any]) -> None:
    labels = ["invalid", "unclear", "valid", "valid", "valid"]
    for item, label in zip(_sample(template), labels, strict=True):
        item["gold_review"] = label


def test_prepare_is_deterministic_and_reviews_only_dev(prepared: _Prepared) -> None:
    first = prepared.prepare("first")
    second = prepared.prepare("second")

    assert first.dev_items + first.test_items == 31
    assert first.excluded_conflict_ids == 2
    assert first.distinct_gold_docs == 30
    template = _read(first.template_json_path)
    assert template == _read(second.template_json_path)

    sample = _sample(template)
    assert template["items"][:SAMPLE] == sample
    assert [item["review_number"] for item in sample] == list(range(1, SAMPLE + 1))
    ids = [item["question_id"] for item in sample]
    assert ids == sorted(ids)
    assert all(item["split"] == "dev" for item in sample)
    assert all(item["gold_review"] is None for item in template["items"])
    by_id = {item["question_id"]: item for item in template["items"]}
    assert by_id["Q31"]["gold_doc_id"] == "doc_01"
    assert by_id["Q31"]["split"] == by_id["Q01"]["split"]
    assert {"U01", "C01", "C02"}.isdisjoint(by_id)

    markdown = first.review_markdown_path.read_text(encoding="utf-8")
    for number, question_id in enumerate(ids, 1):
        assert f"## {number}/{SAMPLE}: {question_id}\n" in markdown
    assert markdown.count("\n## ") == SAMPLE + 1  # instrukcja i pozycje próbki
    assert "[…]" in markdown
    for item in template["items"]:
        if item["split"] == "test":
            assert item["question_id"] not in markdown
    assert SOURCE_ANSWER not in first.template_json_path.read_text(encoding="utf-8")


def test_different_seed_changes_sample(prepared: _Prepared) -> None:
    default = _sample(_read(prepared.prepare("a").template_json_path))
    other = _sample(_read(prepared.prepare("b", seed=1).template_json_path))
    assert {item["question_id"] for item in default} != {
        item["question_id"] for item in other
    }


def test_split_must_match_abstention_dataset(prepared: _Prepared) -> None:
    template = _read(prepared.prepare("base").template_json_path)
    splits = {item["question_id"]: item["split"] for item in template["items"]}

    _write_abstention(prepared.abstention, {**splits, "OTHER": "dev"})
    assert prepared.prepare("match").split_matches_abstention == len(splits)

    flipped = "test" if splits["Q03"] == "dev" else "dev"
    _write_abstention(prepared.abstention, {"Q03": flipped})
    with pytest.raises(DatasetError, match="S-06.*Q03"):
        prepared.prepare("mismatch")
    assert not (prepared.tmp_path / "mismatch").exists()


@pytest.mark.parametrize(
    "filename", ["retrieval-labels-template.json", "retrieval-gold-review.md"]
)
def test_prepare_protects_manual_work(prepared: _Prepared, filename: str) -> None:
    out_dir = prepared.tmp_path / "out"
    out_dir.mkdir()
    (out_dir / filename).write_text("manual work", encoding="utf-8")

    with pytest.raises(FileExistsError, match="--force"):
        prepared.prepare()
    assert [path.name for path in out_dir.iterdir()] == [filename]
    assert (out_dir / filename).read_text(encoding="utf-8") == "manual work"

    forced = prepared.prepare(overwrite=True)
    assert [path.read_text(encoding="utf-8") for path in forced.backup_paths] == [
        "manual work"
    ]
    # Kolejne wymuszenie nie nadpisuje wcześniejszej kopii.
    again = prepared.prepare(overwrite=True)
    assert len(again.backup_paths) == 2
    assert forced.backup_paths[0] not in again.backup_paths
    assert forced.backup_paths[0].read_text(encoding="utf-8") == "manual work"


def test_freeze_writes_clean_file_and_loader_excludes_invalid(
    prepared: _Prepared,
) -> None:
    report = prepared.prepare()
    template = _read(report.template_json_path)
    _label_sample(template)
    _sample(template)[0]["reviewer_note"] = "Dokument dotyczy innego produktu"
    _sample(template)[0]["reviewed_at"] = "2026-11-28"
    template["items"][0]["question"] = "extra text"
    # Notatnik Windows potrafi dopisać BOM.
    report.template_json_path.write_text(json.dumps(template), encoding="utf-8-sig")

    summary = prepared.freeze(report.template_json_path)
    assert summary.total_items == 31
    assert summary.dev_items == report.dev_items
    assert summary.test_items == report.test_items
    assert (summary.valid_count, summary.invalid_count, summary.unclear_count) == (
        3,
        1,
        1,
    )
    assert summary.valid_rate == pytest.approx(0.6)

    frozen = _read(prepared.frozen)
    assert frozen["decision"] is None
    assert "instructions" not in frozen
    assert [i["question_id"] for i in frozen["items"]] == sorted(
        i["question_id"] for i in frozen["items"]
    )
    assert all(
        set(item)
        == {
            "question_id",
            "split",
            "gold_doc_id",
            "gold_review",
            "reviewer_note",
            "reviewed_at",
        }
        for item in frozen["items"]
    )
    assert SOURCE_ANSWER not in prepared.frozen.read_text(encoding="utf-8")

    loaded = load_retrieval_dataset_with_metadata(
        prepared.frozen, prepared.techqa_dir, split="dev", manifest=prepared.manifest
    )
    assert loaded.metadata.total_items == report.dev_items
    assert loaded.metadata.invalid_count == 1
    assert loaded.metadata.unclear_count == 1
    assert loaded.metadata.active_count == report.dev_items - 1
    assert all(item.split == "dev" and item.question for item in loaded.items)
    assert _sample(template)[0]["question_id"] not in {
        item.question_id for item in loaded.items
    }
    test_items = load_retrieval_dataset(
        prepared.frozen, prepared.techqa_dir, split="test", manifest=prepared.manifest
    )
    assert len(test_items) == report.test_items


def test_freeze_keeps_frozen_decision(prepared: _Prepared) -> None:
    report = prepared.prepare()
    template = _read(report.template_json_path)
    _label_sample(template)
    report.template_json_path.write_text(json.dumps(template), encoding="utf-8")
    prepared.freeze(report.template_json_path)
    decided = {**_read(prepared.frozen), "decision": {"threshold": 0.5}}
    prepared.frozen.write_text(json.dumps(decided), encoding="utf-8")

    with pytest.raises(DatasetError, match="decision"):
        prepared.freeze(report.template_json_path)
    assert _read(prepared.frozen) == decided


def _missing_label(template: dict[str, Any]) -> None:
    _sample(template)[2]["gold_review"] = None


def _typo_label(template: dict[str, Any]) -> None:
    _sample(template)[2]["gold_review"] = "ok"


def _duplicate(template: dict[str, Any]) -> None:
    template["items"].append(dict(template["items"][-1]))


def _leak(template: dict[str, Any]) -> None:
    test_item = next(i for i in template["items"] if i["split"] == "test")
    _sample(template)[0]["gold_doc_id"] = test_item["gold_doc_id"]


def _moved_split(template: dict[str, Any]) -> None:
    # Dokument `doc_01` ma dwa pytania, więc jego przeniesienie byłoby przeciekiem.
    next(
        i
        for i in template["items"]
        if i["split"] == "test" and i["gold_doc_id"] != "doc_01"
    )["split"] = "dev"


def _removed_item(template: dict[str, Any]) -> None:
    template["items"].pop()


def _label_outside_sample(template: dict[str, Any]) -> None:
    template["items"][-1]["gold_review"] = "valid"


def _quoting_note(template: dict[str, Any]) -> None:
    item = _sample(template)[0]
    item["reviewer_note"] = f"Cytat: {SOURCE_ANSWER.upper()}"


def _long_note(template: dict[str, Any]) -> None:
    _sample(template)[0]["reviewer_note"] = "x" * 501


def _bad_date(template: dict[str, Any]) -> None:
    _sample(template)[0]["reviewed_at"] = "wczoraj"


@pytest.mark.parametrize(
    ("corrupt", "message"),
    [
        (_missing_label, "Brak etykiety gold_review dla 1 z 5 pozycji próbki: 3\\. Q"),
        (_typo_label, "Niedozwolone wartości gold_review"),
        (_duplicate, "Duplikat"),
        (_leak, "przeciek"),
        (_moved_split, "różni się od przeliczonego"),
        (_removed_item, "brakujące 1"),
        (_label_outside_sample, "poza próbką"),
        (_quoting_note, "cytuje treść TechQA"),
        (_long_note, "przekracza"),
        (_bad_date, "RRRR-MM-DD"),
    ],
)
def test_freeze_rejects_invalid_template(
    prepared: _Prepared,
    corrupt: Callable[[dict[str, Any]], None],
    message: str,
) -> None:
    report = prepared.prepare()
    template = _read(report.template_json_path)
    _label_sample(template)
    corrupt(template)
    report.template_json_path.write_text(json.dumps(template), encoding="utf-8")

    with pytest.raises(DatasetError, match=message):
        prepared.freeze(report.template_json_path)
    assert not prepared.frozen.exists()


def test_freeze_rejects_split_different_from_abstention(prepared: _Prepared) -> None:
    report = prepared.prepare()
    template = _read(report.template_json_path)
    _label_sample(template)
    report.template_json_path.write_text(json.dumps(template), encoding="utf-8")
    item = template["items"][-1]
    flipped = "test" if item["split"] == "dev" else "dev"
    _write_abstention(prepared.abstention, {item["question_id"]: flipped})

    with pytest.raises(DatasetError, match="S-06"):
        prepared.freeze(report.template_json_path)
    assert not prepared.frozen.exists()


@pytest.mark.db
def test_prepare_on_database_picks_chunk_of_gold_document(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    names = ["code_block", "dup_b", "long_section", "no_headings", "nested_entities"]
    train = [_record(f"TRAIN_Q{index:03d}", name) for index, name in enumerate(names)]
    data_dir, manifest = build_snapshot(tmp_path, train=train)
    import_snapshot(conn, data_dir, manifest, ChunkerConfig())

    report = prepare_retrieval_dataset(
        conn,
        techqa_dir=data_dir,
        chunk_set_id=CHUNK_SET_ID,
        out_dir=tmp_path / "out",
        review_sample=2,
        abstention_dataset_path=_write_abstention(tmp_path / "abstention.json", {}),
        manifest=manifest,
    )

    assert report.dev_items == 2
    template = _read(report.template_json_path)
    gold = {i["question_id"]: i["gold_doc_id"] for i in template["items"]}
    assert gold["TRAIN_Q001"] == "dup_a"  # kopia wskazuje dokument kanoniczny
    markdown = report.review_markdown_path.read_text(encoding="utf-8")
    assert markdown.count("**Fragment:**") == 2
    assert "_Dokument nie ma fragmentów" not in markdown
