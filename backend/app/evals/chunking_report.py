"""Dowody i raport porównania chunkingu (S-12).

Każdy wariant ma osobną bazę, więc operator podaje adres bazy dla każdego zestawu.
Z bazy czytane są tylko długości i liczby fragmentów; format surowego zapisu
przebiegu się nie zmienia.
"""

import json
import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter

from app.evals.chunking_decision import (
    ChunkingDecision,
    DevEvidence,
    freeze_decision,
    load_decision,
)
from app.evals.metrics import EvalItemExecution, TokenUsage, evaluate_citation_support
from app.evals.retrieval_artifact import RetrievalRunArtifact, load_retrieval_run
from app.evals.retrieval_usage import count_fallbacks
from app.evals.runner import EvalRunArtifact
from app.techqa.chunking import LLM_VARIANTS
from app.techqa.subset import load_subset

DEFAULT_PRICES_PATH = Path("evals/chunking/prices.json")
BUDGET_CHARS = 12_000
_METHOD = "hybrid"
_K = 8
_NO_PRICE = "brak ceny"
_NO_DATA = "brak danych"


class ModelPrice(BaseModel):
    """Cena modelu wpisana przez operatora ze strony dostawcy."""

    model_config = ConfigDict(extra="forbid")

    input_usd_per_1m: float = Field(ge=0)
    output_usd_per_1m: float = Field(ge=0)
    source_url: HttpUrl
    checked_at: str = Field(min_length=1)


class BuildFacts(BaseModel):
    """Fakty o budowie wariantu, których nie ma ani w bazie, ani w przebiegach."""

    model_config = ConfigDict(extra="forbid")

    usage_path: Path | None = None  # `build-usage.json`; tylko warianty z LLM
    embedding_seconds: float | None = Field(default=None, ge=0)


@dataclass(frozen=True)
class SetStats:
    """Co baza wariantu mówi o zestawie fragmentów z przebiegu."""

    lengths: dict[str, int]  # długości `chunks.text` uszeregowanych fragmentów
    chunk_count: int
    median_length: float
    subset_sha256: str | None


def budget_hit(
    chunk_ids: Sequence[str],
    doc_ids: Sequence[str],
    gold: str,
    lengths: Mapping[str, int],
    budget: int = BUDGET_CHARS,
) -> bool:
    """Czy złoty dokument jest wśród fragmentów, które mieszczą się w budżecie.

    Pierwszy fragment wchodzi zawsze. Pierwszy, który się nie mieści, kończy listę.
    """
    used = 0
    for index, (chunk_id, doc_id) in enumerate(zip(chunk_ids, doc_ids, strict=True)):
        size = lengths[chunk_id]
        if index and used + size > budget:
            break
        used += size
        if doc_id == gold:
            return True
    return False


def _budget_hits(run: RetrievalRunArtifact, lengths: Mapping[str, int]) -> int:
    return sum(
        budget_hit(item.chunk_ids, item.doc_ids, item.gold_doc_id, lengths)
        for item in run.result.method_result(_METHOD).items
    )


def _doc_hits(run: RetrievalRunArtifact) -> dict[str, bool]:
    return {
        item.question_id: item.hits_docs[_K]
        for item in run.result.method_result(_METHOD).items
    }


def read_set_stats(url: str, run: RetrievalRunArtifact) -> SetStats:
    config = run.result.config
    ids = sorted(
        {
            chunk_id
            for item in run.result.method_result(_METHOD).items
            for chunk_id in item.chunk_ids
        }
    )
    with psycopg.connect(url, connect_timeout=5) as conn:
        state = conn.execute(
            "SELECT state_sha256 FROM chunk_sets WHERE id = %s",
            (config.chunk_set_id,),
        ).fetchone()
        if state is None or state[0] != config.chunk_set_state_sha256:
            raise ValueError(
                f"Stan zestawu {config.chunk_set_id} w bazie różni się od przebiegu"
            )
        rows = conn.execute(
            "SELECT id, length(text) FROM chunks "
            "WHERE chunk_set_id = %s AND id = ANY(%s)",
            (config.chunk_set_id, ids),
        ).fetchall()
        totals = conn.execute(
            "SELECT count(*), percentile_cont(0.5) WITHIN GROUP "
            "(ORDER BY length(text)) FROM chunks WHERE chunk_set_id = %s",
            (config.chunk_set_id,),
        ).fetchone()
        subset = conn.execute(
            "SELECT subset_sha256 FROM snapshots WHERE id = %s", (config.snapshot_id,)
        ).fetchone()
    lengths = {str(row[0]): int(row[1]) for row in rows}
    if len(lengths) != len(ids):
        raise ValueError("Baza nie zawiera wszystkich fragmentów przebiegu")
    if totals is None or not totals[0]:
        raise ValueError(f"Brak fragmentów zestawu {config.chunk_set_id} w bazie")
    return SetStats(
        lengths=lengths,
        chunk_count=int(totals[0]),
        median_length=float(totals[1]),
        subset_sha256=None if subset is None else subset[0],
    )


def load_answer(path: Path) -> EvalRunArtifact:
    return EvalRunArtifact.model_validate_json(path.read_text(encoding="utf-8"))


def question_usage(
    item: EvalItemExecution,
) -> tuple[TokenUsage | None, TokenUsage | None]:
    """Tokeny `(odpowiedź, sędzia)` jednego pytania; `None` to brak danych.

    Zero oznacza, że modelu nie wołano: brak trafień kończy graf przed pierwszym
    wywołaniem, a sędzia ocenia tylko odpowiedzi.
    """
    chat = item.chat_usage
    if chat is None and item.abstention_reason == "no_hits":
        chat = TokenUsage()
    judge = item.judge_usage if item.outcome == "answered" else TokenUsage()
    return chat, judge


def citation_support(answer: EvalRunArtifact) -> tuple[int, int]:
    """`(wsparte tezy, ocenione tezy)` na pytaniach odpowiadalnych."""
    counts = [
        support
        for item in answer.items
        if item.verified_label == "answerable_in_corpus"
        and (support := evaluate_citation_support(item)) is not None
    ]
    return sum(c[0] for c in counts), sum(c[1] for c in counts)


def _database_url(databases: Mapping[str, str], chunk_set_id: str) -> str:
    if chunk_set_id not in databases:
        raise ValueError(f"Brak adresu bazy dla zestawu {chunk_set_id}")
    return databases[chunk_set_id]


def load_databases(path: Path) -> dict[str, str]:
    return TypeAdapter(dict[str, str]).validate_json(path.read_text(encoding="utf-8"))


def _require_same(values: Sequence[Any], message: str) -> None:
    if any(value != values[0] for value in values[1:]):
        raise ValueError(message)


def _check_comparable(
    runs: Sequence[RetrievalRunArtifact], answers: Sequence[EvalRunArtifact]
) -> None:
    """Warianty mogą różnić się tylko zestawem fragmentów."""
    _require_same(
        [r.result.config.dataset_sha256 for r in runs],
        "Przebiegi dotyczą różnych zbiorów pytań",
    )
    _require_same(
        [
            {
                (i.question_id, i.gold_doc_id)
                for i in r.result.method_result(_METHOD).items
            }
            for r in runs
        ],
        "Przebiegi mają różne pytania lub złote dokumenty",
    )
    _require_same(
        [
            (
                r.result.config.embedding_config_sha256,
                r.result.config.retrieval_params,
                r.result.config.methods,
                r.result.config.ks,
            )
            for r in runs
        ],
        "Przebiegi wyszukiwania mają różną konfigurację",
    )
    _require_same(
        [
            (a.dataset, {(i.question_id, i.verified_label) for i in a.items})
            for a in answers
        ],
        "Przebiegi odpowiedzi mają różne pytania",
    )
    _require_same(
        [
            (
                a.config.chat_model,
                a.config.chat_reasoning_effort,
                a.config.judge_model_info,
                a.config.k,
                a.config.embedding_config_id,
                a.config.answer_prompt_versions,
                a.config.judge_prompt_versions,
            )
            for a in answers
        ],
        "Przebiegi odpowiedzi mają różną konfigurację",
    )


def _dev_evidence(
    run: RetrievalRunArtifact,
    answer: EvalRunArtifact,
    stats: SetStats,
    *,
    retrieval_path: Path,
    answer_path: Path,
) -> DevEvidence:
    chunk_set_id = run.result.config.chunk_set_id
    repro = answer.config.repro_info
    if run.result.split != "dev" or answer.config.split != "dev":
        raise ValueError("Wybór wariantu wymaga przebiegów dev")
    if answer.config.limit is not None:
        raise ValueError(f"Przebieg odpowiedzi {answer_path} użył --limit")
    if answer.config.retrieval_method != _METHOD or answer.config.k != _K:
        raise ValueError("Ewaluacja odpowiedzi wymaga hybrid i k=8")
    if count_fallbacks([item.retrieval for item in answer.items]):
        raise ValueError(f"Przebieg odpowiedzi {answer_path} spadł do BM25")
    if chunk_set_id != repro.chunk_set_id:
        raise ValueError("Przebiegi dotyczą różnych zestawów")
    if run.result.config.chunk_set_state_sha256 != repro.state_sha256:
        raise ValueError("Przebiegi dotyczą różnych stanów zestawu")
    supported, claims = citation_support(answer)
    if not claims:
        raise ValueError("Brak ocen wsparcia cytatów pytań odpowiadalnych")
    chat_tokens = [
        usage.total_tokens
        for item in answer.items
        if (usage := question_usage(item)[0]) is not None
    ]
    if not chat_tokens:
        raise ValueError(f"Przebieg {answer_path} nie ma danych o tokenach odpowiedzi")
    items = run.result.method_result(_METHOD).items
    return DevEvidence(
        chunk_set_id=chunk_set_id,
        config_sha256=run.result.config_sha256,
        retrieval_run=retrieval_path.as_posix(),
        answer_run=answer_path.as_posix(),
        hits=sum(_doc_hits(run).values()),
        n=len(items),
        citation_support=supported / claims,
        budget_hits=_budget_hits(run, stats.lengths),
        mean_tokens=statistics.mean(chat_tokens),
    )


def freeze_from_runs(
    out: Path,
    *,
    retrieval_paths: Sequence[Path],
    answer_paths: Sequence[Path],
    databases: Mapping[str, str],
    subset_path: Path,
) -> ChunkingDecision:
    """Zamraża decyzję z par przebiegów dev; pary są w tej samej kolejności."""
    if out.exists():
        raise FileExistsError(f"Decyzja jest już zamrożona: {out}")
    if len(retrieval_paths) != len(answer_paths):
        raise ValueError("Wymagana jest para przebiegów dla każdego wariantu")
    runs = [load_retrieval_run(path) for path in retrieval_paths]
    answers = [load_answer(path) for path in answer_paths]
    _check_comparable(runs, answers)
    subset = load_subset(subset_path)
    snapshot_id = subset.to_snapshot_subset().snapshot_id
    evidence: list[DevEvidence] = []
    for run, answer, retrieval_path, answer_path in zip(
        runs, answers, retrieval_paths, answer_paths, strict=True
    ):
        if run.result.config.snapshot_id != snapshot_id:
            raise ValueError("Przebieg pochodzi z innego podkorpusu")
        stats = read_set_stats(
            _database_url(databases, run.result.config.chunk_set_id), run
        )
        if stats.subset_sha256 != subset.subset_sha256:
            raise ValueError("Hash podkorpusu w bazie nie odpowiada plikowi")
        evidence.append(
            _dev_evidence(
                run,
                answer,
                stats,
                retrieval_path=retrieval_path,
                answer_path=answer_path,
            )
        )
    return freeze_decision(
        out,
        evidence,
        dataset_sha256=runs[0].result.config.dataset_sha256,
        subset_sha256=subset.subset_sha256,
    )


def cost(
    usage: TokenUsage, model: str, prices: Mapping[str, ModelPrice]
) -> float | None:
    """Koszt w USD albo `None`, gdy cennik nie ma modelu (to nie jest zero)."""
    price = prices.get(model)
    if price is None:
        return None
    return (
        usage.input_tokens * price.input_usd_per_1m
        + usage.output_tokens * price.output_usd_per_1m
    ) / 1_000_000


def _usage_stats(usages: Sequence[TokenUsage | None]) -> dict[str, Any]:
    """Suma, średnia i mediana z pytań o znanym zużyciu."""
    totals = [usage.total_tokens for usage in usages if usage is not None]
    return {
        "n": len(totals),
        "missing": len(usages) - len(totals),
        "total": sum(totals) if totals else None,
        "mean": statistics.mean(totals) if totals else None,
        "median": statistics.median(totals) if totals else None,
    }


def _question_cost(
    usages: Sequence[TokenUsage | None],
    model: str,
    prices: Mapping[str, ModelPrice],
) -> dict[str, Any]:
    """Średni koszt pytania. Choć jedno pytanie bez danych daje brak, nie zaniżenie."""
    if model not in prices:
        return {"usd": None, "reason": _NO_PRICE, "n": len(usages)}
    costs = [cost(u, model, prices) for u in usages if u is not None]
    known = [value for value in costs if value is not None]
    if not usages or len(known) != len(usages):
        return {"usd": None, "reason": _NO_DATA, "n": len(usages)}
    return {"usd": statistics.mean(known), "reason": None, "n": len(usages)}


def _build_row(
    chunk_set_id: str,
    chunker_config_sha256: str,
    facts: BuildFacts,
    prices: Mapping[str, ModelPrice],
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "llm": chunk_set_id.rsplit("/", 1)[-1] in LLM_VARIANTS,
        "usd": None,
        "reason": _NO_DATA,
        "calls": None,
        "fallbacks": None,
        "model": None,
    }
    if not row["llm"]:
        return row | {"usd": 0.0, "reason": None, "calls": 0}
    if facts.usage_path is None:
        return row
    usage_file = json.loads(facts.usage_path.read_text(encoding="utf-8"))
    if chunker_config_sha256 not in usage_file:
        raise ValueError(
            f"{facts.usage_path} nie ma konfiguracji zestawu {chunk_set_id}"
        )
    entry = usage_file[chunker_config_sha256]
    totals = entry["totals"]
    model = entry["llm_model"]
    # Fallbacki zestawu opisuje ostatnie ukończone uruchomienie budowy.
    completed = [run for run in entry["runs"] if run.get("completed")]
    row |= {
        "model": model,
        "calls": totals["calls"],
        "fallbacks": completed[-1]["fallbacks"] if completed else None,
    }
    if model not in prices:
        return row | {"reason": _NO_PRICE}
    if totals.get("calls_without_usage", 0):
        return row
    usage = TokenUsage(
        input_tokens=totals["input_tokens"], output_tokens=totals["output_tokens"]
    )
    return row | {"usd": cost(usage, model, prices), "reason": None}


def mcnemar(baseline: Mapping[str, bool], winner: Mapping[str, bool]) -> dict[str, Any]:
    """Dokładny, dwustronny test McNemara na trafieniach tych samych pytań."""
    if baseline.keys() != winner.keys():
        raise ValueError("Przebiegi testowe mają różne pytania")
    baseline_only = sum(baseline[k] and not winner[k] for k in baseline)
    winner_only = sum(winner[k] and not baseline[k] for k in baseline)
    discordant = baseline_only + winner_only
    tail = sum(
        math.comb(discordant, k) for k in range(min(baseline_only, winner_only) + 1)
    )
    return {
        "n": len(baseline),
        "baseline_only": baseline_only,
        "winner_only": winner_only,
        "p": min(1.0, 2 * tail / 2**discordant) if discordant else 1.0,
    }


def _recall_row(run: RetrievalRunArtifact, stats: SetStats) -> dict[str, Any]:
    metrics = run.result.method_result(_METHOD).metrics
    n = len(run.result.method_result(_METHOD).items)
    return {
        "run_name": run.run.run_name,
        "n": n,
        "recall_docs": metrics.recall_docs[_K],
        "recall_chunks": metrics.recall_chunks[_K],
        "recall_budget": _budget_hits(run, stats.lengths) / n,
        "lengths": stats.lengths,
    }


def _variant_row(
    dev: DevEvidence,
    decision: ChunkingDecision,
    *,
    url: str,
    prices: Mapping[str, ModelPrice],
    facts: BuildFacts,
    test: RetrievalRunArtifact | None,
) -> dict[str, Any]:
    run = load_retrieval_run(Path(dev.retrieval_run))
    answer = load_answer(Path(dev.answer_run))
    if (
        run.result.config_sha256 != dev.config_sha256
        or run.result.config.chunk_set_id != dev.chunk_set_id
        or run.result.config.dataset_sha256 != decision.dataset_sha256
        or answer.config.repro_info.chunk_set_id != dev.chunk_set_id
        or answer.config.repro_info.state_sha256
        != run.result.config.chunk_set_state_sha256
    ):
        raise ValueError("Przebieg dev nie odpowiada zamrożonej decyzji")
    stats = read_set_stats(url, run)
    usages = [question_usage(item) for item in answer.items]
    chat = [usage[0] for usage in usages]
    judge = [usage[1] for usage in usages]
    judge_model = answer.config.judge_model_info.model
    _, claims = citation_support(answer)
    return {
        "chunk_set_id": dev.chunk_set_id,
        "chunk_count": stats.chunk_count,
        "median_length": stats.median_length,
        "dev": _recall_row(run, stats),
        "test": None if test is None else _recall_row(test, read_set_stats(url, test)),
        "citation_support": dev.citation_support,
        "citation_claims": claims,
        "answer_failed": sum(item.outcome == "failed" for item in answer.items),
        "answer_questions": len(answer.items),
        "chat_model": answer.config.chat_model,
        "judge_model": judge_model,
        "tokens": {"chat": _usage_stats(chat), "judge": _usage_stats(judge)},
        "question_cost": {
            "chat": _question_cost(chat, answer.config.chat_model, prices),
            "judge": _question_cost(judge, judge_model, prices),
        },
        "build": _build_row(
            dev.chunk_set_id, run.result.config.chunker_config_sha256, facts, prices
        ),
        "embedding_seconds": facts.embedding_seconds,
    }


def _name(chunk_set_id: str) -> str:
    return chunk_set_id.rsplit("/", 1)[-1]


def _recall_cell(recall: dict[str, Any] | None) -> str:
    if recall is None:
        return "nie uruchomiono"
    return (
        f"{recall['recall_docs']:.3f} / {recall['recall_chunks']:.3f} / "
        f"{recall['recall_budget']:.3f} (n={recall['n']})"
    )


def _tokens_cell(stats: dict[str, Any]) -> str:
    if not stats["n"]:
        return f"{_NO_DATA} (n=0)"
    return (
        f"{stats['total']} / {stats['mean']:.1f} / {stats['median']:.1f}"
        f" (n={stats['n']})"
    )


def _cost_cell(entry: dict[str, Any]) -> str:
    value = entry["reason"] if entry["usd"] is None else f"${entry['usd']:.6f}"
    return f"{value} (n={entry['n']})"


def _build_cell(build: dict[str, Any]) -> str:
    if not build["llm"]:
        return "$0 (bez LLM, n=0 wywołań)"
    value = build["reason"] if build["usd"] is None else f"${build['usd']:.4f}"
    calls = "?" if build["calls"] is None else build["calls"]
    return f"{value} (n={calls} wywołań)"


def _fallback_cell(row: dict[str, Any]) -> str:
    build = row["build"]
    if not build["llm"]:
        return "nie dotyczy"
    if build["fallbacks"] is None:
        return _NO_DATA
    # `context-v1` liczy fallbacki na fragmentach, `topics-v1` na dokumentach.
    unit = "fragmentów" if _name(row["chunk_set_id"]) == "context-v1" else "dokumentów"
    return f"{build['fallbacks']} {unit}"


def _embedding_cell(row: dict[str, Any]) -> str:
    seconds = row["embedding_seconds"]
    value = _NO_DATA if seconds is None else f"{seconds:.1f} s"
    return f"{value} (n={row['chunk_count']} fragmentów)"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    return [
        f"| {' | '.join(header)} |",
        f"| {' | '.join('---' for _ in header)} |",
        *(f"| {' | '.join(row)} |" for row in rows),
    ]


def _markdown(
    decision: ChunkingDecision,
    rows: Sequence[dict[str, Any]],
    prices: Mapping[str, ModelPrice],
    test_comparison: dict[str, Any] | None,
) -> str:
    snapshot_id = decision.baseline_chunk_set_id.rsplit("/", 1)[0]
    lines = [
        "# Eksperyment chunkingu",
        "",
        "Metoda `hybrid`. Recall to udział pytań: `docs@8` / `chunks@8` /"
        f" budżet {BUDGET_CHARS} znaków.",
        "",
        "## Wyszukiwanie i cytaty",
        "",
        *_table(
            ["Wariant", "Fragmenty / mediana znaków", "Dev", "Test", "Cytaty (dev)"],
            [
                [
                    _name(row["chunk_set_id"]),
                    f"{row['chunk_count']} / {row['median_length']:g}"
                    f" (n={row['chunk_count']})",
                    _recall_cell(row["dev"]),
                    _recall_cell(row["test"]),
                    f"{row['citation_support']:.3f} (n={row['citation_claims']} tez)",
                ]
                for row in rows
            ],
        ),
        "",
        "## Tokeny i koszt (przebiegi odpowiedzi dev)",
        "",
        "Tokeny to suma / średnia / mediana na pytanie. Koszt to średnia na pytanie."
        " Sędzia służy tylko ewaluacji.",
        "",
        *_table(
            [
                "Wariant",
                "Tokeny: odpowiedź",
                "Tokeny: sędzia",
                "USD / pytanie: odpowiedź",
                "USD / pytanie: sędzia",
                "Nieudane pytania",
            ],
            [
                [
                    _name(row["chunk_set_id"]),
                    _tokens_cell(row["tokens"]["chat"]),
                    _tokens_cell(row["tokens"]["judge"]),
                    _cost_cell(row["question_cost"]["chat"]),
                    _cost_cell(row["question_cost"]["judge"]),
                    f"{row['answer_failed']} (n={row['answer_questions']})",
                ]
                for row in rows
            ],
        ),
        "",
        "## Budowa wariantu",
        "",
        "Czas embeddingów to czas GPU z `build-embeddings`, bez kwoty.",
        "",
        *_table(
            ["Wariant", "Koszt budowy (LLM)", "Embeddingi", "Fallbacki LLM"],
            [
                [
                    _name(row["chunk_set_id"]),
                    _build_cell(row["build"]),
                    _embedding_cell(row),
                    _fallback_cell(row),
                ]
                for row in rows
            ],
        ),
        "",
        "## Decyzja",
        "",
        f"Reguła: {decision.rule} Tokeny w regule to średnia tokenów odpowiedzi,"
        " bez sędziego.",
        "",
        f"Zwycięzca na dev: `{decision.winner_chunk_set_id}`. Punkt odniesienia:"
        f" `{decision.baseline_chunk_set_id}`. Zamrożono: {decision.frozen_at}.",
        "",
    ]
    if test_comparison is not None:
        lines += [
            "McNemar na teście, `recall_docs@8` (dokładny, informacyjnie, nie zmienia"
            f" decyzji): tylko punkt odniesienia {test_comparison['baseline_only']},"
            f" tylko zwycięzca {test_comparison['winner_only']},"
            f" p={test_comparison['p']:.4f} (n={test_comparison['n']}).",
            "",
        ]
    lines += [
        "## Ograniczenia",
        "",
        f"- Wyniki dotyczą podkorpusu `{snapshot_id}`, nie pełnej migawki.",
        f"- Próba dev: n={rows[0]['dev']['n']} pytań wyszukiwania. Liczności"
        " pozostałych miar są w komórkach tabel.",
        "- Statystyki BM25 są wspólne dla zestawów w jednym indeksie (faza 2), więc"
        " każdy wariant ma osobną bazę. Liczb BM25 i `hybrid` nie porównuje się"
        " wprost z główną bazą ani z S-04.",
        "- Wsparcie cytatów ocenia sędzia LLM.",
        "",
        "## Cennik",
        "",
    ]
    if prices:
        lines += _table(
            ["Model", "USD / 1M wejście", "USD / 1M wyjście", "Źródło", "Sprawdzono"],
            [
                [
                    model,
                    f"{price.input_usd_per_1m:g}",
                    f"{price.output_usd_per_1m:g}",
                    str(price.source_url),
                    price.checked_at,
                ]
                for model, price in sorted(prices.items())
            ],
        )
    else:
        lines.append("Cennik jest pusty.")
    return "\n".join(lines) + "\n"


def render_report(
    decision_path: Path,
    *,
    databases: Mapping[str, str],
    prices_path: Path,
    out: Path,
    test_paths: Sequence[Path] = (),
    facts_path: Path | None = None,
) -> None:
    """Zapisuje raport Markdown i obok niego JSON z długościami fragmentów."""
    decision = load_decision(decision_path)
    prices = TypeAdapter(dict[str, ModelPrice]).validate_json(
        prices_path.read_text(encoding="utf-8")
    )
    facts = (
        {}
        if facts_path is None
        else TypeAdapter(dict[str, BuildFacts]).validate_json(
            facts_path.read_text(encoding="utf-8")
        )
    )
    tests: dict[str, RetrievalRunArtifact] = {}
    for path in test_paths:
        run = load_retrieval_run(path)
        if run.result.split != "test" or not decision.allows(
            run.result.config_sha256, run.result.config.dataset_sha256
        ):
            raise ValueError(f"Niedozwolony przebieg testowy: {path}")
        if run.result.config.chunk_set_id in tests:
            raise ValueError("Powtórzony przebieg testowy tego samego zestawu")
        tests[run.result.config.chunk_set_id] = run
    rows = [
        _variant_row(
            dev,
            decision,
            url=_database_url(databases, dev.chunk_set_id),
            prices=prices,
            facts=facts.get(dev.chunk_set_id, BuildFacts()),
            test=tests.get(dev.chunk_set_id),
        )
        for dev in decision.dev_runs
    ]
    comparison = None
    baseline = tests.get(decision.baseline_chunk_set_id)
    winner = tests.get(decision.winner_chunk_set_id)
    if (
        decision.winner_chunk_set_id != decision.baseline_chunk_set_id
        and baseline is not None
        and winner is not None
    ):
        comparison = mcnemar(_doc_hits(baseline), _doc_hits(winner))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        _markdown(decision, rows, prices, comparison), encoding="utf-8", newline="\n"
    )
    payload = {
        "decision": decision.model_dump(mode="json"),
        "prices": {name: p.model_dump(mode="json") for name, p in prices.items()},
        "budget_chars": BUDGET_CHARS,
        "mcnemar_test": comparison,
        "rows": rows,
    }
    out.with_suffix(".json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
