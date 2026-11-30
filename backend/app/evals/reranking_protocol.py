"""Freeze dev evidence and validate test runs before any model call."""

import hashlib
import json
from pathlib import Path
from typing import Any

from app.evals.dataset import EvalItem
from app.evals.reranking_answers import digest
from app.evals.reranking_runner import _write
from app.evals.retrieval_dataset import RetrievalItem

DECISION = {
    "recall_chunks_at_8_delta_min": 0.02,
    "test_questions": 413,
    "minimum_net_hits": 9,
    "confirmed_regressions_allowed": 0,
    "graph_p95_ms_strictly_below": 10000,
    "test_repetitions": 2,
    "complete_paired_test_required": True,
    "confirmed_regression": (
        "same measure worsens in both repeats and human review confirms it"
    ),
    "complete_data_threshold_failure": "keep_hybrid",
    "missing_data": "inconclusive",
    "passing_all_conditions": "consider_deployment",
}


def retrieval_items_hash(items: list[RetrievalItem]) -> str:
    return hashlib.sha256(
        json.dumps(
            [item.model_dump() for item in items], sort_keys=True, ensure_ascii=False
        ).encode()
    ).hexdigest()


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Nieprawidłowy artefakt: {path}")
    return value


def _answers_common(config: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in config.items()
        if k not in {"arm", "repeat", "split", "items_sha256"}
    }


def _retrieval_common(config: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in config.items()
        if k not in {"split", "invalid_excluded", "items_sha256"}
    }


def freeze_protocol(
    *,
    retrieval_path: Path,
    answer_paths: list[Path],
    output: Path,
    retrieval_dev: list[RetrievalItem],
    retrieval_test: list[RetrievalItem],
    answers_dev: list[EvalItem],
    answers_test: list[EvalItem],
) -> None:
    if output.exists():
        raise ValueError("Protokół już istnieje; nie można go nadpisać")
    if len(retrieval_dev) != 175 or len(answers_dev) != 47 or len(answer_paths) != 4:
        raise ValueError("Wymagany pełny dev i cztery przebiegi odpowiedzi")
    ret = _read(retrieval_path)
    rc = ret["config"]
    rc_hash = hashlib.sha256(
        json.dumps(rc, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    if ret.get("config_sha256") != rc_hash:
        raise ValueError("Nieprawidłowy hash konfiguracji retrieval")
    if (
        rc.get("split") != "dev"
        or rc.get("items_sha256") != retrieval_items_hash(retrieval_dev)
        or set(ret["questions"]) != {i.question_id for i in retrieval_dev}
        or any(q.get("status") != "ok" for q in ret["questions"].values())
    ):
        raise ValueError("Niekompletny przebieg wyszukiwania dev")
    common = None
    seen = set()
    order = []
    for path in answer_paths:
        run = _read(path)
        cfg = run["config"]
        if run.get("config_sha256") != digest(cfg):
            raise ValueError("Nieprawidłowy hash konfiguracji answers")
        pair = (cfg.get("arm"), cfg.get("repeat"))
        if (
            pair not in {(a, r) for a in ("baseline", "reranked") for r in (1, 2)}
            or pair in seen
        ):
            raise ValueError("Nieprawidłowe lub powtórzone ramię i powtórzenie")
        seen.add(pair)
        if not run.get("started_at") or not run.get("finished_at"):
            raise ValueError("Brak czasu rozpoczęcia lub zakończenia")
        order.append((run["started_at"], run["finished_at"], pair))
        if (
            cfg.get("split") != "dev"
            or cfg.get("items_sha256")
            != digest([i.model_dump(mode="json") for i in answers_dev])
            or set(run["questions"]) != {i.question_id for i in answers_dev}
            or run.get("warmup", {}).get("execution", {}).get("outcome")
            in (None, "failed")
            or any(
                q.get("execution", {}).get("outcome") in (None, "failed")
                for q in run["questions"].values()
            )
        ):
            raise ValueError(f"Niekompletny przebieg odpowiedzi: {path}")
        value = _answers_common(cfg)
        if common is not None and value != common:
            raise ValueError("Różne konfiguracje przebiegów odpowiedzi")
        common = value
    assert common is not None
    order.sort()
    if [row[2] for row in order] != [
        ("baseline", 1),
        ("reranked", 1),
        ("reranked", 2),
        ("baseline", 2),
    ]:
        raise ValueError("Nieprawidłowa kolejność ramion powtórzeń")
    if any(order[i][1] > order[i + 1][0] for i in range(3)):
        raise ValueError("Przebiegi odpowiedzi nakładają się w czasie")
    for field in ("chunk_set", "embedding", "retrieval_params"):
        if rc.get(field) != common.get(field):
            raise ValueError(f"Różne konfiguracje retrieval i answers: {field}")
    for hashes in (rc.get("code_sha256", {}), common.get("code_sha256", {})):
        if not hashes:
            raise ValueError("Brak hasha kodu")
        for name, expected in hashes.items():
            path = Path(name)
            if (
                not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest() != expected
            ):
                raise ValueError(f"Kod zmienił się po przebiegu dev: {name}")
    sources = [retrieval_path, *answer_paths]
    protocol = {
        "schema_version": 1,
        "retrieval_common": _retrieval_common(rc),
        "answers_common": common,
        "retrieval_test_items_sha256": retrieval_items_hash(retrieval_test),
        "answers_test_items_sha256": digest(
            [i.model_dump(mode="json") for i in answers_test]
        ),
        "dev_artifacts": [
            {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in sources
        ],
        "decision": DECISION,
    }
    _write(output, protocol)


def require_protocol(
    path: Path, *, kind: str, config: dict[str, Any], items_sha256: str
) -> None:
    if not path.is_file():
        raise ValueError("Brak zamrożonego protokołu")
    protocol = _read(path)
    if (
        protocol.get("schema_version") != 1
        or protocol.get("decision") != DECISION
        or kind not in ("retrieval", "answers")
    ):
        raise ValueError("Nieprawidłowy protokół")
    common = (
        _retrieval_common(config) if kind == "retrieval" else _answers_common(config)
    )
    if (
        protocol.get(f"{kind}_common") != common
        or protocol.get(f"{kind}_test_items_sha256") != items_sha256
    ):
        raise ValueError("Konfiguracja lub zbiór testowy nie zgadza się z protokołem")
