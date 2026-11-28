"""Eksperyment Langfuse przebiegu ewaluacji audytu (`_run_experiment_async`).

Audyt wykonuje się wewnątrz zadania eksperymentu, więc ślad grafu należy do
elementu datasetu. `max_concurrency=1`, bo mierzony jest czas pojedynczego audytu.
SDK pomija element, którego zadanie zgłosiło błąd; runner oznacza wtedy przebieg
jako niepełny.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

from langfuse import Evaluation, Langfuse
from langfuse.experiment import ExperimentItemResult
from pydantic import BaseModel, ConfigDict

from app.evals.audit_dataset import AuditEvalItem
from app.evals.audit_metrics import (
    CLAIM_CATEGORIES,
    NOTE_CATEGORIES,
    AuditCaseExecution,
    AuditRunMetrics,
    CaseScore,
    score_case,
)
from app.evals.dataset import Split
from app.evals.langfuse_eval import _is_not_found
from app.observability import flush_traces

_DESCRIPTION = "KnowledgeOps S-11 audit evaluation"


class AuditLangfuseRef(BaseModel):
    """Odnośnik do eksperymentu zapisanego w Langfuse."""

    model_config = ConfigDict(frozen=True)

    dataset_name: str
    experiment_name: str
    experiment_id: str | None
    url: str | None


@dataclass(frozen=True)
class AuditTaskResult:
    """Wynik jednego przypadku potrzebny eksperymentowi."""

    execution: AuditCaseExecution
    fallback_calls: int
    output: dict[str, Any]


@dataclass(frozen=True)
class AuditRunSummary:
    metrics: AuditRunMetrics
    fallback_count: int
    valid: bool


def audit_langfuse_dataset_name(split: Split) -> str:
    return f"knowledgeops/audit-eval-{split}"


def audit_dataset_item_id(split: Split, item_id: str) -> str:
    return f"audit_{split}_{item_id}"


def build_audit_item_evaluations(
    score: CaseScore, *, fallback_calls: int
) -> list[Evaluation]:
    correct = sum(1 for claim in score.claims if claim.outcome == claim.expected)
    outcomes = [(claim.expected, claim.outcome) for claim in score.claims]
    values: list[tuple[str, float, str | None]] = [
        ("execution_ok", float(not score.audit_failed), None),
        (
            "note_correct",
            float(score.note_outcome == score.expected_note),
            f"expected={score.expected_note}, outcome={score.note_outcome}",
        ),
        (
            "claim_agreement",
            correct / len(score.claims),
            f"{correct}/{len(score.claims)}",
        ),
        (
            "missing_claims",
            float(sum(1 for _, outcome in outcomes if outcome == "missing")),
            None,
        ),
        ("extra_claims", float(len(score.extra_claim_indexes)), None),
        ("claim_errors", float(len(score.error_claim_indexes)), None),
        (
            "claim_insufficient_as_contradiction",
            float(outcomes.count(("insufficient", "contradicted"))),
            None,
        ),
        (
            "claim_contradiction_as_insufficient",
            float(outcomes.count(("contradicted", "insufficient"))),
            None,
        ),
        ("retrieval_fallback_claims", float(fallback_calls), None),
        ("latency_ms", score.latency_ms, None),
    ]
    return [
        Evaluation(name=name, value=value, comment=comment)
        for name, value, comment in values
    ]


def build_audit_run_evaluations(summary: AuditRunSummary) -> list[Evaluation]:
    metrics = summary.metrics
    agreements = [
        ("claim_agreement", metrics.claim_agreement),
        ("note_agreement", metrics.note_agreement),
        *(
            (f"claim_agreement_{name}", metrics.claim_categories[name].agreement)
            for name in CLAIM_CATEGORIES
        ),
        *(
            (f"note_agreement_{name}", metrics.note_categories[name].agreement)
            for name in NOTE_CATEGORIES
        ),
    ]
    evaluations = [
        Evaluation(
            name=name,
            value=agreement.value,
            comment=f"{agreement.correct}/{agreement.total}",
        )
        for name, agreement in agreements
        if agreement.value is not None
    ]
    counts: list[tuple[str, float | None]] = [
        (
            "claim_insufficient_as_contradiction",
            metrics.claim_confusion.insufficient_as_contradiction,
        ),
        (
            "claim_contradiction_as_insufficient",
            metrics.claim_confusion.contradiction_as_insufficient,
        ),
        (
            "note_insufficient_as_contradiction",
            metrics.note_confusion.insufficient_as_contradiction,
        ),
        (
            "note_contradiction_as_insufficient",
            metrics.note_confusion.contradiction_as_insufficient,
        ),
        ("missing_expected_claims", metrics.missing_expected_claims),
        ("extra_claims", metrics.extra_claims),
        ("audits_without_claims", metrics.audits_without_claims),
        ("failed_audits", metrics.errors.failed_audits),
        ("expected_claims_as_error", metrics.errors.expected_claims_as_error),
        ("notes_as_error", metrics.errors.notes_as_error),
        ("latency_median_ms", metrics.latency_median_ms),
        ("latency_p95_ms", metrics.latency_p95_ms),
        ("retrieval_fallback_count", summary.fallback_count),
        ("run_valid", int(summary.valid)),
    ]
    evaluations.extend(
        Evaluation(name=name, value=float(value), comment=f"n={metrics.n_cases}")
        for name, value in counts
        if value is not None
    )
    return evaluations


def sync_audit_dataset(
    client: Langfuse,
    *,
    split: Split,
    items: Sequence[AuditEvalItem],
    dataset_metadata: dict[str, Any],
) -> list[Any]:
    """Idempotentnie synchronizuje dataset splitu i zwraca elementy w kolejności."""
    name = audit_langfuse_dataset_name(split)
    try:
        client.get_dataset(name)
    except Exception as exc:
        if not _is_not_found(exc):
            raise
        client.create_dataset(
            name=name, description=_DESCRIPTION, metadata=dataset_metadata
        )

    for item in items:
        client.create_dataset_item(
            dataset_name=name,
            id=audit_dataset_item_id(split, item.id),
            input={
                "id": item.id,
                "case_description": item.case_description,
                "resolution_note": item.resolution_note,
            },
            expected_output={
                "note_verdict": item.expected_note_verdict,
                "claims": [claim.model_dump(mode="json") for claim in item.claims],
            },
            metadata={
                "id": item.id,
                "split": split,
                "source_question_id": item.source_question_id,
                "doc_ids": list(item.doc_ids),
            },
        )

    dataset = client.get_dataset(name)
    by_id = {entry.id: entry for entry in dataset.items}
    selected = [audit_dataset_item_id(split, item.id) for item in items]
    missing = [item_id for item_id in selected if item_id not in by_id]
    if missing:
        raise RuntimeError(
            f"Po synchronizacji datasetu {name!r} brakuje"
            f" {len(missing)}/{len(selected)} elementów: {', '.join(missing[:5])}"
        )
    return [by_id[item_id] for item_id in selected]


async def run_audit_langfuse_experiment(
    *,
    client: Langfuse,
    split: Split,
    run_name: str,
    items: Sequence[AuditEvalItem],
    execute_fn: Callable[[AuditEvalItem], Awaitable[AuditTaskResult]],
    summary_fn: Callable[[], AuditRunSummary],
    metadata: dict[str, Any],
    dataset_metadata: dict[str, Any],
) -> AuditLangfuseRef:
    """Wykonuje przypadki jako eksperyment z ocenami przypadków i przebiegu."""
    data = await asyncio.to_thread(
        partial(
            sync_audit_dataset,
            client,
            split=split,
            items=items,
            dataset_metadata=dataset_metadata,
        )
    )
    items_by_ds_id = {audit_dataset_item_id(split, item.id): item for item in items}
    items_by_id = {item.id: item for item in items}
    results: dict[str, AuditTaskResult] = {}

    async def _task(*, item: Any, **kwargs: Any) -> dict[str, Any]:
        del kwargs
        eval_item = items_by_ds_id[item.id]
        result = await execute_fn(eval_item)
        results[eval_item.id] = result
        return result.output

    def _item_evaluator(
        *,
        input: Any,
        output: Any,
        expected_output: Any,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> list[Evaluation]:
        del output, expected_output, metadata, kwargs
        item_id = input["id"]
        result = results[item_id]
        return build_audit_item_evaluations(
            score_case(items_by_id[item_id], result.execution),
            fallback_calls=result.fallback_calls,
        )

    def _run_evaluator(
        *, item_results: list[ExperimentItemResult], **kwargs: Any
    ) -> list[Evaluation]:
        del item_results, kwargs
        return build_audit_run_evaluations(summary_fn())

    dataset_name = audit_langfuse_dataset_name(split)
    experiment = await client._run_experiment_async(
        name=dataset_name,
        run_name=run_name,
        description=f"{_DESCRIPTION} ({split})",
        data=data,
        task=_task,
        evaluators=[_item_evaluator],
        composite_evaluator=None,
        run_evaluators=[_run_evaluator],
        max_concurrency=1,
        metadata=metadata,
    )
    await asyncio.to_thread(flush_traces)
    return AuditLangfuseRef(
        dataset_name=dataset_name,
        experiment_name=run_name,
        experiment_id=experiment.experiment_id,
        url=experiment.experiment_url,
    )
