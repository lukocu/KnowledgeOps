"""Walidacja i zamrażanie zestawów ewaluacji audytu (dane wymyślone)."""

import json
from pathlib import Path
from typing import Any

import pytest

from app.api.audits import MAX_CASE_TEXT_LENGTH
from app.evals.audit_dataset import (
    AuditDatasetFile,
    audit_dataset_sha256,
    default_audit_dataset_path,
    freeze_audit_dataset,
    load_audit_dataset,
    validate_audit_dataset,
    validate_audit_documents,
)
from app.evals.dataset import DatasetError
from app.techqa.importer import load_manifest

DEV_DATASET_PATH = Path(__file__).resolve().parents[2] / default_audit_dataset_path(
    "dev"
)


def _payload(**overrides: Any) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "split": "dev",
        "snapshot_id": load_manifest().snapshot_id,
        "label_origin": "dane testowe",
        "approved_at": None,
        "items": [
            {
                "id": "C1",
                "source_question_id": "Q1",
                "doc_ids": ["doc-a"],
                "case_description": "The lamp does not turn on.",
                "resolution_note": "Replace the bulb. Paint the lamp green.",
                "expected_note_verdict": "partial",
                "claims": [
                    {
                        "id": "C1-1",
                        "excerpt": "Replace the bulb",
                        "expected_verdict": "supported",
                    },
                    {
                        "id": "C1-2",
                        "excerpt": "Paint the lamp green",
                        "expected_verdict": "insufficient",
                    },
                ],
            }
        ],
    } | overrides


def _with_item(**overrides: Any) -> dict[str, Any]:
    payload = _payload()
    payload["items"][0] |= overrides
    return payload


def _validate(payload: dict[str, Any]) -> None:
    validate_audit_dataset(AuditDatasetFile.model_validate(payload))


def _claim(claim_id: str, excerpt: str) -> dict[str, str]:
    return {"id": claim_id, "excerpt": excerpt, "expected_verdict": "supported"}


def _write(path: Path, payload: dict[str, Any]) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_valid_dataset_passes() -> None:
    _validate(_payload())


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (_payload(snapshot_id="techqa@other"), "snapshot_id"),
        (_with_item(expected_note_verdict="full"), "z ocen tez wynika 'partial'"),
        (
            _with_item(
                claims=[_claim("a", "Replace the fuse")],
                expected_note_verdict="full",
            ),
            "nie występuje",
        ),
        (
            _with_item(
                claims=[_claim("a", "Replace the bulb"), _claim("b", "the bulb.")],
                expected_note_verdict="full",
            ),
            "nakładają się",
        ),
        (
            _with_item(claims=[_claim("a", "the")], expected_note_verdict="full"),
            "więcej niż raz",
        ),
        (
            _with_item(
                claims=[_claim("a", "Replace the bulb ")],
                expected_note_verdict="full",
            ),
            "białe znaki",
        ),
        (
            _with_item(
                claims=[_claim("a", "Replace"), _claim("a", "Paint")],
                expected_note_verdict="full",
            ),
            "Powtórzone ID tez",
        ),
        (_with_item(doc_ids=["doc-a", "doc-a"]), "powtórzone doc_ids"),
        (_with_item(case_description="   "), "C1: case_description"),
        (
            _with_item(case_description="x" * (MAX_CASE_TEXT_LENGTH + 1)),
            "C1: case_description",
        ),
        (_with_item(case_description=" padded "), "na początku lub końcu"),
    ],
)
def test_invalid_dataset_is_rejected(payload: dict[str, Any], message: str) -> None:
    with pytest.raises(DatasetError, match=message):
        _validate(payload)


def test_repeated_item_id_is_rejected() -> None:
    payload = _payload()
    payload["items"].append(payload["items"][0])

    with pytest.raises(DatasetError, match="Powtórzone ID przypadków: C1"):
        _validate(payload)


def test_adjacent_claims_do_not_overlap() -> None:
    _validate(
        _with_item(
            claims=[_claim("a", "Unplug;"), _claim("b", "Restart")],
            resolution_note="Unplug;Restart",
            expected_note_verdict="full",
        )
    )


def test_documents_must_exist_in_corpus() -> None:
    dataset = AuditDatasetFile.model_validate(_payload())

    validate_audit_documents(dataset, {"doc-a", "doc-b"})
    with pytest.raises(DatasetError, match="C1: doc-a"):
        validate_audit_documents(dataset, {"doc-b"})
    with pytest.raises(DatasetError, match="import-techqa"):
        validate_audit_documents(dataset, set())


def test_freeze_sets_approval_and_does_not_overwrite(tmp_path: Path) -> None:
    draft = _write(tmp_path / "draft.json", _payload())
    target = tmp_path / "frozen.json"

    summary = freeze_audit_dataset(
        draft, target, approved_at="2026-01-02", known_doc_ids={"doc-a"}
    )

    loaded = load_audit_dataset(target, split="dev")
    assert loaded.dataset.approved_at == "2026-01-02"
    assert loaded.dataset_sha256 == summary.dataset_sha256
    assert summary.total_items == 1
    assert summary.total_claims == 2
    assert summary.note_verdict_counts["partial"] == 1
    frozen_bytes = target.read_bytes()
    with pytest.raises(DatasetError, match="już istnieje"):
        freeze_audit_dataset(
            draft, target, approved_at="2026-01-03", known_doc_ids={"doc-a"}
        )
    assert target.read_bytes() == frozen_bytes


@pytest.mark.parametrize(
    ("payload", "approved_at", "known", "message"),
    [
        (_payload(), "02.01.2026", {"doc-a"}, "RRRR-MM-DD"),
        (_payload(), "20260102", {"doc-a"}, "RRRR-MM-DD"),
        (_payload(approved_at="2026-01-01"), "2026-01-02", {"doc-a"}, "approved_at"),
        (_payload(), "2026-01-02", {"doc-b"}, "nie ma w korpusie"),
        (
            _with_item(expected_note_verdict="full"),
            "2026-01-02",
            {"doc-a"},
            "z ocen tez",
        ),
    ],
)
def test_rejected_freeze_writes_nothing(
    tmp_path: Path,
    payload: dict[str, Any],
    approved_at: str,
    known: set[str],
    message: str,
) -> None:
    draft = _write(tmp_path / "draft.json", payload)
    target = tmp_path / "frozen.json"

    with pytest.raises(DatasetError, match=message):
        freeze_audit_dataset(
            draft, target, approved_at=approved_at, known_doc_ids=known
        )

    assert not target.exists()


def test_load_rejects_draft_and_wrong_split(tmp_path: Path) -> None:
    draft = _write(tmp_path / "draft.json", _payload())

    with pytest.raises(DatasetError, match="nie jest zamrożony"):
        load_audit_dataset(draft, split="dev")
    with pytest.raises(DatasetError, match="dotyczy splitu dev"):
        load_audit_dataset(draft, split="test")


def test_unknown_field_is_rejected(tmp_path: Path) -> None:
    draft = _write(tmp_path / "draft.json", _with_item(expected_verdict="full"))

    with pytest.raises(DatasetError, match="schemat"):
        load_audit_dataset(draft, split="dev")


def test_hash_ignores_formatting_but_not_content(tmp_path: Path) -> None:
    payload = _payload(approved_at="2026-01-02")
    compact = _write(tmp_path / "compact.json", payload)
    pretty = tmp_path / "pretty.json"
    pretty.write_text(
        json.dumps(dict(reversed(payload.items())), indent=4),
        encoding="utf-8-sig",
        newline="\r\n",
    )
    first = load_audit_dataset(compact, split="dev")

    assert (
        load_audit_dataset(pretty, split="dev").dataset_sha256 == first.dataset_sha256
    )
    changed = first.dataset.model_copy(update={"label_origin": "inne"})
    assert audit_dataset_sha256(changed) != first.dataset_sha256


def test_frozen_dev_dataset_is_valid() -> None:
    dataset = load_audit_dataset(DEV_DATASET_PATH, split="dev").dataset

    assert [item.id for item in dataset.items] == [f"P{n:02d}" for n in range(1, 13)]
    verdicts = [item.expected_note_verdict for item in dataset.items]
    assert {verdict: verdicts.count(verdict) for verdict in set(verdicts)} == {
        "full": 3,
        "partial": 3,
        "contradiction": 3,
        "insufficient": 3,
    }
