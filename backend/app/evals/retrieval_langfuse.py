"""Eksperymenty ewaluacji wyszukiwania w Langfuse: jeden przebieg na metodę.

Wyniki wyszukiwania są policzone przed publikacją, a zadanie eksperymentu tylko je
oddaje. SDK Langfuse pomija element, którego zadanie zgłosiło błąd, więc
wyszukiwanie wewnątrz zadania mogłoby po cichu zmniejszyć próbę.
"""

import asyncio
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from functools import partial
from typing import Any

from langfuse import Evaluation, Langfuse
from langfuse.api.core.api_error import ApiError
from langfuse.experiment import ExperimentItemResult

from app.evals.dataset import Split
from app.evals.langfuse_eval import _is_not_found
from app.evals.retrieval_artifact import LangfuseRunRef, MethodResult
from app.evals.retrieval_dataset import RetrievalItem
from app.evals.retrieval_metrics import MethodMetrics, QuestionRanking, reciprocal_rank
from app.observability import flush_traces

# Zadanie tylko oddaje gotowy wynik, więc to limit równoległych zapisów w Langfuse.
_PUBLISH_CONCURRENCY = 4
_DESCRIPTION = "KnowledgeOps S-04 retrieval comparison"
# Synchronizacja zbioru to jeden zapis na pytanie, a Langfuse Cloud ogranicza
# liczbę zapytań. SDK ponawia 429 tylko dwa razy. Przerwy sumują się do ok. 2 min.
_RATE_LIMIT_DELAYS_S = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 60.0)


def retrieval_langfuse_dataset_name(split: Split) -> str:
    return f"retrieval/techqa-{split}"


def retrieval_dataset_item_id(split: Split, question_id: str) -> str:
    return f"retrieval_{split}_{question_id}"


def retrieval_experiment_name(
    method: str, split: Split, config_sha256: str, started_at: datetime
) -> str:
    """Czas UTC rozróżnia powtórzone przebiegi tej samej konfiguracji."""
    stamp = started_at.strftime("%Y%m%dT%H%M%SZ")
    return f"retrieval-{method}-{split}-{config_sha256[:8]}-{stamp}"


def build_item_evaluations(ranking: QuestionRanking) -> list[Evaluation]:
    evaluations = [
        Evaluation(name=f"{measure}@{k}", value=float(hit))
        for measure, hits in (
            ("recall_chunks", ranking.hits_chunks),
            ("recall_docs", ranking.hits_docs),
        )
        for k, hit in hits.items()
    ]
    evaluations.append(
        Evaluation(name="mrr_docs", value=reciprocal_rank(ranking.doc_rank))
    )
    return evaluations


def build_method_run_evaluations(metrics: MethodMetrics) -> list[Evaluation]:
    comment = f"n={metrics.n}, invalid_excluded={metrics.invalid_excluded}"
    evaluations = [
        Evaluation(name=f"{measure}@{k}", value=value, comment=comment)
        for measure, values in (
            ("recall_chunks", metrics.recall_chunks),
            ("recall_docs", metrics.recall_docs),
        )
        for k, value in values.items()
    ]
    evaluations.append(
        Evaluation(name="mrr_docs", value=metrics.mrr_docs, comment=comment)
    )
    return evaluations


def _retry_rate_limited[T](call: Callable[[], T]) -> T:
    """Ponawia wywołanie tylko po 429; inne błędy i ostatni 429 przechodzą dalej."""
    for delay in _RATE_LIMIT_DELAYS_S:
        try:
            return call()
        except ApiError as error:
            if error.status_code != 429:
                raise
            time.sleep(delay)
    return call()


def sync_retrieval_dataset(
    client: Langfuse,
    *,
    split: Split,
    items: Sequence[RetrievalItem],
    dataset_metadata: dict[str, Any],
) -> list[Any]:
    """Idempotentnie synchronizuje zbiór splitu i zwraca elementy w kolejności."""
    if any(item.split != split for item in items):
        raise ValueError(f"Do zbioru {split} trafiają tylko pytania tego splitu")
    name = retrieval_langfuse_dataset_name(split)
    try:
        _retry_rate_limited(lambda: client.get_dataset(name))
    except Exception as exc:
        if not _is_not_found(exc):
            raise
        client.create_dataset(
            name=name, description=_DESCRIPTION, metadata=dataset_metadata
        )

    def _upsert(item: RetrievalItem) -> None:
        client.create_dataset_item(
            dataset_name=name,
            id=retrieval_dataset_item_id(split, item.question_id),
            input={
                "question_id": item.question_id,
                "question": item.question,
                "split": item.split,
            },
            expected_output={"gold_doc_id": item.gold_doc_id},
            metadata={
                "question_id": item.question_id,
                "split": item.split,
                "gold_doc_id": item.gold_doc_id,
                "gold_review": item.gold_review,
            },
        )

    for item in items:
        _retry_rate_limited(partial(_upsert, item))

    dataset = _retry_rate_limited(lambda: client.get_dataset(name))
    by_id = {entry.id: entry for entry in dataset.items}
    selected = [retrieval_dataset_item_id(split, item.question_id) for item in items]
    missing = [item_id for item_id in selected if item_id not in by_id]
    if missing:
        raise RuntimeError(
            f"Po synchronizacji datasetu {name!r} brakuje"
            f" {len(missing)}/{len(selected)} elementów: {', '.join(missing[:5])}"
        )
    return [by_id[item_id] for item_id in selected]


async def _publish_method(
    client: Langfuse,
    *,
    split: Split,
    data: list[Any],
    result: MethodResult,
    run_name: str,
    metadata: dict[str, Any],
) -> LangfuseRunRef:
    rankings = {
        retrieval_dataset_item_id(split, ranking.question_id): ranking
        for ranking in result.items
    }

    async def _task(*, item: Any, **kwargs: Any) -> dict[str, Any]:
        del kwargs
        return rankings[item.id].model_dump(mode="json")

    def _item_evaluator(
        *,
        input: Any,
        output: Any,
        expected_output: Any,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> list[Evaluation]:
        del input, expected_output, metadata, kwargs
        return build_item_evaluations(QuestionRanking.model_validate(output))

    def _run_evaluator(
        *, item_results: list[ExperimentItemResult], **kwargs: Any
    ) -> list[Evaluation]:
        del item_results, kwargs
        return build_method_run_evaluations(result.metrics)

    experiment = await client._run_experiment_async(
        name=retrieval_langfuse_dataset_name(split),
        run_name=run_name,
        description=f"{_DESCRIPTION}: {result.method} ({split})",
        data=data,
        task=_task,
        evaluators=[_item_evaluator],
        composite_evaluator=None,
        run_evaluators=[_run_evaluator],
        max_concurrency=_PUBLISH_CONCURRENCY,
        metadata=metadata,
    )
    await asyncio.to_thread(flush_traces)

    published = sum(1 for entry in experiment.item_results if entry.evaluations)
    if published != len(data):
        raise RuntimeError(
            f"Eksperyment {run_name} zapisał {published}/{len(data)} elementów"
            " z ocenami"
        )
    return LangfuseRunRef(
        experiment_name=run_name,
        experiment_id=experiment.experiment_id,
        url=experiment.experiment_url,
    )


async def publish_retrieval_experiments(
    client: Langfuse,
    *,
    split: Split,
    items: Sequence[RetrievalItem],
    results: Sequence[MethodResult],
    config_sha256: str,
    started_at: datetime,
    metadata: dict[str, Any],
    dataset_metadata: dict[str, Any],
) -> dict[str, LangfuseRunRef]:
    """Jeden eksperyment na metodę, z wynikami pozycji i średnimi przebiegu."""
    data = await asyncio.to_thread(
        sync_retrieval_dataset,
        client,
        split=split,
        items=items,
        dataset_metadata=dataset_metadata,
    )
    references: dict[str, LangfuseRunRef] = {}
    for result in results:
        references[result.method] = await _publish_method(
            client,
            split=split,
            data=data,
            result=result,
            run_name=retrieval_experiment_name(
                result.method, split, config_sha256, started_at
            ),
            metadata={
                **metadata,
                "method": result.method,
                "n": result.metrics.n,
                "invalid_excluded": result.metrics.invalid_excluded,
            },
        )
    return references
