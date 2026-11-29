from pathlib import Path

import pytest
from pydantic import ValidationError

from app.evals.chunking_decision import (
    ChunkingDecision,
    DevEvidence,
    freeze_decision,
    select_winner,
)


def run(
    name: str, hits: int, citation: float = 0.8, budget: int = 5, tokens: int = 100
) -> DevEvidence:
    return DevEvidence(
        chunk_set_id=f"snapshot/{name}",
        config_sha256=name,
        retrieval_run=name,
        answer_run=name,
        hits=hits,
        n=10,
        citation_support=citation,
        budget_hits=budget,
        mean_tokens=tokens,
    )


def test_winner_eligibility_and_tie_breaks() -> None:
    baseline = run("sections-v1", 5)
    rejected = run("chars-v1", 9, citation=0.7)
    first = run("topics-v1", 7, budget=6, tokens=90)
    second = run("context-v1", 7, budget=7, tokens=120)
    third = run("separators-v1", 7, budget=7, tokens=80)
    assert select_winner([baseline, rejected]) == baseline
    assert select_winner([baseline, rejected, first, second, third]) == third


def test_equal_citation_support_qualifies_and_equal_hits_do_not() -> None:
    baseline = run("sections-v1", 5)
    same_hits = run("chars-v1", 5, citation=1.0)
    better = run("topics-v1", 6, citation=0.8)
    assert select_winner([baseline, same_hits]) == baseline
    assert select_winner([baseline, same_hits, better]) == better


def test_edited_winner_is_rejected(tmp_path: Path) -> None:
    runs = [run("sections-v1", 5), run("chars-v1", 9, citation=0.1)]
    decision = freeze_decision(
        tmp_path / "decision.json", runs, dataset_sha256="d", subset_sha256="s"
    )
    edited = decision.model_dump() | {
        "winner_chunk_set_id": "snapshot/chars-v1",
        "allowed_config_sha256": ["chars-v1", "sections-v1"],
    }
    with pytest.raises(ValidationError, match="reguły"):
        ChunkingDecision.model_validate(edited)


def test_freeze_is_exclusive(tmp_path: Path) -> None:
    path = tmp_path / "decision.json"
    runs = [run("sections-v1", 5), run("chars-v1", 6)]
    result = freeze_decision(path, runs, dataset_sha256="data", subset_sha256="subset")
    assert set(result.allowed_config_sha256) == {"sections-v1", "chars-v1"}
    assert result.allows("sections-v1", "data")
    assert result.allows("chars-v1", "data")
    assert not result.allows("topics-v1", "data")
    assert not result.allows("sections-v1", "other")
    with pytest.raises(FileExistsError):
        freeze_decision(path, runs, dataset_sha256="data", subset_sha256="subset")
