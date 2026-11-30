"""Sequential, resumable answer measurements for the reranking experiment."""

import hashlib
import json
import os
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from app.answering.graph import build_answer_graph
from app.answering.model import make_chat_model, make_judge_model
from app.db import AsyncPool
from app.evals.dataset import LoadedDataset
from app.evals.judge import EvalJudge
from app.evals.rerank import rerank
from app.evals.reranking_runner import Quota, _write
from app.evals.runner import execute_item
from app.retrieval import RetrievedChunk
from app.settings import Settings


def digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


async def run_answers(
    *,
    dataset: LoadedDataset,
    settings: Settings,
    pool: AsyncPool,
    config: dict[str, Any],
    output: Path,
    quota_path: Path,
    quota_limit: int,
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    """Record warmup and each result atomically; a failed result can be retried."""
    if not dataset.items or config.get("arm") not in ("baseline", "reranked"):
        raise ValueError("Niepoprawne ramię lub pusty zbiór")
    if config.get("repeat") not in (1, 2):
        raise ValueError("Powtórzenie musi wynosić 1 albo 2")
    effective = {
        **config,
        "items_sha256": digest(
            [item.model_dump(mode="json") for item in dataset.items]
        ),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    quota_path.parent.mkdir(parents=True, exist_ok=True)
    locks: list[Path] = []
    try:
        for path in (quota_path, output):
            lock = path.with_suffix(path.suffix + ".lock")
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError as exc:
                raise RuntimeError(f"Przebieg lub ledger jest używany: {lock}") from exc
            os.close(fd)
            locks.append(lock)
        fingerprint = digest(effective)
        if output.exists():
            result: dict[str, Any] = json.loads(output.read_text(encoding="utf-8"))
            if result.get("config_sha256") != fingerprint:
                raise ValueError("Konfiguracja wznowienia nie zgadza się z zapisem")
        else:
            result = {
                "config": effective,
                "config_sha256": fingerprint,
                "questions": {},
                "started_at": datetime.now(UTC).isoformat(),
            }
            _write(output, result)
        quota = Quota(quota_path, quota_limit)
        chat = make_chat_model(settings)
        judge_model, _ = make_judge_model(settings)
        judge = EvalJudge(model=judge_model, timeout_s=settings.eval_judge_timeout_s)
        current: dict[str, Any] = {}

        async def strategy(
            query: str, chunks: list[RetrievedChunk]
        ) -> list[RetrievedChunk]:
            current["pool"] = [asdict(chunk) for chunk in chunks]
            start = time.monotonic()
            wait_start = quota.wait_seconds
            current["attempts"] = 0

            async def attempt() -> None:
                await quota.before_attempt()
                current["attempts"] += 1

            try:
                scores = await rerank(
                    query,
                    [c.text for c in chunks],
                    client=client,
                    before_attempt=attempt,
                    telemetry=current,
                )
                current["scores"] = [asdict(score) for score in scores]
                return [chunks[score.index] for score in scores]
            finally:
                current["rerank_ms"] = (
                    time.monotonic() - start - (quota.wait_seconds - wait_start)
                ) * 1000

        graph = build_answer_graph(
            chat_model=chat,
            pool=pool,
            settings=settings,
            rerank_strategy=strategy if config["arm"] == "reranked" else None,
        )

        async def execute(item: Any) -> dict[str, Any]:
            current.clear()
            if config["arm"] == "reranked":
                await quota.wait_for_capacity()
            try:
                execution = await execute_item(
                    item,
                    graph=graph,
                    judge=judge,
                    settings=settings,
                    chunk_set_id=settings.effective_chunk_set_id(),
                    use_langfuse=False,
                    experiment_trace=current,
                )
                return {
                    "execution": execution.model_dump(mode="json"),
                    "trace": dict(current),
                }
            except Exception as exc:
                return {
                    "execution": {"outcome": "failed", "error": type(exc).__name__},
                    "trace": dict(current),
                }

        if result.get("warmup", {}).get("execution", {}).get("outcome") in (
            None,
            "failed",
        ):
            if result.get("warmup"):
                result.setdefault("warmup_failures", []).append(result.pop("warmup"))
                _write(output, result)
            result["warmup"] = await execute(dataset.items[0])
            _write(output, result)
            if result["warmup"]["execution"]["outcome"] == "failed":
                raise RuntimeError("Rozgrzewka nie powiodła się")
        for item in dataset.items:
            old = result["questions"].get(item.question_id, {})
            if old.get("execution", {}).get("outcome") not in (None, "failed"):
                continue
            if old:
                result.setdefault("question_failures", {}).setdefault(
                    item.question_id, []
                ).append(old)
                result["questions"].pop(item.question_id)
                _write(output, result)
            result["questions"][item.question_id] = await execute(item)
            _write(output, result)
            if (
                result["questions"][item.question_id]["execution"]["outcome"]
                == "failed"
            ):
                raise RuntimeError(f"Nieudane pytanie: {item.question_id}")
        result["finished_at"] = datetime.now(UTC).isoformat()
        _write(output, result)
        return result
    finally:
        for lock in reversed(locks):
            lock.unlink(missing_ok=True)
