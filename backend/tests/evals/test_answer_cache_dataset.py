import copy
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.evals.answer_cache_dataset import (
    CATEGORIES,
    DEFAULT_MANIFEST_PATH,
    format_review,
    load_dataset,
    parse_dataset,
    verify_against_techqa,
)
from app.evals.dataset import DatasetError

FIXTURE_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "answer_cache" / "manifest.json"
)
LABELS_PATH = Path(__file__).resolve().parents[2] / "evals/abstention-dataset.json"

Raw = dict[str, Any]


def raw_manifest() -> Raw:
    value: Raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    return value


def scenario(raw: Raw, scenario_id: str) -> Raw:
    return next(s for s in raw["scenarios"] if s["scenario_id"] == scenario_id)


def step(raw: Raw, step_id: str) -> Raw:
    return next(
        t for s in raw["scenarios"] for t in s["steps"] if t["step_id"] == step_id
    )


def passage(raw: Raw, passage_id: str) -> Raw:
    return next(p for p in raw["passages"] if p["passage_id"] == passage_id)


def group(raw: Raw, group_id: str) -> Raw:
    return next(g for g in raw["groups"] if g["group_id"] == group_id)


def test_committed_manifest_is_valid_and_covers_both_splits() -> None:
    assert DEFAULT_MANIFEST_PATH == FIXTURE_PATH
    dataset = load_dataset()
    for split in ("dev", "test"):
        steps = [t for s in dataset.scenarios if s.split == split for t in s.steps]
        assert {t.category for t in steps} == set(CATEGORIES)
        assert any(t.expected.outcome == "abstained" for t in steps)
    for found in dataset.scenarios:
        if any(t.category in ("source_change", "index_change") for t in found.steps):
            assert found.controlled


def test_source_questions_keep_their_s06_split() -> None:
    labels = json.loads(LABELS_PATH.read_text(encoding="utf-8"))
    splits = {item["question_id"]: item["split"] for item in labels["items"]}
    for found in load_dataset().groups:
        assert found.source_question_ids
        for question_id in found.source_question_ids:
            assert splits[question_id] == found.split


def duplicate_step_id(raw: Raw) -> None:
    step(raw, "dev-db2-prefetchers-02")["step_id"] = "dev-db2-prefetchers-01"


def duplicate_scenario_id(raw: Raw) -> None:
    raw["scenarios"].append(copy.deepcopy(raw["scenarios"][0]))


def document_leak(raw: Raw) -> None:
    group(raw, "group-test-icn-index-change")["doc_ids"].append("swg21991890")


def source_question_leak(raw: Raw) -> None:
    group(raw, "group-test-icn-index-change")["source_question_ids"].append("DEV_Q050")


def question_variant_leak(raw: Raw) -> None:
    leaked = step(raw, "dev-db2-prefetchers-03")["question"]
    step(raw, "test-itcam-refused-03")["question"] = leaked.upper()


def split_differs_from_group(raw: Raw) -> None:
    scenario(raw, "dev-db2-prefetchers")["split"] = "test"


def document_outside_group(raw: Raw) -> None:
    group(raw, "group-dev-db2-prefetchers")["doc_ids"] = ["inny"]


def no_facts(raw: Raw) -> None:
    step(raw, "dev-db2-prefetchers-01")["expected"]["facts"] = []


def fact_without_evidence(raw: Raw) -> None:
    step(raw, "dev-db2-prefetchers-01")["expected"]["facts"][0]["evidence"] = []


def quote_not_in_passage(raw: Raw) -> None:
    facts = step(raw, "dev-db2-prefetchers-01")["expected"]["facts"]
    facts[0]["evidence"][0]["quote"] = "tego zdania nie ma w źródle"


def evidence_from_inactive_revision(raw: Raw) -> None:
    facts = step(raw, "dev-odm-source-change-02")["expected"]["facts"]
    facts[0]["evidence"][0]["passage_id"] = "odm-stale"


def wrong_order_number(raw: Raw) -> None:
    step(raw, "dev-db2-prefetchers-02")["order"] = 3


def relation_to_later_request(raw: Raw) -> None:
    found = step(raw, "dev-db2-prefetchers-02")
    found["relates_to"] = found["reuse"]["source_step_id"] = "dev-db2-prefetchers-03"


def revision_goes_back(raw: Raw) -> None:
    step(raw, "dev-odm-source-change-03")["revision_id"] = "r1"


def reuse_on_hard_pair(raw: Raw) -> None:
    found = step(raw, "dev-db2-prefetchers-05")
    found["reuse"] = {
        "allowed": True,
        "source_step_id": found["relates_to"],
        "reason": "błąd",
    }


def reuse_of_refusal(raw: Raw) -> None:
    found = step(raw, "dev-qradar-index-change-04")
    found["reuse"] = {
        "allowed": True,
        "source_step_id": found["relates_to"],
        "reason": "błąd",
    }


def paraphrase_in_other_session(raw: Raw) -> None:
    step(raw, "dev-db2-prefetchers-03")["session_id"] = "session-b"


def session_change_in_same_session(raw: Raw) -> None:
    step(raw, "dev-db2-prefetchers-08")["session_id"] = "session-a"


def source_change_without_new_text(raw: Raw) -> None:
    found = scenario(raw, "dev-odm-source-change")
    found["revisions"][1]["passage_ids"] = ["odm-stale"]
    found["revisions"][1]["index_version"] = "index-v2"
    for later, earlier in (("02", "01"), ("03", "01")):
        step(raw, f"dev-odm-source-change-{later}")["expected"] = copy.deepcopy(
            step(raw, f"dev-odm-source-change-{earlier}")["expected"]
        )


def index_change_without_new_version(raw: Raw) -> None:
    scenario(raw, "dev-qradar-index-change")["revisions"][1]["index_version"] = (
        "index-v1"
    )


def change_not_marked_controlled(raw: Raw) -> None:
    scenario(raw, "dev-odm-source-change")["controlled"] = False


def undeclared_source_edit(raw: Raw) -> None:
    passage(raw, "odm-stale-changed")["text"] += " Dopisek."


def offsets_do_not_match_text(raw: Raw) -> None:
    passage(raw, "was-gc")["source"]["end"] += 1


def unknown_snapshot(raw: Raw) -> None:
    raw["snapshot_id"] = "techqa@inna"


def missing_category(raw: Raw) -> None:
    found = scenario(raw, "test-datapower-hsm")
    found["steps"] = found["steps"][:2]


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (duplicate_step_id, "zduplikowany identyfikator"),
        (duplicate_scenario_id, "zduplikowany identyfikator"),
        (document_leak, "przeciek dev/test: dokument"),
        (source_question_leak, "przeciek dev/test: pytanie źródłowe"),
        (question_variant_leak, "przeciek dev/test: pytanie"),
        (split_differs_from_group, "różni się od splitu"),
        (document_outside_group, "nie należy"),
        (no_facts, "brak dowodu"),
        (fact_without_evidence, "brak dowodu"),
        (quote_not_in_passage, "brak dowodu"),
        (evidence_from_inactive_revision, "brak dowodu"),
        (wrong_order_number, "błędna kolejność"),
        (relation_to_later_request, "błędna kolejność"),
        (revision_goes_back, "błędna kolejność rewizji"),
        (reuse_on_hard_pair, "zabrania ponownego użycia"),
        (reuse_of_refusal, "dokładnie wtedy, gdy była odpowiedź"),
        (paraphrase_in_other_session, "tej samej sesji"),
        (session_change_in_same_session, "wyłącznie sesja"),
        (source_change_without_new_text, "innego tekstu pod tym samym id"),
        (index_change_without_new_version, "innej wersji indeksu"),
        (change_not_marked_controlled, "controlled"),
        (undeclared_source_edit, "kontrolowanej zmiany"),
        (offsets_do_not_match_text, "offsety"),
        (unknown_snapshot, "snapshot_id"),
        (missing_category, "nie pokrywa kategorii: hard_pair_product"),
    ],
)
def test_validator_rejects_inconsistent_manifest(
    mutate: Callable[[Raw], None], message: str
) -> None:
    raw = raw_manifest()
    mutate(raw)
    with pytest.raises(DatasetError, match=message):
        parse_dataset(raw)


def test_review_lists_labels_reasons_and_evidence_per_request() -> None:
    dataset = load_dataset()
    review = format_review(dataset)
    for found in dataset.scenarios:
        for request in found.steps:
            assert request.step_id in review
            assert request.reuse.reason in review
            for fact in request.expected.facts:
                for evidence in fact.evidence:
                    assert repr(" ".join(evidence.quote.split())) in review
    assert "[KONTROLOWANY]" in review
    assert "ZMIANA KONTROLOWANA" in review


def _real_techqa_dir() -> Path | None:
    candidates = [
        os.environ.get("TECHQA_DIR"),
        str(Path(__file__).resolve().parents[3] / "data/raw/techqa"),
    ]
    for candidate in candidates:
        if candidate and (Path(candidate) / "corpus.zip").is_file():
            return Path(candidate)
    return None


@pytest.mark.corpus
@pytest.mark.skipif(_real_techqa_dir() is None, reason="brak danych TechQA")
def test_excerpts_and_questions_match_local_techqa() -> None:
    techqa_dir = _real_techqa_dir()
    assert techqa_dir is not None
    verify_against_techqa(load_dataset(), techqa_dir)
