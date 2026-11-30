"""Paired retrieval evaluation with persistent quota accounting."""

import asyncio
import hashlib
import json
import os
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx

from app.evals.rerank import MODEL, rerank
from app.evals.retrieval_dataset import RetrievalItem
from app.evals.retrieval_metrics import (
    QuestionRanking,
    aggregate_rankings,
    score_ranking,
)
from app.retrieval import RetrievedChunk


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _metric(item: RetrievalItem, rows: Sequence[RetrievedChunk]) -> dict[str, Any]:
    return score_ranking(
        question_id=item.question_id,
        gold_doc_id=item.gold_doc_id,
        doc_ids=[chunk.doc_id for chunk in rows],
        chunk_ids=[chunk.chunk_id for chunk in rows],
    ).model_dump(mode="json")


class Quota:
    """Ledger shared by runs, protected against concurrent writers."""

    def __init__(self, path: Path, limit: int):
        if limit < 1:
            raise ValueError("limit musi być dodatni")
        self.path, self.limit = path, limit
        self.wait_seconds = 0.0

    async def wait_for_capacity(self) -> None:
        while True:
            now = time.time()
            records = (
                json.loads(self.path.read_text(encoding="utf-8"))
                if self.path.exists()
                else []
            )
            if len(records) >= self.limit:
                raise RuntimeError("Wyczerpano limit wywołań Cohere")
            recent = [t for t in records if now - t < 60]
            if len(recent) < 10:
                return
            started = time.monotonic()
            await asyncio.sleep(max(0.1, 60 - (now - min(recent))))
            self.wait_seconds += time.monotonic() - started

    async def before_attempt(self) -> None:
        await self.wait_for_capacity()
        records = (
            json.loads(self.path.read_text(encoding="utf-8"))
            if self.path.exists()
            else []
        )
        records.append(time.time())
        _write(self.path, records)


async def run_paired(
    *,
    items: Sequence[RetrievalItem],
    config: dict[str, Any],
    output: Path,
    quota_path: Path,
    quota_limit: int,
    retrieve_pool: Callable[[str], Awaitable[list[RetrievedChunk]]],
    client: httpx.AsyncClient,
    test_protocol_validated: bool = False,
) -> dict[str, Any]:
    """Persist each completed question so interruption never repeats it."""
    if config.get("split") != "dev" and not test_protocol_validated:
        raise ValueError("Split test wymaga protokołu z fazy 2")
    if not items:
        raise ValueError("Brak pytań")
    output.parent.mkdir(parents=True, exist_ok=True)
    quota_path.parent.mkdir(parents=True, exist_ok=True)
    lock = quota_path.with_suffix(quota_path.suffix + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise RuntimeError(f"Ledger jest używany: {lock}") from exc
    os.close(fd)
    output_lock = output.with_suffix(output.suffix + ".lock")
    try:
        try:
            output_fd = os.open(
                output_lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
            )
        except FileExistsError as exc:
            raise RuntimeError(f"Przebieg jest używany: {output_lock}") from exc
        os.close(output_fd)
    except BaseException:
        lock.unlink(missing_ok=True)
        raise
    try:
        effective = {
            **config,
            "model": MODEL,
            "pool": 20,
            "k": 8,
            "items_sha256": hashlib.sha256(
                json.dumps(
                    [item.model_dump() for item in items],
                    sort_keys=True,
                    ensure_ascii=False,
                ).encode()
            ).hexdigest(),
        }
        digest = hashlib.sha256(
            json.dumps(effective, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        if output.exists():
            result: dict[str, Any] = json.loads(output.read_text(encoding="utf-8"))
            if result.get("config_sha256") != digest:
                raise ValueError("Konfiguracja wznowienia nie zgadza się z zapisem")
        else:
            result = {"config": effective, "config_sha256": digest, "questions": {}}
            _write(output, result)
        quota = Quota(quota_path, quota_limit)
        for item in items:
            previous = result["questions"].get(item.question_id)
            if previous and previous.get("status") == "ok":
                continue
            started = time.monotonic()
            try:
                chunks = await retrieve_pool(item.question)
            except Exception as exc:
                result["questions"][item.question_id] = {
                    "status": "retrieval_error",
                    "error_type": type(exc).__name__,
                    "retrieval_ms": (time.monotonic() - started) * 1000,
                }
                _write(output, result)
                raise
            retrieval_ms = (time.monotonic() - started) * 1000
            if len(chunks) > 20:
                raise ValueError("Retrieval zwrócił więcej niż 20 fragmentów")
            started = time.monotonic()
            wait_before = quota.wait_seconds
            attempts = 0

            async def before_attempt() -> None:
                nonlocal attempts
                await quota.before_attempt()
                attempts += 1

            try:
                scores = await rerank(
                    item.question,
                    [chunk.text for chunk in chunks],
                    client=client,
                    before_attempt=before_attempt,
                )
            except Exception as exc:
                result["questions"][item.question_id] = {
                    "status": "rerank_error",
                    "error_type": type(exc).__name__,
                    "retrieval_ms": retrieval_ms,
                    "attempts": attempts,
                }
                _write(output, result)
                raise
            rerank_ms = (
                time.monotonic() - started - (quota.wait_seconds - wait_before)
            ) * 1000
            ranked = [chunks[score.index] for score in scores]

            result["questions"][item.question_id] = {
                "status": "ok",
                "retrieval_ms": retrieval_ms,
                "rerank_ms": rerank_ms,
                "attempts": attempts,
                "pool": [asdict(c) for c in chunks],
                "scores": [asdict(s) for s in scores],
                "baseline": _metric(item, chunks[:8]),
                "reranked": _metric(item, ranked[:8]),
                "pool_metrics": _metric(item, chunks),
            }
            _write(output, result)
        result["metrics"] = {
            name: aggregate_rankings(
                [
                    QuestionRanking.model_validate(q[name])
                    for q in result["questions"].values()
                ],
                invalid_excluded=int(config.get("invalid_excluded", 0)),
            ).model_dump(mode="json")
            for name in ("baseline", "reranked", "pool_metrics")
        }
        _write(output, result)
        return result
    finally:
        output_lock.unlink(missing_ok=True)
        lock.unlink(missing_ok=True)
