import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.evals.reranking_runner import run_paired
from app.evals.retrieval_dataset import RetrievalItem
from app.retrieval import RetrievedChunk


@pytest.mark.anyio
async def test_paired_run_and_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COHERE_API_KEY", "test")
    calls = 0

    async def pool(query: str) -> list[RetrievedChunk]:
        nonlocal calls
        calls += 1
        return [
            RetrievedChunk(
                rank=i + 1,
                score=1 / (i + 1),
                chunk_id=str(i),
                doc_id=str(i),
                title="",
                headings=[],
                text=str(i),
            )
            for i in range(10)
        ]

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"results": [{"index": i, "relevance_score": i} for i in range(10)]},
        )

    item = RetrievalItem(
        question_id="q", split="dev", gold_doc_id="9", question="q", answer="a"
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        kwargs: dict[str, Any] = dict(
            items=[item],
            config={"split": "dev"},
            output=tmp_path / "run.json",
            quota_path=tmp_path / "quota.json",
            quota_limit=10,
            retrieve_pool=pool,
            client=client,
        )
        result = await run_paired(**kwargs)
        assert result["questions"]["q"]["baseline"]["hits_chunks"]["8"] is False
        assert result["questions"]["q"]["reranked"]["hits_chunks"]["8"] is True
        assert await run_paired(**kwargs) == result
        assert calls == 1
        assert len(json.loads((tmp_path / "quota.json").read_text())) == 1
        assert result["questions"]["q"]["attempts"] == 1
        kwargs["config"] = {"split": "dev", "changed": True}
        with pytest.raises(ValueError, match="Konfiguracja wznowienia"):
            await run_paired(**kwargs)
        kwargs["config"] = {"split": "test"}
        with pytest.raises(ValueError):
            await run_paired(**kwargs)
