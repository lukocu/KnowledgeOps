"""Conservative decision rule for the frozen reranking experiment."""

import json
from dataclasses import dataclass
from typing import Any, Literal

from app.evals.metrics import EvalItemExecution, aggregate_run, percentile

Verdict = Literal["inconclusive", "keep_hybrid", "consider_deployment"]


@dataclass(frozen=True)
class DecisionEvidence:
    """Inputs are None when the corresponding evidence is incomplete."""

    paired_questions: int | None
    net_hits: int | None
    confirmed_regressions: int | None
    reranked_graph_p95_ms: tuple[float, float] | None
    answers_complete: bool
    review_complete: bool


def decide(evidence: DecisionEvidence) -> Verdict:
    """Apply the pre-registered rule; missing data cannot produce a verdict."""
    import math

    p95 = evidence.reranked_graph_p95_ms
    if (
        evidence.paired_questions != 413
        or evidence.net_hits is None
        or not -413 <= evidence.net_hits <= 413
        or evidence.confirmed_regressions is None
        or evidence.confirmed_regressions < 0
        or p95 is None
        or len(p95) != 2
        or any(not math.isfinite(value) or value < 0 for value in p95)
        or not evidence.answers_complete
        or not evidence.review_complete
    ):
        return "inconclusive"
    if (
        evidence.net_hits < 9
        or evidence.confirmed_regressions > 0
        or any(value >= 10_000 for value in p95)
    ):
        return "keep_hybrid"
    return "consider_deployment"


def retrieval_summary(run: dict[str, Any]) -> dict[str, Any]:
    """Summarize only complete paired observations; never impute failed runs."""
    rows = run.get("questions", {})
    valid = [q for q in rows.values() if q.get("status") == "ok"]
    hits = [
        (
            q["baseline"]["hits_chunks"]["8"],
            q["reranked"]["hits_chunks"]["8"],
        )
        for q in valid
    ]
    gained = sum(not baseline and reranked for baseline, reranked in hits)
    lost = sum(baseline and not reranked for baseline, reranked in hits)
    times = [float(q["rerank_ms"]) for q in valid if "rerank_ms" in q]
    return {
        "total": len(rows),
        "paired": len(valid),
        "errors": len(rows) - len(valid),
        "baseline_hits": sum(b for b, _ in hits),
        "reranked_hits": sum(r for _, r in hits),
        "gained": gained,
        "lost": lost,
        "net_hits": gained - lost,
        "rerank_p50_ms": percentile(times, 50),
        "rerank_p95_ms": percentile(times, 95),
        "attempts": sum(int(q.get("attempts", 0)) for q in rows.values()),
        "metrics": run.get("metrics"),
    }


def answer_summary(run: dict[str, Any]) -> dict[str, Any]:
    """Keep the per-repeat denominators, usage, failures and timings visible."""
    rows = list(run.get("questions", {}).values())
    executions = [
        EvalItemExecution.model_validate(row["execution"])
        for row in rows
        if row.get("execution", {}).get("outcome") != "failed"
    ]
    summary = aggregate_run(executions).model_dump(mode="json")
    rerank_times = [
        float(row["trace"]["rerank_ms"])
        for row in rows
        if row.get("trace", {}).get("rerank_ms") is not None
    ]
    usage: dict[str, dict[str, int]] = {}
    for field in ("chat_usage", "judge_usage"):
        usage[field] = {
            token: sum(
                int((row.get("execution", {}).get(field) or {}).get(token, 0))
                for row in rows
            )
            for token in ("input_tokens", "output_tokens", "total_tokens")
        }
    return {
        **summary,
        "n_recorded": len(rows),
        "n_failed": len(rows) - len(executions),
        "n_fallbacks": sum(
            bool(
                (row.get("execution", {}).get("retrieval") or {}).get("fallback_reason")
            )
            for row in rows
        ),
        "rerank_p50_ms": percentile(rerank_times, 50),
        "rerank_p95_ms": percentile(rerank_times, 95),
        "attempts": sum(int(row.get("trace", {}).get("attempts", 0)) for row in rows),
        "usage": usage,
    }


def render_report(
    retrieval: dict[str, Any],
    answers: list[dict[str, Any]],
    *,
    confirmed_regressions: int | None = None,
    review_complete: bool = False,
) -> str:
    """Render provisional results, explicitly retaining unknowns in the verdict."""
    ret = retrieval_summary(retrieval)
    arms: dict[tuple[str, int], tuple[dict[str, Any], dict[str, Any]]] = {}
    for run in answers:
        cfg = run.get("config", {})
        key = (cfg.get("arm"), cfg.get("repeat"))
        if key in arms or key not in {
            ("baseline", 1),
            ("baseline", 2),
            ("reranked", 1),
            ("reranked", 2),
        }:
            raise ValueError("Powtórzone albo nieznane ramię przebiegu")
        arms[key] = (run, answer_summary(run))

    ids = [set(run.get("questions", {})) for run, _ in arms.values()]
    complete = (
        len(arms) == 4
        and all(len(value) == 114 for value in ids)
        and all(value == ids[0] for value in ids)
        and all(
            summary["n_failed"] == 0
            and summary["n_fallbacks"] == 0
            and summary["n_judge_failed"] == 0
            for _, summary in arms.values()
        )
    )
    p95 = [
        arms[key][1]["latency_p95_ms"]
        for key in (("reranked", 1), ("reranked", 2))
        if key in arms
    ]
    p95_pair = (
        (float(p95[0]), float(p95[1]))
        if len(p95) == 2 and all(v is not None for v in p95)
        else None
    )
    result = decide(
        DecisionEvidence(
            ret["paired"] if ret["total"] == 413 and ret["errors"] == 0 else None,
            ret["net_hits"],
            confirmed_regressions,
            p95_pair,
            complete,
            review_complete,
        )
    )
    lines = [
        "# Eksperyment rerankingu — raport testowy",
        "",
        f"**Werdykt: `{result}`.**",
        "",
        "## Wyszukiwanie",
        "",
        f"Sparowane: {ret['paired']}/{ret['total']}; błędy: {ret['errors']}. "
        f"Trafienia baseline/rerank: {ret['baseline_hits']}/{ret['reranked_hits']}; "
        f"zyski/straty: {ret['gained']}/{ret['lost']}; netto: {ret['net_hits']}.",
        f"Rerank p50/p95: {ret['rerank_p50_ms']}/{ret['rerank_p95_ms']} ms; "
        f"zapisane próby ostatnich podejść: {ret['attempts']}.",
        "",
        "Metryki recall@8, MRR i zasięg puli@20:",
        "",
        "```json",
        json.dumps(ret["metrics"], ensure_ascii=False, indent=2),
        "```",
        "",
        "## Odpowiedzi — oddzielne powtórzenia",
        "",
    ]
    for (arm, repeat), (_, summary) in sorted(arms.items()):
        lines.extend(
            [
                f"### {arm}, powtórzenie {repeat}",
                "",
                "```json",
                json.dumps(summary, ensure_ascii=False, indent=2),
                "```",
                "",
            ]
        )
    lines.extend(
        [
            "## Przegląd i ograniczenia",
            "",
            f"Przegląd dowodów kompletny: {review_complete}; "
            f"potwierdzone regresje: {confirmed_regressions}.",
            "Brak pełnego przeglądu lub danych oznacza wynik nierozstrzygnięty.",
            "Koszt Cohere Trial: 0 USD. Liczba prób nie jest liczbą "
            "jednostek rozliczeniowych; "
            "jednostki i koszt generowania oraz sędziego wymagają danych dostawców.",
            "Cena płatnego Rerank 4 Fast: nieustalona; "
            "[cennik Cohere](https://cohere.com/pricing), sprawdzono 2026-11-30. "
            "Opóźnienie Trial nie gwarantuje opóźnienia płatnego API ani UI.",
            "",
        ]
    )
    return "\n".join(lines)
