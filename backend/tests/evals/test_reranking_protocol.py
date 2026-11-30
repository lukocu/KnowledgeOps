import hashlib
import json
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest

from app import cli
from app.evals.dataset import EvalItem
from app.evals.reranking_answers import digest
from app.evals.reranking_protocol import (
    DECISION,
    freeze_protocol,
    require_protocol,
    retrieval_items_hash,
)
from app.evals.retrieval_dataset import RetrievalItem


@pytest.mark.parametrize("kind", ["retrieval", "answers"])
def test_test_gate_requires_matching_protocol(tmp_path: Path, kind: str) -> None:
    path = tmp_path / "protocol.json"
    config = {"split": "test", "model": "model", "arm": "baseline", "repeat": 1}
    with pytest.raises(ValueError, match="Brak"):
        require_protocol(path, kind=kind, config=config, items_sha256="items")
    common: dict[str, Any] = {"model": "model"}
    if kind == "retrieval":
        common.update({"arm": "baseline", "repeat": 1})
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "decision": DECISION,
                f"{kind}_common": common,
                f"{kind}_test_items_sha256": "items",
            }
        ),
        encoding="utf-8",
    )
    require_protocol(path, kind=kind, config=config, items_sha256="items")
    with pytest.raises(ValueError, match="nie zgadza"):
        require_protocol(
            path,
            kind=kind,
            config={**config, "model": "different"},
            items_sha256="items",
        )
    with pytest.raises(ValueError, match="nie zgadza"):
        require_protocol(path, kind=kind, config=config, items_sha256="different")


@pytest.mark.parametrize("kind", ["retrieval", "answers"])
def test_cli_dispatches_test_gate(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    def gated(args: Namespace) -> int:
        assert args.split == "test"
        raise ValueError("test gate")

    monkeypatch.setattr(cli, f"_eval_reranking_{kind}", gated)
    arguments = ["eval-reranking", kind, "--split", "test", "--quota-limit", "10"]
    if kind == "answers":
        arguments += ["--arm", "baseline", "--repeat", "1", "--output", "x"]
    assert cli.main(arguments) == 1


def test_freeze_requires_complete_matching_dev(tmp_path: Path) -> None:
    retrieval = [
        RetrievalItem(
            question_id=str(i), split="dev", question="q", answer="a", gold_doc_id="d"
        )
        for i in range(175)
    ]
    answers = [
        EvalItem(
            question_id=str(i),
            split="dev",
            original_is_impossible=True,
            verified_label="verified_unanswerable",
            question="q",
            answer="",
        )
        for i in range(47)
    ]
    source = tmp_path / "source.py"
    source.write_text("pass", encoding="utf-8")
    fields = {
        "chunk_set": {"revision": 1},
        "embedding": {},
        "retrieval_params": {},
        "code_sha256": {str(source): hashlib.sha256(source.read_bytes()).hexdigest()},
    }
    ret: dict[str, Any] = {
        "config": {
            **fields,
            "split": "dev",
            "items_sha256": retrieval_items_hash(retrieval),
        },
        "questions": {i.question_id: {"status": "ok"} for i in retrieval},
    }
    ret_path = tmp_path / "retrieval.json"
    ret["config_sha256"] = hashlib.sha256(
        json.dumps(ret["config"], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    ret_path.write_text(json.dumps(ret), encoding="utf-8")
    paths = []
    for n, pair in enumerate(
        (("baseline", 1), ("reranked", 1), ("reranked", 2), ("baseline", 2))
    ):
        config = {
            **fields,
            "split": "dev",
            "arm": pair[0],
            "repeat": pair[1],
            "items_sha256": digest([i.model_dump(mode="json") for i in answers]),
        }
        run = {
            "config": config,
            "config_sha256": digest(config),
            "started_at": str(n * 2),
            "finished_at": str(n * 2 + 1),
            "warmup": {"execution": {"outcome": "abstained"}},
            "questions": {
                i.question_id: {"execution": {"outcome": "abstained"}} for i in answers
            },
        }
        path = tmp_path / f"{n}.json"
        path.write_text(json.dumps(run), encoding="utf-8")
        paths.append(path)
    kwargs: dict[str, Any] = dict(
        retrieval_path=ret_path,
        answer_paths=paths,
        output=tmp_path / "protocol.json",
        retrieval_dev=retrieval,
        retrieval_test=retrieval,
        answers_dev=answers,
        answers_test=answers,
    )
    freeze_protocol(**kwargs)
    with pytest.raises(ValueError, match="już istnieje"):
        freeze_protocol(**kwargs)
    (tmp_path / "protocol.json").unlink()
    ret["questions"].pop("0")
    ret_path.write_text(json.dumps(ret), encoding="utf-8")
    with pytest.raises(ValueError, match="Niekompletny"):
        freeze_protocol(**kwargs)
