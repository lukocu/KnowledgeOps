import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.evals import reranking_answers
from app.evals.dataset import DatasetMetadata, EvalItem, LoadedDataset
from app.retrieval import RetrievedChunk
from app.settings import Settings


@pytest.mark.anyio
async def test_answer_run_records_reranking_and_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COHERE_API_KEY", "test")
    item = EvalItem(
        question_id="q",
        split="dev",
        question="q",
        answer="",
        original_is_impossible=True,
        verified_label="verified_unanswerable",
    )
    metadata = DatasetMetadata(
        schema_version=1,
        snapshot_id="s",
        train_json_sha256="h",
        split_seed=1,
        dev_ratio=0.3,
        excluded_conflict_ids=[],
        total_labeled=1,
        ambiguous_count=0,
        active_count=1,
    )
    dataset = LoadedDataset(metadata=metadata, items=[item])
    monkeypatch.setattr(reranking_answers, "make_chat_model", lambda _: object())
    monkeypatch.setattr(
        reranking_answers, "make_judge_model", lambda _: (object(), None)
    )
    monkeypatch.setattr(reranking_answers, "EvalJudge", lambda **_: object())
    monkeypatch.setattr(
        reranking_answers, "build_answer_graph", lambda **kw: kw["rerank_strategy"]
    )
    calls = 0

    async def execute(
        _item: object, *, graph: Any, experiment_trace: dict[str, Any], **_: object
    ) -> object:
        nonlocal calls
        calls += 1
        chunks = [
            RetrievedChunk(
                rank=i + 1,
                score=1.0,
                chunk_id=str(i),
                doc_id=str(i),
                title="",
                headings=[],
                text=str(i),
            )
            for i in range(2)
        ]
        ranked = await graph("q", chunks)
        experiment_trace["graph_sources"] = [c.chunk_id for c in ranked]
        return SimpleNamespace(
            model_dump=lambda **_: {"outcome": "abstained", "latency_ms": 10}
        )

    monkeypatch.setattr(reranking_answers, "execute_item", execute)

    async def response(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 1, "relevance_score": 1},
                    {"index": 0, "relevance_score": 0},
                ],
                "meta": {"billed_units": {"search_units": 1}},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        kwargs: dict[str, Any] = dict(
            dataset=dataset,
            settings=Settings(database_url="postgresql://unused", chunk_set_id="s"),
            pool=object(),
            config={"arm": "reranked", "repeat": 1},
            output=tmp_path / "run.json",
            quota_path=tmp_path / "quota.json",
            quota_limit=10,
            client=client,
        )
        result = await reranking_answers.run_answers(**kwargs)
        assert result["questions"]["q"]["trace"]["graph_sources"] == ["1", "0"]
        assert result["questions"]["q"]["trace"]["attempts"] == 1
        assert result["questions"]["q"]["trace"]["rerank_ms"] >= 0
        assert len(json.loads((tmp_path / "quota.json").read_text())) == 2
        await reranking_answers.run_answers(**kwargs)
        assert calls == 2  # warmup and measured run; resume repeats neither
        result["questions"]["q"] = {
            "execution": {"outcome": "failed", "error": "timeout"}
        }
        kwargs["output"].write_text(json.dumps(result), encoding="utf-8")
        resumed = await reranking_answers.run_answers(**kwargs)
        assert resumed["question_failures"]["q"][0]["execution"]["error"] == "timeout"
        assert resumed["questions"]["q"]["execution"]["outcome"] == "abstained"
        assert calls == 3
        kwargs["config"] = {"arm": "reranked", "repeat": 2}
        with pytest.raises(ValueError, match="Konfiguracja wznowienia"):
            await reranking_answers.run_answers(**kwargs)
