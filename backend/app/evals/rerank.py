"""Cohere reranking for offline evaluation."""

import asyncio
import math
import os
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

MODEL = "rerank-v4.0-fast"


@dataclass(frozen=True)
class ScoredIndex:
    index: int
    score: float


class RerankError(RuntimeError):
    pass


async def rerank(
    query: str,
    documents: Sequence[str],
    *,
    client: httpx.AsyncClient,
    before_attempt: Callable[[], Awaitable[None]],
    retries: int = 2,
    timeout: float = 30.0,
    telemetry: dict[str, Any] | None = None,
) -> list[ScoredIndex]:
    """Score every input; ties retain the original retrieval order."""
    if not documents:
        return []
    key = os.environ.get("COHERE_API_KEY")
    if not key:
        raise RerankError("Brak COHERE_API_KEY w środowisku")
    response = None
    for attempt in range(retries + 1):
        await before_attempt()
        try:
            response = await client.post(
                "https://api.cohere.com/v2/rerank",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": MODEL,
                    "query": query,
                    "documents": list(documents),
                    "top_n": len(documents),
                },
                timeout=timeout,
            )
            if response.status_code != 429 and response.status_code < 500:
                response.raise_for_status()
                break
            response.raise_for_status()
        except (
            httpx.TimeoutException,
            httpx.TransportError,
            httpx.HTTPStatusError,
        ) as exc:
            transient = (
                not isinstance(exc, httpx.HTTPStatusError)
                or exc.response.status_code == 429
                or exc.response.status_code >= 500
            )
            if not transient or attempt == retries:
                raise RerankError(f"Błąd Cohere: {type(exc).__name__}") from exc
            await asyncio.sleep(2**attempt)
    assert response is not None
    try:
        payload = response.json()
        rows = payload["results"]
        if not isinstance(rows, list) or len(rows) != len(documents):
            raise ValueError("niekompletne wyniki")
        scores = []
        for row in rows:
            index, score = row["index"], row["relevance_score"]
            if type(index) is not int or not 0 <= index < len(documents):
                raise ValueError("niepoprawny indeks")
            if (
                isinstance(score, bool)
                or not isinstance(score, (int, float))
                or not math.isfinite(score)
            ):
                raise ValueError("niepoprawna punktacja")
            scores.append(ScoredIndex(index=index, score=float(score)))
        if len({item.index for item in scores}) != len(documents):
            raise ValueError("powtórzony indeks")
    except (KeyError, TypeError, ValueError) as exc:
        raise RerankError("Niepoprawna odpowiedź Cohere") from exc
    if telemetry is not None:
        telemetry["meta"] = payload.get("meta", {})
    return sorted(scores, key=lambda item: (-item.score, item.index))
