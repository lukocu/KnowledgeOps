import httpx
import pytest

from app.evals.rerank import RerankError, rerank


@pytest.mark.anyio
async def test_scores_and_ties(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COHERE_API_KEY", "test")
    calls = 0

    async def count() -> None:
        nonlocal calls
        calls += 1

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": i, "relevance_score": 1 if i in (3, 5) else 0}
                    for i in reversed(range(20))
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        scores = await rerank(
            "q", [str(i) for i in range(20)], client=client, before_attempt=count
        )
        assert [s.index for s in scores[:8]] == [3, 5, 0, 1, 2, 4, 6, 7]
        assert await rerank("q", [], client=client, before_attempt=count) == []
    assert calls == 1


@pytest.mark.anyio
async def test_short_pool_and_retry_accounting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COHERE_API_KEY", "test")
    attempts = 0

    async def count() -> None:
        nonlocal attempts
        attempts += 1

    async def no_sleep(delay: float) -> None:
        pass

    monkeypatch.setattr("app.evals.rerank.asyncio.sleep", no_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        if attempts == 1:
            return httpx.Response(503)
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 1, "relevance_score": 0.8},
                    {"index": 0, "relevance_score": 0.2},
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        scores = await rerank("q", ["a", "b"], client=client, before_attempt=count)
    assert [score.index for score in scores] == [1, 0]
    assert attempts == 2


@pytest.mark.anyio
async def test_invalid_and_failed_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COHERE_API_KEY", "test")
    calls = 0

    async def count() -> None:
        nonlocal calls
        calls += 1

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 0, "relevance_score": 1},
                    {"index": 0, "relevance_score": 0},
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(RerankError):
            await rerank("q", ["one", "two"], client=client, before_attempt=count)
    assert calls == 1
