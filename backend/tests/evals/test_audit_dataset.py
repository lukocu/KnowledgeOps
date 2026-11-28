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


def _test_payload() -> dict[str, Any]:
    """24 wymyślone przypadki testowe, po 6 na każdą ocenę notatki."""
    verdicts = ("full", "partial", "contradiction", "insufficient")
    claim_verdicts = {
        "full": ("supported", "supported"),
        "partial": ("supported", "insufficient"),
        "contradiction": ("supported", "contradicted"),
        "insufficient": ("insufficient", "insufficient"),
    }
    items = []
    for number in range(1, 25):
        item_id = f"T{number:02d}"
        verdict = verdicts[(number - 1) % len(verdicts)]
        item = _payload()["items"][0] | {
            "id": item_id,
            "source_question_id": f"Q{number}",
            "doc_ids": [f"doc-{number}"],
            "expected_note_verdict": verdict,
        }
        item["claims"] = [
            claim | {"id": f"{item_id}-{index}", "expected_verdict": expected}
            for index, (claim, expected) in enumerate(
                zip(item["claims"], claim_verdicts[verdict], strict=True)
            )
        ]
        items.append(item)
    return _payload(split="test", items=items)


def _test_documents() -> dict[str, str]:
    return {f"doc-{number}": f"doc-{number}" for number in range(1, 25)}


def _problems(payload: dict[str, Any]) -> str:
    with pytest.raises(DatasetError) as error:
        _validate(payload)
    return str(error.value)


def test_valid_test_dataset_passes() -> None:
    payload = _test_payload()

    _validate(payload)
    validate_audit_documents(
        AuditDatasetFile.model_validate(payload),
        _test_documents(),
        canonical_doc_map=_test_documents(),
    )


@pytest.mark.parametrize("count", [23, 25])
def test_test_dataset_requires_24_cases(count: int) -> None:
    payload = _test_payload()
    extra = payload["items"][0] | {
        "id": "T25",
        "source_question_id": "Q25",
        "doc_ids": ["doc-25"],
        "claims": [_claim("T25-0", "Replace the bulb")],
    }
    payload["items"] = [*payload["items"], extra][:count]

    assert f"dokładnie 24 przypadki, a ma {count}" in _problems(payload)


def test_test_dataset_requires_six_cases_per_note_verdict() -> None:
    payload = _test_payload()
    changed = payload["items"][1]  # T02: partial -> full
    changed["expected_note_verdict"] = "full"
    for claim in changed["claims"]:
        claim["expected_verdict"] = "supported"

    message = _problems(payload)

    assert "Ocena notatki 'full' wymaga dokładnie 6 przypadków, a ma 7" in message
    assert "T02" in message
    assert "Ocena notatki 'partial' wymaga dokładnie 6 przypadków, a ma 5" in message


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"source_question_id": "Q1"}, "T01, T02: ten sam source_question_id Q1;"),
        ({"source_question_id": " Q1 "}, "T01, T02: ten sam source_question_id Q1;"),
        ({"doc_ids": ["doc-1"]}, "T01, T02: ten sam dokument doc-1;"),
        ({"doc_ids": ["doc-2", "doc-1"]}, "T01, T02: ten sam dokument doc-1;"),
        ({"doc_ids": [""]}, "T02: puste pole w doc_ids"),
        *[
            (
                {"source_question_id": question_id},
                f"T02: source_question_id {question_id} należy do pilotażu",
            )
            for question_id in ("TRAIN_Q000", "TRAIN_Q001", "TRAIN_Q012")
        ],
        *[
            ({"doc_ids": [doc_id]}, f"T02: dokument {doc_id} należy do pilotażu")
            for doc_id in ("swg21996508", "swg21675316", "swg21648497")
        ],
    ],
)
def test_test_dataset_rules_name_the_case(
    overrides: dict[str, Any], message: str
) -> None:
    payload = _test_payload()
    payload["items"][1] |= overrides

    assert message in _problems(payload)


def test_test_dataset_rules_do_not_apply_to_dev() -> None:
    _validate(_with_item(source_question_id="TRAIN_Q000", doc_ids=["swg21996508"]))


@pytest.mark.parametrize(
    ("copies", "message"),
    [
        (
            {"doc-2": "swg21996508"},
            "T02: dokument doc-2 to identyczna kopia dokumentu pilotażu",
        ),
        (
            {"doc-2": "doc-1"},
            r"T01 \(doc-1\), T02 \(doc-2\): identyczne kopie",
        ),
    ],
)
def test_test_dataset_rejects_identical_copies(
    copies: dict[str, str], message: str
) -> None:
    dataset = AuditDatasetFile.model_validate(_test_payload())

    with pytest.raises(DatasetError, match=message):
        validate_audit_documents(
            dataset, _test_documents(), canonical_doc_map=_test_documents() | copies
        )


def test_test_freeze_requires_canonical_map(tmp_path: Path) -> None:
    draft = _write(tmp_path / "draft.json", _test_payload())
    target = tmp_path / "frozen.json"

    with pytest.raises(DatasetError, match="mapy dokumentów"):
        freeze_audit_dataset(
            draft, target, approved_at="2026-01-02", known_doc_ids=_test_documents()
        )

    assert not target.exists()


@pytest.mark.parametrize(
    ("claim", "message"),
    [
        (
            {"id": "C1-1", "excerpt": "x", "expected_verdict": "full"},
            "C1, teza C1-1, pole expected_verdict: niedozwolona wartość 'full'",
        ),
        (
            {"id": "", "excerpt": "x", "expected_verdict": "supported"},
            "C1, teza nr 1, pole id: pole jest puste",
        ),
        (
            {"id": "C1-1", "excerpt": "x"},
            "C1, teza C1-1, pole expected_verdict: brak wymaganego pola",
        ),
    ],
)
def test_schema_error_names_case_claim_and_field(
    tmp_path: Path, claim: dict[str, str], message: str
) -> None:
    draft = _write(tmp_path / "draft.json", _with_item(claims=[claim]))

    with pytest.raises(DatasetError, match=message):
        load_audit_dataset(draft, split="dev")
