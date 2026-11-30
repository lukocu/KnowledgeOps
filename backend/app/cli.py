"""Polecenia operatora: `python -m app.cli <polecenie>`."""

import argparse
import asyncio
import hashlib
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import psycopg
from psycopg import AsyncConnection

from app.answering.model import make_chat_model, make_judge_model
from app.answering.schemas import RetrievalInfo
from app.auditing.demo_seed import (
    DEMO_AUDITS_PATH,
    DemoSeedReport,
    import_demo_audits,
)
from app.db import CONNECTION_TIMEOUT_S, create_pool
from app.embeddings import (
    EmbeddingConfig,
    embed_documents,
    embed_query,
    make_embeddings,
    make_query_embedder,
)
from app.embeddings_index import (
    BuildProgress,
    BuildReport,
    Coverage,
    build_embeddings,
    embedding_coverage,
    missing_vector_warnings,
)
from app.evals.agreement import evaluate_judge_agreement
from app.evals.audit_dataset import (
    AuditFreezeSummary,
    default_audit_dataset_path,
    freeze_audit_dataset,
    load_audit_dataset,
    read_audit_dataset,
)
from app.evals.audit_decision import (
    DEFAULT_AUDIT_DECISION_PATH,
    adopt_unrecorded_test_run,
    check_audit_test_dataset,
    check_audit_test_history,
    freeze_audit_thresholds,
    load_audit_decision,
    require_audit_decision,
)
from app.evals.audit_prepare import AuditPrepareReport, prepare_audit_test_candidates
from app.evals.audit_report import render_audit_report
from app.evals.audit_runner import (
    AuditPreflightError,
    AuditRunArtifact,
    AuditScope,
    audit_run_evidence,
    audit_test_lock,
    confirm_audit_eval_run,
    load_audit_run,
    load_audit_test_runs,
    read_searchable_doc_ids,
    run_audit_eval,
    select_audit_items,
    write_audit_run,
)
from app.evals.chunking_decision import DEFAULT_CHUNKING_DECISION_PATH, load_decision
from app.evals.chunking_report import (
    DEFAULT_PRICES_PATH,
    freeze_from_runs,
    load_databases,
    render_report,
)
from app.evals.conflicts import (
    DEFAULT_CONFLICTS_DATASET_PATH,
    DEFAULT_CONFLICTS_LANGFUSE_DATASET_NAME,
    ConflictEvalRunArtifact,
    confirm_conflicts_eval_run,
    load_conflicts_dataset,
    render_conflicts_markdown_report,
    run_conflicts_eval,
    write_conflicts_raw_run,
)
from app.evals.dataset import Split, load_verified_dataset_with_metadata
from app.evals.prepare import (
    FreezeSummary,
    PrepareReport,
    fetch_document_metadata,
    prepare_abstention_candidates,
    validate_and_freeze_labels,
)
from app.evals.report import (
    JudgeAgreementSummary,
    render_markdown_report,
    write_raw_run,
)
from app.evals.reranking_answers import digest, run_answers
from app.evals.reranking_protocol import (
    freeze_protocol,
    require_protocol,
    retrieval_items_hash,
)
from app.evals.reranking_runner import run_paired
from app.evals.retrieval_artifact import (
    RetrievalRunArtifact,
    compare_raw_runs,
    dev_run_evidence,
    load_retrieval_run,
    write_retrieval_raw_run,
)
from app.evals.retrieval_dataset import (
    DEFAULT_ABSTENTION_DATASET_PATH,
    DEFAULT_RETRIEVAL_DATASET_PATH,
    DEFAULT_REVIEW_SAMPLE,
    PRIMARY_K,
    PRIMARY_METRIC,
    TEMPLATE_JSON_FILENAME,
    apply_decision_rule,
    freeze_retrieval_decision,
    load_retrieval_dataset_with_metadata,
    parse_decision,
    prepare_retrieval_dataset,
    validate_and_freeze_retrieval_dataset,
)
from app.evals.retrieval_dataset import FreezeSummary as RetrievalFreezeSummary
from app.evals.retrieval_dataset import PrepareReport as RetrievalPrepareReport
from app.evals.retrieval_report import (
    EmbeddingBuildFacts,
    RepeatRun,
    render_retrieval_report,
)
from app.evals.retrieval_runner import (
    ALL_METHODS,
    VectorIndexState,
    make_retrieve_fn,
    read_vector_index_state,
    run_retrieval_eval,
)
from app.evals.retrieval_usage import count_fallbacks
from app.evals.runner import (
    DEFAULT_LANGFUSE_DATASET_NAME,
    EvalRunArtifact,
    EvalSplit,
    confirm_eval_run,
    ensure_langfuse_ready,
    run_abstention_eval,
)
from app.evals.sampling import export_manual_audit, sample_for_manual_audit
from app.evals.snapshot_scope import read_subset_scope
from app.migrations import MIGRATIONS_DIR, apply_migrations
from app.retrieval import (
    DEFAULT_RETRIEVAL_PARAMS,
    RetrievedChunk,
    get_chunk_set_repro_info,
    retrieve,
)
from app.settings import Settings
from app.synthetic.importer import (
    DOCUMENTS_PATH,
    SyntheticImportReport,
    import_synthetic_snapshot,
)
from app.techqa.chunking import (
    CHUNKER_VARIANTS,
    LLM_VARIANTS,
    ChunkerConfig,
    ChunkerVariant,
)
from app.techqa.importer import (
    ImportReport,
    load_manifest,
    prepare_import,
    write_import,
)
from app.techqa.llm_chunking import (
    DEFAULT_CACHE_DIR,
    DEFAULT_CONCURRENCY,
    DEFAULT_LLM_TIMEOUT_S,
    LlmChunkBuilder,
    llm_chunker_config,
)
from app.techqa.search import Method, SearchHit, search_chunks
from app.techqa.subset import (
    DEFAULT_SUBSET_NEIGHBORS,
    DEFAULT_SUBSET_PATH,
    DEFAULT_SUBSET_SEED,
    DEFAULT_SUBSET_SIZE,
    SubsetFile,
    load_subset,
    prepare_chunking_subset,
)


def _migrate() -> int:
    with psycopg.connect(
        Settings().database_url, autocommit=True, connect_timeout=5
    ) as conn:
        applied = apply_migrations(conn, MIGRATIONS_DIR)
    if applied:
        for version in applied:
            print(f"Zastosowano migrację {version}")
    else:
        print("Schemat aktualny")
    return 0


def _settings_for_chunk_set(chunk_set: str | None) -> Settings:
    """Ustawienia z zestawem z flagi; bez flagi działa `CHUNK_SET_ID` lub domyślny."""
    settings = Settings()
    if chunk_set is None:
        return settings
    return settings.model_copy(update={"chunk_set_id": chunk_set})


def _print_report(report: ImportReport) -> None:
    print(f"Migawka: {report.snapshot_id}")
    print(f"Zestaw fragmentów: {report.chunk_set_id}")
    print(f"Pliki w corpus.zip: {report.files}")
    print(
        f"Dokumenty: {report.documents}, w tym kanonicznych: "
        f"{report.canonical_documents}"
    )
    print(f"Grupy duplikatów: {len(report.duplicate_groups)}")
    for canonical, copies in report.duplicate_groups:
        print(f"  {canonical} <- {', '.join(copies)}")
    print(
        f"Fragmenty: {report.chunks} (mediana na dokument: "
        f"{report.chunks_median_per_document:g}, maksimum: "
        f"{report.chunks_max_per_document})"
    )
    print(f"Dokumenty bez fragmentów: {len(report.documents_without_chunks)}")
    for doc_id in report.documents_without_chunks:
        print(f"  {doc_id}")
    train = report.train
    print(
        f"train.json: {train.records} rekordów, {train.references} odwołań, "
        f"{train.distinct_documents} różnych dokumentów, braków: {train.missing}"
    )
    print("Czasy etapów:")
    for stage, seconds in report.timings.items():
        print(f"  {stage}: {seconds:.1f} s")
    print(f"Hash stanu (SHA-256): {report.state_sha256}")
    print(f"Porównanie z poprzednim importem: {report.comparison}")
    if report.comparison == "różny":
        print(
            "OSTRZEŻENIE: hash stanu różni się od poprzedniego importu "
            "(zmiana kodu, konfiguracji lub danych)."
        )


def _print_vector_warnings(settings: Settings) -> None:
    """Kontrola pomocnicza: jej błąd nie zmienia wyniku polecenia."""
    try:
        with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
            warnings = missing_vector_warnings(conn, settings)
    except psycopg.Error as error:
        print(f"Nie sprawdzono pokrycia wektorów: {type(error).__name__}")
        return
    for warning in warnings:
        print(f"OSTRZEŻENIE: {warning}")


def _check_fallbacks(method: str, retrievals: Sequence[RetrievalInfo | None]) -> int:
    """Kod wyjścia 1, gdy choć jeden przypadek spadł do BM25."""
    if method == "bm25":
        return 0
    fallbacks = count_fallbacks(retrievals)
    print(f"Spadki do BM25: {fallbacks} z {len(retrievals)}")
    if not fallbacks:
        return 0
    print(
        f"BŁĄD: przebieg nie opisuje metody {method}, bo embeddingi były"
        " niedostępne. Wyniki zapisano; sprawdź Ollamę i powtórz przebieg.",
        file=sys.stderr,
    )
    return 1


# Co ile ukończonych zapytań do modelu wypisać postęp budowy.
_LLM_PROGRESS_EVERY = 200


def _print_llm_progress(done: int, total: int) -> None:
    if done == total or done % _LLM_PROGRESS_EVERY == 0:
        print(f"  odpowiedzi modelu: {done}/{total}", flush=True)


def _llm_builder(
    settings: Settings, cache_dir: Path, concurrency: int, timeout_s: float
) -> LlmChunkBuilder:
    model = make_chat_model(settings.model_copy(update={"chat_timeout_s": timeout_s}))
    return LlmChunkBuilder(
        model,
        cache_dir=cache_dir,
        concurrency=concurrency,
        timeout_s=timeout_s,
        progress=_print_llm_progress,
    )


def _print_llm_usage(builder: LlmChunkBuilder, config: ChunkerConfig) -> None:
    usage = builder.usage
    print(f"Model: {config.llm_model}, wersja promptu: {config.prompt_version}")
    print(
        f"Wywołania modelu: {usage.calls}, trafienia pamięci podręcznej:"
        f" {usage.cache_hits}, fallbacki: {usage.fallbacks}"
    )
    print(f"Tokeny: wejście {usage.input_tokens}, wyjście {usage.output_tokens}")
    if usage.calls_without_usage:
        print(
            f"OSTRZEŻENIE: {usage.calls_without_usage} odpowiedzi bez danych o"
            " tokenach; sumy są zaniżone."
        )
    print(f"Pamięć podręczna: {builder.cache_path(config)}")
    print(f"Zużycie (wszystkie uruchomienia): {builder.usage_path(config)}")


def _import_techqa(
    data_dir: Path | None,
    chunker: ChunkerVariant,
    subset_path: Path | None,
    llm_cache_dir: Path,
    llm_concurrency: int,
    llm_timeout_s: float,
) -> int:
    settings = Settings()
    directory = data_dir if data_dir is not None else settings.techqa_dir
    manifest = load_manifest()
    subset = (
        None if subset_path is None else load_subset(subset_path).to_snapshot_subset()
    )
    builder: LlmChunkBuilder | None = None
    if chunker in LLM_VARIANTS:
        builder = _llm_builder(settings, llm_cache_dir, llm_concurrency, llm_timeout_s)
        config = llm_chunker_config(chunker, settings.chat_model)
        # Baza bez dostępu albo migracji ma wyjść na jaw przed wydaniem tokenów.
        with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
            conn.execute("SELECT search_sha256 FROM chunks LIMIT 0")
    else:
        config = ChunkerConfig(variant=chunker)
    # Połączenie do zapisu powstaje dopiero po (długich) wywołaniach modelu.
    prepared = prepare_import(directory, manifest, config, subset, builder)
    if builder is not None:
        _print_llm_usage(builder, config)
    with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
        report = write_import(conn, prepared)
    _print_report(report)
    _print_vector_warnings(Settings())
    return 0


def _print_synthetic_report(report: SyntheticImportReport) -> None:
    print(f"Migawka: {report.snapshot_id}")
    print(f"Zestaw fragmentów: {report.chunk_set_id}")
    print(f"Dokumenty: {report.documents}, fragmenty: {report.chunks}")
    print(f"Hash stanu (SHA-256): {report.state_sha256}")
    print(f"Porównanie z poprzednim importem: {report.comparison}")
    if report.comparison == "różny":
        print(
            "OSTRZEŻENIE: hash stanu różni się od poprzedniego importu "
            "(zmiana dokumentów, kodu lub konfiguracji)."
        )


def _import_synthetic(file: Path | None) -> int:
    path = file if file is not None else DOCUMENTS_PATH
    with psycopg.connect(Settings().database_url, connect_timeout=5) as conn:
        report = import_synthetic_snapshot(conn, path, ChunkerConfig())
    _print_synthetic_report(report)
    _print_vector_warnings(Settings())
    return 0


def _print_demo_audits_report(report: DemoSeedReport) -> None:
    print(f"Migawka: {report.snapshot_id}")
    print(f"Zestaw fragmentów: {report.chunk_set_id}")
    print(f"Audyty demo: {report.audits_count}, tezy: {report.claims_count}")
    print(f"Hash stanu (SHA-256): {report.state_sha256}")
    print(f"Porównanie z poprzednim importem: {report.comparison}")
    if report.comparison == "różny":
        print(
            "OSTRZEŻENIE: hash stanu różni się od poprzedniego importu "
            "(zmiana przykładów demo, kodu lub migawki)."
        )


def _import_demo_audits(file: Path | None, chunk_set: str | None) -> int:
    settings = Settings()
    path = file if file is not None else DEMO_AUDITS_PATH
    effective_chunk_set = (
        chunk_set if chunk_set is not None else settings.effective_chunk_set_id()
    )
    with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
        report = import_demo_audits(conn, path, chunk_set_id=effective_chunk_set)
    _print_demo_audits_report(report)
    return 0


def _print_hits(hits: list[SearchHit]) -> None:
    for hit in hits:
        snippet = " ".join(hit.snippet.split())
        print(f"{hit.rank:>2}  {hit.score:8.3f}  {hit.doc_id}  {hit.chunk_id}")
        print(f"    {' > '.join(hit.headings)}")
        print(f"    {snippet}")


def _search(
    query: str,
    method: Method,
    k: int,
    chunk_set: str | None,
    include_synthetic: bool = False,
) -> int:
    if chunk_set is None:
        chunk_set = load_manifest().chunk_set_id(ChunkerConfig())
    extra = [Settings().effective_synthetic_chunk_set_id()] if include_synthetic else []
    with psycopg.connect(Settings().database_url, connect_timeout=5) as conn:
        hits = search_chunks(
            conn,
            query,
            method=method,
            chunk_set_id=chunk_set,
            extra_chunk_set_ids=extra,
            k=k,
        )
    zestaw = chunk_set + (f" + {extra[0]}" if extra else "")
    print(f"Zestaw: {zestaw}, metoda: {method}, wyniki: {len(hits)}")
    _print_hits(hits)
    if not hits:
        print("Brak wyników")
    return 0


# Paczka przy budowie (i pierwsze ładowanie modelu) trwa dłużej niż jedno zapytanie,
# więc limit `EMBEDDING_TIMEOUT_S` jest tu podnoszony co najmniej do tej wartości.
_BUILD_EMBEDDING_TIMEOUT_S = 120.0
_PROGRESS_INTERVAL_S = 5.0


def _duration(seconds: float) -> str:
    minutes, secs = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def _progress_printer() -> Callable[[BuildProgress], None]:
    last = 0.0

    def show(progress: BuildProgress) -> None:
        nonlocal last
        finished = progress.done >= progress.total
        if not finished and progress.elapsed_s - last < _PROGRESS_INTERVAL_S:
            return
        last = progress.elapsed_s
        rate = progress.done / progress.elapsed_s if progress.elapsed_s else 0.0
        eta = _duration((progress.total - progress.done) / rate) if rate else "?"
        print(
            f"  {progress.done}/{progress.total} (zakodowane: {progress.embedded},"
            f" ponownie użyte: {progress.reused}), {rate:.1f} fragm./s,"
            f" czas: {_duration(progress.elapsed_s)}, pozostało: ~{eta}",
            flush=True,
        )

    return show


def _print_build_report(report: BuildReport, coverage: Coverage) -> None:
    print(f"Zakodowane: {report.embedded}")
    print(f"Ponownie użyte: {report.reused}")
    print(f"Pominięte (aktualne): {report.skipped_current}")
    print(f"Usunięte nieaktualne: {report.removed_stale}")
    print(f"Czas: {report.duration_s:.1f} s ({_duration(report.duration_s)})")
    print(
        f"Pokrycie: {coverage.current}/{coverage.total}, missing = {coverage.missing}"
    )


def _build_embeddings(chunk_set_ids: list[str] | None, batch_size: int | None) -> int:
    settings = Settings()
    size = batch_size if batch_size is not None else settings.embedding_batch_size
    embeddings = make_embeddings(
        settings.model_copy(
            update={
                "embedding_batch_size": max(size, 1),
                "embedding_timeout_s": max(
                    settings.embedding_timeout_s, _BUILD_EMBEDDING_TIMEOUT_S
                ),
            }
        )
    )
    config_id = EmbeddingConfig.from_settings(settings).config_id

    def embed(texts: list[str]) -> list[list[float]]:
        return embed_documents(
            embeddings, texts, dimensions=settings.embedding_dimensions
        )

    with psycopg.connect(
        settings.database_url, autocommit=True, connect_timeout=5
    ) as conn:
        if chunk_set_ids:
            targets = chunk_set_ids
        else:
            targets = [settings.effective_chunk_set_id()]
            if settings.include_synthetic:
                synthetic = settings.effective_synthetic_chunk_set_id()
                found = conn.execute(
                    "SELECT 1 FROM chunk_sets WHERE id = %s", (synthetic,)
                ).fetchone()
                if found is None:
                    print(f"Pominięto niezaimportowany zestaw: {synthetic}")
                else:
                    targets.append(synthetic)
        print(f"Konfiguracja: {config_id}, paczka: {size}")
        print(f"Zestawy: {', '.join(targets)}")
        report = build_embeddings(
            conn,
            settings=settings,
            chunk_set_ids=targets,
            batch_size=size,
            embed_fn=embed,
            progress=_progress_printer(),
        )
        coverage = embedding_coverage(
            conn, embedding_config_id=config_id, chunk_set_ids=targets
        )
    _print_build_report(report, coverage)
    return 0 if coverage.missing == 0 else 1


def _default_techqa_dir() -> Path:
    env_dir = os.environ.get("TECHQA_DIR")
    if env_dir:
        return Path(env_dir)
    default = Settings.model_fields["techqa_dir"].default
    return default if isinstance(default, Path) else Path(str(default))


def _print_prepare_report(report: PrepareReport) -> None:
    print(f"Migawka: {report.snapshot_id}")
    print(f"Zestaw fragmentów: {report.chunk_set_id}")
    print(
        f"Rekordy train.json: {report.total_records}, po deduplikacji:"
        f" {report.deduplicated_records}, konflikty: {report.conflict_groups}"
        f" ({report.excluded_conflict_ids} wykluczonych ID)"
    )
    print(
        "Wybrani kandydaci is_impossible=true:"
        f" dev={report.selected_unanswerable_dev},"
        f" test={report.selected_unanswerable_test}"
    )
    print(
        "Wybrani kandydaci is_impossible=false:"
        f" dev={report.selected_answerable_dev},"
        f" test={report.selected_answerable_test}"
    )
    print(f"Przewodnik przeglądu: {report.review_markdown_path}")
    print(f"Szablon etykiet: {report.template_json_path}")


def _eval_prepare_abstention(
    out_dir: Path,
    unanswerable: int,
    answerable: int,
    k: int,
    chunk_set: str | None,
    data_dir: Path | None,
    force: bool = False,
) -> int:
    settings = Settings()
    directory = data_dir if data_dir is not None else settings.techqa_dir
    effective_chunk_set = (
        chunk_set
        if chunk_set is not None
        else load_manifest().chunk_set_id(ChunkerConfig())
    )
    with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
        report = prepare_abstention_candidates(
            conn,
            techqa_dir=directory,
            chunk_set_id=effective_chunk_set,
            out_dir=out_dir,
            unanswerable_candidates=unanswerable,
            answerable_candidates=answerable,
            top_k=k,
            overwrite=force,
        )
    _print_prepare_report(report)
    return 0


def _print_freeze_summary(summary: FreezeSummary) -> None:
    print(f"Zapisano zamrożony zbiór: {summary.target_path}")
    print(f"Łącznie etykiet: {summary.total_items}")
    print(
        f"dev: verified_unanswerable={summary.dev_verified_unanswerable},"
        f" answerable_in_corpus={summary.dev_answerable_in_corpus},"
        f" ambiguous={summary.dev_ambiguous}"
    )
    print(
        f"test: verified_unanswerable={summary.test_verified_unanswerable},"
        f" answerable_in_corpus={summary.test_answerable_in_corpus},"
        f" ambiguous={summary.test_ambiguous}"
    )


def _eval_freeze_abstention(
    input_path: Path, output_path: Path, data_dir: Path | None
) -> int:
    directory = data_dir if data_dir is not None else _default_techqa_dir()
    summary = validate_and_freeze_labels(input_path, output_path, directory)
    _print_freeze_summary(summary)
    return 0


def _print_audit_freeze_summary(summary: AuditFreezeSummary) -> None:
    print(f"Zapisano zamrożony zestaw: {summary.target_path}")
    print(
        f"Split: {summary.split}, zatwierdzono: {summary.approved_at},"
        f" przypadki: {summary.total_items}, tezy: {summary.total_claims}"
    )
    for label, counts in (
        ("Oceny notatek", summary.note_verdict_counts),
        ("Oceny tez", summary.claim_verdict_counts),
    ):
        values = ", ".join(f"{verdict}={count}" for verdict, count in counts.items())
        print(f"{label}: {values}")
    print(f"Hash zestawu (SHA-256): {summary.dataset_sha256}")


def _eval_freeze_audit_dataset(
    input_path: Path, output_path: Path | None, approved_at: str
) -> int:
    # Dokumenty sprawdzamy w bazie dla migawki zapisanej w pliku roboczym; zgodność
    # tej migawki z manifestem pilnuje walidacja zestawu.
    snapshot_id = read_audit_dataset(input_path).snapshot_id
    with psycopg.connect(Settings().database_url, connect_timeout=5) as conn:
        canonical_doc_map, _ = fetch_document_metadata(conn, snapshot_id)
    summary = freeze_audit_dataset(
        input_path,
        output_path,
        approved_at=approved_at,
        known_doc_ids=canonical_doc_map.keys(),
        canonical_doc_map=canonical_doc_map,
    )
    _print_audit_freeze_summary(summary)
    return 0


def _print_audit_prepare_report(report: AuditPrepareReport) -> None:
    print(f"Migawka: {report.snapshot_id}")
    print(
        f"Rekordy train.json: {report.total_records}, po deduplikacji:"
        f" {report.deduplicated_records}"
    )
    print(
        f"Pytania z odpowiedzią poza pilotażem: {report.eligible_records}, różne"
        f" dokumenty: {report.eligible_documents}"
    )
    print(f"Kandydaci: {report.candidates} (seed {report.seed})")
    for path in report.backup_paths:
        print(f"Kopia zapasowa: {path}")
    print(f"Instrukcja oznaczania: {report.instructions_path}")
    print(f"Arkusz kandydatów: {report.candidates_path}")
    print(f"Szablon do wypełnienia: {report.template_path}")


def _eval_prepare_audit_test(out_dir: Path, data_dir: Path | None, force: bool) -> int:
    settings = Settings()
    directory = data_dir if data_dir is not None else settings.techqa_dir
    with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
        report = prepare_audit_test_candidates(
            conn, techqa_dir=directory, out_dir=out_dir, overwrite=force
        )
    _print_audit_prepare_report(report)
    return 0


def _print_audit_run_summary(artifact: AuditRunArtifact, path: Path) -> None:
    metrics = artifact.evaluation.metrics
    print(
        f"Przebieg: {artifact.run_name} (split {artifact.split}, zakres"
        f" {artifact.scope})"
    )
    print(f"Hash konfiguracji: {artifact.config_sha256}")
    print(f"Hash zestawu: {artifact.dataset_sha256}")
    print(f"Przypadki: {metrics.n_cases} z {artifact.dataset_items_total}")
    for label, agreement in (
        ("Zgodność tez", metrics.claim_agreement),
        ("Zgodność notatek", metrics.note_agreement),
    ):
        print(f"{label}: {agreement.correct}/{agreement.total}")
    print(
        f"Nieudane audyty: {metrics.errors.failed_audits}, tezy z błędem:"
        f" {metrics.errors.system_claims_with_error}"
    )
    if metrics.latency_median_ms is not None and metrics.latency_p95_ms is not None:
        print(
            f"Czas: mediana {metrics.latency_median_ms:.0f} ms,"
            f" p95 {metrics.latency_p95_ms:.0f} ms"
        )
    print(f"Spadki do BM25: {artifact.fallback_count}")
    validity = (
        "ważny"
        if artifact.valid
        else f"NIEWAŻNY ({', '.join(artifact.invalid_reasons)})"
    )
    print(f"Przebieg {validity}")
    if artifact.langfuse is not None:
        print(
            f"Langfuse: {artifact.langfuse.experiment_name}"
            f" ({artifact.langfuse.url or 'brak URL'})"
        )
    print(f"Surowy JSON: {path}")


def _eval_audit(
    split: Split,
    scope: AuditScope,
    limit: int | None,
    no_langfuse: bool,
    yes: bool,
) -> int:
    if split != "test":
        return _run_audit_command(split, scope, limit, no_langfuse, yes)
    # Przed wczytaniem ustawień i zestawu oraz przed utworzeniem modelu.
    require_audit_decision(DEFAULT_AUDIT_DECISION_PATH)
    with audit_test_lock(_DEFAULT_EVAL_DIR):
        return _run_audit_command(split, scope, limit, no_langfuse, yes)


def _count_missing_vectors(settings: Settings) -> int | None:
    """Fragmenty zestawu TechQA bez aktualnego wektora; `None` dla bm25. Gdy nie da
    się tego sprawdzić, przebieg się nie zaczyna."""
    if settings.retrieval_method == "bm25":
        return None
    try:
        with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
            coverage = embedding_coverage(
                conn,
                embedding_config_id=EmbeddingConfig.from_settings(settings).config_id,
                chunk_set_ids=[settings.effective_chunk_set_id()],
            )
    except (psycopg.Error, LookupError) as error:
        raise AuditPreflightError(
            f"Nie sprawdzono pokrycia wektorów: {type(error).__name__}"
        ) from error
    if coverage.missing:
        print(
            f"OSTRZEŻENIE: brakuje {coverage.missing} z {coverage.total} wektorów;"
            " przebieg będzie nieważny. Uruchom build-embeddings."
        )
    return coverage.missing


def _run_audit_command(
    split: Split,
    scope: AuditScope,
    limit: int | None,
    no_langfuse: bool,
    yes: bool,
) -> int:
    decision_path = DEFAULT_AUDIT_DECISION_PATH
    settings = Settings()
    use_langfuse = not no_langfuse
    ensure_langfuse_ready(settings, use_langfuse=use_langfuse)
    loaded = load_audit_dataset(default_audit_dataset_path(split), split=split)
    items = select_audit_items(loaded, limit)
    if split == "test":
        previous = [
            audit_run_evidence(run) for run in load_audit_test_runs(_DEFAULT_EVAL_DIR)
        ]
        check_audit_test_history(previous, dataset_sha256=loaded.dataset_sha256)
        decision = adopt_unrecorded_test_run(decision_path, previous)
        # Przed pytaniem o koszt; hash konfiguracji sprawdza runner.
        check_audit_test_dataset(
            decision, scope=scope, dataset_sha256=loaded.dataset_sha256
        )
    chat_model = make_chat_model(settings)
    missing_vectors = _count_missing_vectors(settings)

    if not yes:
        confirmed = confirm_audit_eval_run(
            items=items,
            split=split,
            scope=scope,
            settings=settings,
            use_langfuse=use_langfuse,
        )
        if not confirmed:
            print("Przerwano przebieg ewaluacji.")
            return 0

    saved: list[Path] = []

    def save(artifact: AuditRunArtifact) -> None:
        path = write_audit_run(_DEFAULT_EVAL_DIR, artifact)
        if not saved:
            saved.append(path)
            print(f"Wyniki zapisywane przed publikacją: {path}", flush=True)

    async def _run() -> AuditRunArtifact:
        chunk_set_id = settings.effective_chunk_set_id()
        pool = create_pool(settings.database_url)
        async with pool:
            async with pool.connection(timeout=CONNECTION_TIMEOUT_S) as conn:
                repro_info = await get_chunk_set_repro_info(conn, chunk_set_id)
                searchable_docs = await read_searchable_doc_ids(
                    conn,
                    snapshot_id=repro_info.snapshot_id,
                    chunk_set_id=chunk_set_id,
                    doc_ids=sorted({doc for item in items for doc in item.doc_ids}),
                )
            return await run_audit_eval(
                dataset=loaded,
                scope=scope,
                settings=settings,
                repro_info=repro_info,
                chat_model=chat_model,
                connect=lambda: pool.connection(timeout=CONNECTION_TIMEOUT_S),
                embed_query_fn=make_query_embedder(settings),
                searchable_docs=searchable_docs,
                limit=limit,
                use_langfuse=use_langfuse,
                progress=lambda message: print(message, flush=True),
                save_fn=save,
                decision_path=decision_path,
                missing_vectors=missing_vectors,
            )

    artifact = asyncio.run(_run(), loop_factory=asyncio.SelectorEventLoop)
    # Ten sam plik, uzupełniony o odnośnik Langfuse.
    path = write_audit_run(_DEFAULT_EVAL_DIR, artifact)
    _print_audit_run_summary(artifact, path)
    if split == "test":
        official = require_audit_decision(decision_path).official_test_run
        print(f"Rozstrzygający przebieg testowy: {official or 'jeszcze brak'}")
    if "bm25_fallback" in artifact.invalid_reasons:
        print(
            "BŁĄD: przebieg jest nieważny, bo embeddingi były niedostępne. Wyniki"
            " zapisano; sprawdź Ollamę i powtórz przebieg.",
            file=sys.stderr,
        )
        return 1
    for reason, message in (
        ("incomplete", "nie obejmuje wszystkich przypadków"),
        ("missing_vectors", "części fragmentów brakuje aktualnych wektorów"),
        ("infrastructure", "audyty przerwał błąd bazy danych"),
    ):
        if reason in artifact.invalid_reasons:
            print(f"BŁĄD: przebieg jest nieważny, bo {message}.", file=sys.stderr)
            return 1
    return 0


def _eval_freeze_audit_thresholds(
    claim_threshold: float, note_threshold: float, dev_run: str, runs_dir: Path
) -> int:
    artifact = load_audit_run(runs_dir, dev_run)
    dev_dataset = load_audit_dataset(default_audit_dataset_path("dev"), split="dev")
    decision = freeze_audit_thresholds(
        DEFAULT_AUDIT_DECISION_PATH,
        claim_threshold=claim_threshold,
        note_threshold=note_threshold,
        evidence=audit_run_evidence(artifact),
        dev_dataset=dev_dataset,
        test_runs=sorted(
            {
                run.run_name
                for directory in (runs_dir, _DEFAULT_EVAL_DIR)
                for run in load_audit_test_runs(directory)
            }
        ),
    )
    metrics = artifact.evaluation.metrics
    print(f"Zapisano decyzję w {DEFAULT_AUDIT_DECISION_PATH}")
    for label, agreement, threshold in (
        ("tez", metrics.claim_agreement, decision.claim_threshold),
        ("notatek", metrics.note_agreement, decision.note_threshold),
    ):
        print(
            f"Próg zgodności {label}: {threshold} (w przebiegu dev:"
            f" {agreement.correct}/{agreement.total})"
        )
    print(f"Hash konfiguracji: {decision.config_sha256}")
    print(f"Przebieg dev: {decision.dev_run}, zamrożono: {decision.frozen_at}")
    return 0


def _eval_report_audit(
    run_names: list[str], runs_dir: Path, out_path: Path, notes: list[str]
) -> int:
    runs = {name: load_audit_run(runs_dir, name) for name in run_names}
    # Test obejmuje wszystkie zapisy z katalogu, także te spoza listy.
    for run in load_audit_test_runs(runs_dir):
        runs.setdefault(run.run_name, run)
    report = render_audit_report(
        list(runs.values()),
        decision=load_audit_decision(DEFAULT_AUDIT_DECISION_PATH),
        notes=notes,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8", newline="\n")
    print(f"Raport Markdown: {out_path}")
    return 0


def _print_retrieval_prepare_report(report: RetrievalPrepareReport) -> None:
    print(f"Migawka: {report.snapshot_id}")
    print(f"Zestaw fragmentów: {report.chunk_set_id}")
    print(
        f"Rekordy train.json: {report.total_records}, po deduplikacji:"
        f" {report.deduplicated_records}, konflikty: {report.conflict_groups}"
        f" ({report.excluded_conflict_ids} wykluczonych ID)"
    )
    print(
        f"Pytania z odpowiedzią: dev={report.dev_items}, test={report.test_items},"
        f" różne złote dokumenty: {report.distinct_gold_docs}"
    )
    print(
        "Zgodność splitu z zestawem S-06:"
        f" {report.split_matches_abstention} wspólnych pytań"
    )
    print(f"Próbka do przeglądu (dev): {report.review_sample}")
    for path in report.backup_paths:
        print(f"Kopia zapasowa: {path}")
    print(f"Materiał do przeglądu: {report.review_markdown_path}")
    print(f"Szablon etykiet: {report.template_json_path}")


def _eval_prepare_retrieval(
    out_dir: Path,
    review_sample: int,
    chunk_set: str | None,
    data_dir: Path | None,
    abstention_dataset_path: Path,
    force: bool,
) -> int:
    settings = Settings()
    directory = data_dir if data_dir is not None else settings.techqa_dir
    effective_chunk_set = (
        chunk_set
        if chunk_set is not None
        else load_manifest().chunk_set_id(ChunkerConfig())
    )
    with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
        report = prepare_retrieval_dataset(
            conn,
            techqa_dir=directory,
            chunk_set_id=effective_chunk_set,
            out_dir=out_dir,
            review_sample=review_sample,
            abstention_dataset_path=abstention_dataset_path,
            overwrite=force,
        )
    _print_retrieval_prepare_report(report)
    return 0


def _print_retrieval_freeze_summary(summary: RetrievalFreezeSummary) -> None:
    print(f"Zapisano zamrożony zestaw: {summary.target_path}")
    print(
        f"Pytania: {summary.total_items} (dev={summary.dev_items},"
        f" test={summary.test_items})"
    )
    print(
        "Zgodność splitu z zestawem S-06:"
        f" {summary.split_matches_abstention} wspólnych pytań"
    )
    print(
        f"Próbka przeglądu (n={summary.review_sample}):"
        f" valid={summary.valid_count}, invalid={summary.invalid_count},"
        f" unclear={summary.unclear_count}"
    )
    print(
        f"Poprawne powiązania w próbce: {summary.valid_rate * 100:.1f}%"
        f" ({summary.valid_count}/{summary.review_sample})"
    )


def _eval_freeze_retrieval(
    input_path: Path,
    output_path: Path,
    data_dir: Path | None,
    review_sample: int,
    abstention_dataset_path: Path,
) -> int:
    directory = data_dir if data_dir is not None else _default_techqa_dir()
    summary = validate_and_freeze_retrieval_dataset(
        input_path,
        output_path,
        directory,
        review_sample=review_sample,
        abstention_dataset_path=abstention_dataset_path,
    )
    _print_retrieval_freeze_summary(summary)
    return 0


def _print_subset(subset: SubsetFile, path: Path) -> None:
    counts = subset.counts
    print(f"Zapisano podkorpus: {path}")
    print(f"Migawka nadrzędna: {subset.parent_snapshot_id}")
    print(f"Sąsiedzi BM25 z zestawu: {subset.parameters.neighbors_chunk_set_id}")
    print(
        f"Dokumenty: {len(subset.doc_ids)} (złote: {counts.gold}, sąsiedzi BM25:"
        f" {counts.neighbors}, losowe: {counts.random}), pytania: {counts.questions}"
    )
    if len(subset.doc_ids) != subset.parameters.size:
        print(
            f"OSTRZEŻENIE: liczba dokumentów różni się od --size"
            f" {subset.parameters.size} (złote dokumenty i sąsiedzi wchodzą zawsze)."
        )
    print(f"subset_sha256: {subset.subset_sha256}")
    print(f"Migawka podkorpusu: {subset.to_snapshot_subset().snapshot_id}")


def _eval_prepare_chunking_subset(
    out_path: Path,
    size: int,
    neighbors: int,
    seed: int,
    data_dir: Path | None,
    force: bool,
) -> int:
    settings = Settings()
    directory = data_dir if data_dir is not None else settings.techqa_dir
    manifest = load_manifest()
    with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
        subset = prepare_chunking_subset(
            conn,
            techqa_dir=directory,
            out_path=out_path,
            # Sąsiedzi zawsze z punktu odniesienia na pełnej migawce.
            chunk_set_id=manifest.chunk_set_id(ChunkerConfig()),
            size=size,
            neighbors=neighbors,
            seed=seed,
            manifest=manifest,
            overwrite=force,
        )
    _print_subset(subset, out_path)
    return 0


_DEFAULT_EVAL_DIR = Path("../data/evals")
_DEFAULT_RETRIEVAL_REPORT_PATH = _DEFAULT_EVAL_DIR / "retrieval-eval-report.md"
_DEFAULT_AUDIT_REPORT_PATH = _DEFAULT_EVAL_DIR / "audit-eval-report.md"
# Pierwsze zapytanie ładuje model w Ollamie i może przekroczyć limit aplikacji.
_EVAL_EMBEDDING_TIMEOUT_S = 120.0


def _print_retrieval_run_summary(
    artifact: RetrievalRunArtifact, path: Path, *, s04_rule: bool = True
) -> None:
    result = artifact.result
    print(f"Przebieg: {artifact.run.run_name} (split {result.split})")
    print(f"Hash konfiguracji: {result.config_sha256}")
    print(
        f"Próba: n={result.dataset.active_count}, wykluczone invalid:"
        f" {result.dataset.invalid_count}, unclear: {result.dataset.unclear_count}"
    )
    for method in result.methods:
        metrics = method.metrics
        print(
            f"  {method.method:<8} recall_chunks@{PRIMARY_K}="
            f"{metrics.recall_chunks[PRIMARY_K] * 100:.1f}%"
            f"  recall_docs@{PRIMARY_K}={metrics.recall_docs[PRIMARY_K] * 100:.1f}%"
            f"  mrr_docs={metrics.mrr_docs:.3f}"
        )
    for method_name, reference in artifact.run.langfuse.items():
        print(
            f"Langfuse {method_name}: {reference.experiment_name}"
            f" ({reference.url or 'brak URL'})"
        )
    print(f"Surowy JSON: {path}")
    decision = parse_decision(result.dataset.decision)
    if s04_rule and result.split == "test" and decision is not None:
        outcome = apply_decision_rule(
            decision,
            {
                method.method: method.metrics.recall_chunks[PRIMARY_K]
                for method in result.methods
            },
        )
        print(f"Reguła decyzji: {outcome.reason}")


def _eval_reranking_retrieval(args: argparse.Namespace) -> int:
    settings = _settings_for_chunk_set(args.chunk_set)
    dataset = load_retrieval_dataset_with_metadata(
        args.dataset, args.data_dir or settings.techqa_dir, split=args.split
    )
    if args.limit is not None and args.limit < 1:
        raise ValueError("Limit pytań musi być dodatni")
    chunk_set = settings.effective_chunk_set_id()
    embedding = EmbeddingConfig.from_settings(settings)
    with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
        state = read_vector_index_state(
            conn, embedding_config_id=embedding.config_id, chunk_set_id=chunk_set
        )
        if (
            state.coverage.total == 0
            or state.coverage.missing
            or state.registered_config_sha256 != embedding.config_sha256()
        ):
            raise ValueError(
                "Brak pełnego pokrycia wektorów zgodną konfiguracją embeddingów"
            )
    embed = make_query_embedder(settings)

    async def run() -> None:
        async with await AsyncConnection.connect(
            settings.database_url, autocommit=True, connect_timeout=5
        ) as conn:
            repro = await get_chunk_set_repro_info(conn, chunk_set)
        if (
            repro.snapshot_id != dataset.metadata.snapshot_id
            or repro.variant != "sections-v1"
            or repro.state_sha256 is None
        ):
            raise ValueError(
                "Wymagana pełna migawka TechQA i sections-v1 z hashem stanu"
            )

        async def retrieve_pool(query: str) -> list[RetrievedChunk]:
            vector = await embed(query)

            async def fixed(_: str) -> list[float]:
                return vector

            async with await AsyncConnection.connect(
                settings.database_url, autocommit=True, connect_timeout=5
            ) as conn:
                return await retrieve(
                    conn,
                    query,
                    method="hybrid",
                    chunk_set_id=chunk_set,
                    k=20,
                    embed_query_fn=fixed,
                    embedding_config_id=embedding.config_id,
                )

        code_paths = [
            Path(__file__),
            Path(__file__).parent / "retrieval.py",
            Path(__file__).parent / "evals/rerank.py",
            Path(__file__).parent / "evals/reranking_runner.py",
        ]
        config = {
            "split": args.split,
            "dataset_sha256": dataset.metadata.dataset_sha256,
            "invalid_excluded": dataset.metadata.invalid_count,
            "chunk_set": repro.model_dump(mode="json"),
            "embedding": embedding.model_dump(mode="json"),
            "retrieval_params": DEFAULT_RETRIEVAL_PARAMS.model_dump(mode="json"),
            "code_sha256": {
                str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in code_paths
            },
        }
        if args.split == "test":
            from app.evals.rerank import MODEL

            if args.limit is not None:
                raise ValueError("Test wymaga pełnego zbioru")
            require_protocol(
                args.protocol,
                kind="retrieval",
                config={
                    **config,
                    "model": MODEL,
                    "pool": 20,
                    "k": 8,
                },
                items_sha256=retrieval_items_hash(dataset.items),
            )
        async with httpx.AsyncClient() as client:
            result = await run_paired(
                items=dataset.items[: args.limit],
                config=config,
                output=args.output,
                quota_path=args.quota_ledger,
                quota_limit=args.quota_limit,
                retrieve_pool=retrieve_pool,
                client=client,
                test_protocol_validated=args.split == "test",
            )
        print(f"Zapisano {len(result['questions'])} pytań: {args.output}")

    asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)
    return 0


def _eval_reranking_answers(args: argparse.Namespace) -> int:
    settings = _settings_for_chunk_set(args.chunk_set).model_copy(
        update={"answer_k": 8, "retrieval_method": "hybrid", "include_synthetic": False}
    )
    data_dir = args.data_dir or settings.techqa_dir
    dataset = load_verified_dataset_with_metadata(
        args.dataset, data_dir, split=args.split
    )
    if args.limit is not None:
        if args.limit < 1:
            raise ValueError("Limit musi być dodatni")
        dataset = dataset.model_copy(update={"items": dataset.items[: args.limit]})
    embedding = EmbeddingConfig.from_settings(settings)
    with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
        index = read_vector_index_state(
            conn,
            embedding_config_id=embedding.config_id,
            chunk_set_id=settings.effective_chunk_set_id(),
        )
        if (
            not index.coverage.total
            or index.coverage.missing
            or index.registered_config_sha256 != embedding.config_sha256()
        ):
            raise ValueError("Brak kompletnego indeksu embeddingów")

    async def run() -> None:
        from app.answering.prompts import prompt_versions as answer_prompts
        from app.evals.prompts import prompt_versions as judge_prompts
        from app.evals.rerank import MODEL

        pool = create_pool(settings.database_url)
        async with pool:
            async with pool.connection(timeout=CONNECTION_TIMEOUT_S) as conn:
                repro = await get_chunk_set_repro_info(
                    conn, settings.effective_chunk_set_id()
                )
            if (
                repro.snapshot_id != dataset.metadata.snapshot_id
                or repro.variant != "sections-v1"
                or repro.state_sha256 is None
            ):
                raise ValueError("Wymagana pełna migawka sections-v1")
            _, judge_info = make_judge_model(settings)
            code_paths = sorted(Path("app").rglob("*.py"))
            config = {
                "split": args.split,
                "arm": args.arm,
                "repeat": args.repeat,
                "dataset_sha256": hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
                "train_json_sha256": dataset.metadata.train_json_sha256,
                "chunk_set": repro.model_dump(mode="json"),
                "embedding": embedding.model_dump(mode="json"),
                "retrieval_params": DEFAULT_RETRIEVAL_PARAMS.model_dump(mode="json"),
                "chat_model": settings.chat_model,
                "chat_provider_host": urlsplit(
                    settings.openai_base_url or "https://api.openai.com"
                ).hostname,
                "judge_provider_host": urlsplit(
                    settings.eval_judge_base_url
                    or settings.openai_base_url
                    or "https://api.openai.com"
                ).hostname,
                "chat_reasoning_effort": settings.chat_reasoning_effort,
                "judge": asdict(judge_info),
                "answer_prompts": answer_prompts(),
                "judge_prompts": judge_prompts(),
                "rerank_model": MODEL,
                "chat_timeout_s": settings.chat_timeout_s,
                "answer_deadline_s": settings.answer_deadline_s,
                "judge_timeout_s": settings.eval_judge_timeout_s,
                "embedding_timeout_s": settings.embedding_timeout_s,
                "pool": 20,
                "k": 8,
                "sequential": True,
                "warmup": 1,
                "cohere_timeout_s": 30,
                "cohere_retries": 2,
                "rate_per_minute": 10,
                "code_sha256": {
                    p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in code_paths
                },
            }
            if args.split == "test":
                if args.limit is not None:
                    raise ValueError("Test wymaga pełnego zbioru")
                require_protocol(
                    args.protocol,
                    kind="answers",
                    config=config,
                    items_sha256=digest(
                        [item.model_dump(mode="json") for item in dataset.items]
                    ),
                )
            async with httpx.AsyncClient() as client:
                result = await run_answers(
                    dataset=dataset,
                    settings=settings,
                    pool=pool,
                    config=config,
                    output=args.output,
                    quota_path=args.quota_ledger,
                    quota_limit=args.quota_limit,
                    client=client,
                )
            print(f"Zapisano {len(result['questions'])} pytań: {args.output}")

    asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)
    return 0


def _freeze_reranking_protocol(args: argparse.Namespace) -> int:
    settings = Settings()
    data_dir = args.data_dir or settings.techqa_dir
    ret_dev = load_retrieval_dataset_with_metadata(
        args.retrieval_dataset, data_dir, split="dev"
    )
    ret_test = load_retrieval_dataset_with_metadata(
        args.retrieval_dataset, data_dir, split="test"
    )
    ans_dev = load_verified_dataset_with_metadata(
        args.answers_dataset, data_dir, split="dev"
    )
    ans_test = load_verified_dataset_with_metadata(
        args.answers_dataset, data_dir, split="test"
    )
    freeze_protocol(
        retrieval_path=args.retrieval_run,
        answer_paths=args.answers_run,
        output=args.output,
        retrieval_dev=ret_dev.items,
        retrieval_test=ret_test.items,
        answers_dev=ans_dev.items,
        answers_test=ans_test.items,
    )
    print(f"Zamrożono protokół: {args.output}")
    return 0


def _eval_retrieval(
    split: Split,
    methods: list[str],
    dataset_path: Path,
    out_dir: Path,
    data_dir: Path | None,
    no_langfuse: bool,
    chunk_set: str | None,
    decision_path: Path | None = None,
) -> int:
    chunking_decision = load_decision(decision_path) if decision_path else None
    settings = _settings_for_chunk_set(chunk_set)
    use_langfuse = not no_langfuse
    ensure_langfuse_ready(settings, use_langfuse=use_langfuse)
    directory = data_dir if data_dir is not None else settings.techqa_dir
    loaded = load_retrieval_dataset_with_metadata(dataset_path, directory, split=split)
    chunk_set_id = settings.effective_chunk_set_id()
    config_id = EmbeddingConfig.from_settings(settings).config_id
    embeddings = make_embeddings(
        settings.model_copy(
            update={
                "embedding_timeout_s": max(
                    settings.embedding_timeout_s, _EVAL_EMBEDDING_TIMEOUT_S
                )
            }
        )
    )

    async def embed(query: str) -> list[float]:
        return await embed_query(
            embeddings, query, dimensions=settings.embedding_dimensions
        )

    def vector_state() -> VectorIndexState:
        with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
            return read_vector_index_state(
                conn, embedding_config_id=config_id, chunk_set_id=chunk_set_id
            )

    saved: list[Path] = []

    def save_computed(computed: RetrievalRunArtifact) -> None:
        saved.append(write_retrieval_raw_run(out_dir, computed))
        print(f"Wyniki zapisane przed publikacją: {saved[0]}", flush=True)

    async def _run() -> RetrievalRunArtifact:
        async with await AsyncConnection.connect(
            settings.database_url, autocommit=True, connect_timeout=5
        ) as conn:
            repro_info = await get_chunk_set_repro_info(conn, chunk_set_id)
            subset_scope = (
                None
                if repro_info.snapshot_id == loaded.metadata.snapshot_id
                else await read_subset_scope(
                    conn,
                    repro_info.snapshot_id,
                    [item.gold_doc_id for item in loaded.items],
                )
            )
            return await run_retrieval_eval(
                dataset=loaded,
                settings=settings,
                repro_info=repro_info,
                subset_scope=subset_scope,
                retrieve_fn=make_retrieve_fn(
                    conn,
                    chunk_set_id=chunk_set_id,
                    params=DEFAULT_RETRIEVAL_PARAMS,
                    embedding_config_id=config_id,
                ),
                embed_query_fn=embed,
                vector_state_fn=vector_state,
                methods=methods,
                use_langfuse=use_langfuse,
                progress=lambda message: print(message, flush=True),
                save_computed=save_computed,
                chunking_decision=chunking_decision,
            )

    artifact = asyncio.run(_run(), loop_factory=asyncio.SelectorEventLoop)
    if saved:
        # Ten sam plik, uzupełniony o odnośniki Langfuse.
        path = saved[0]
        write_raw_run(path, artifact)
    else:
        path = write_retrieval_raw_run(out_dir, artifact)
    _print_retrieval_run_summary(artifact, path, s04_rule=chunking_decision is None)
    return 0


def _eval_freeze_retrieval_decision(
    threshold: float, dev_run: str, dataset_path: Path, runs_dir: Path
) -> int:
    path = runs_dir / f"{dev_run}.json"
    artifact = load_retrieval_run(path)
    if artifact.run.run_name != dev_run:
        raise ValueError(
            f"Plik {path} opisuje przebieg {artifact.run.run_name}, a nie {dev_run}"
        )
    evidence = dev_run_evidence(artifact)
    decision = freeze_retrieval_decision(
        dataset_path, evidence=evidence, threshold=threshold
    )
    print(f"Zapisano decyzję w {dataset_path}")
    for method, hits in evidence.hits.items():
        count = sum(hit for _, hit in hits.values())
        print(f"  dev {PRIMARY_METRIC} {method}: {count}/{len(hits)}")
    print(f"Kandydat: {decision.candidate_method}")
    print(f"Próg {PRIMARY_METRIC}: {decision.threshold}")
    print(f"Hash konfiguracji: {decision.config_sha256}")
    print(f"Przebieg dev: {decision.dev_run}, zamrożono: {decision.frozen_at}")
    return 0


def _eval_freeze_chunking_decision(
    out_path: Path,
    retrieval_paths: list[Path],
    answer_paths: list[Path],
    databases_path: Path,
    subset_path: Path,
) -> int:
    decision = freeze_from_runs(
        out_path,
        retrieval_paths=retrieval_paths,
        answer_paths=answer_paths,
        databases=load_databases(databases_path),
        subset_path=subset_path,
    )
    print(f"Zapisano decyzję: {out_path}")
    for run in decision.dev_runs:
        print(
            f"  {run.chunk_set_id}: recall_docs@8 {run.hits}/{run.n}, cytaty"
            f" {run.citation_support:.3f}, budżet {run.budget_hits}/{run.n},"
            f" tokeny odpowiedzi/pytanie {run.mean_tokens:.1f}"
        )
    print(f"Zwycięzca: {decision.winner_chunk_set_id}")
    return 0


def _eval_report_chunking(
    decision_path: Path,
    databases_path: Path,
    prices_path: Path,
    out_path: Path,
    test_paths: list[Path],
    facts_path: Path | None,
) -> int:
    render_report(
        decision_path,
        databases=load_databases(databases_path),
        prices_path=prices_path,
        out=out_path,
        test_paths=test_paths,
        facts_path=facts_path,
    )
    print(f"Raport Markdown: {out_path}")
    print(f"Raport JSON: {out_path.with_suffix('.json')}")
    return 0


def _eval_compare_retrieval(first: Path, second: Path) -> int:
    comparison = compare_raw_runs(first, second)
    verdict = "identyczne" if comparison.identical else "RÓŻNE"
    print(f"Sekcje result: {verdict}")
    for difference in comparison.differences:
        print(f"  {difference}")
    print(f"Pytania o różnym wektorze zapytania: {comparison.differing_query_vectors}")
    return 0 if comparison.identical else 1


def _eval_report_retrieval(
    test_run: str,
    dev_run: str | None,
    repeat_run: str | None,
    runs_dir: Path,
    out_path: Path,
    build: EmbeddingBuildFacts,
    notes: list[str],
) -> int:
    test_path = runs_dir / f"{test_run}.json"
    test = load_retrieval_run(test_path)
    if dev_run is None:
        decision = parse_decision(test.result.dataset.decision)
        if decision is None:
            raise ValueError("Przebieg testowy nie ma zamrożonej decyzji")
        dev_run = decision.dev_run
    repeat = (
        None
        if repeat_run is None
        else RepeatRun(
            run_name=repeat_run,
            comparison=compare_raw_runs(test_path, runs_dir / f"{repeat_run}.json"),
        )
    )
    report = render_retrieval_report(
        dev=load_retrieval_run(runs_dir / f"{dev_run}.json"),
        test=test,
        build=build,
        repeat=repeat,
        notes=notes,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8", newline="\n")
    print(f"Raport Markdown: {out_path}")
    return 0


def _print_eval_summary(
    artifact: EvalRunArtifact,
    raw_path: Path,
    report_path: Path,
    audit_json_path: Path,
    audit_md_path: Path,
) -> None:
    s = artifact.summary
    abst = (
        f"{s.abstention_accuracy * 100:.1f}%"
        if s.abstention_accuracy is not None
        else "n/d"
    )
    frr = (
        f"{s.false_refusal_rate * 100:.1f}%"
        if s.false_refusal_rate is not None
        else "n/d"
    )
    print(f"Przebieg: {artifact.config.run_name}")
    print(f"Ocenione: {s.n_evaluated}/{s.n_total} (failed={s.n_failed})")
    print(
        f"Sprawdzian 2a: abstention_accuracy={abst}"
        f" (n={s.n_unanswerable_eval}), false_refusal_rate={frr}"
        f" (n={s.n_answerable_eval})"
    )
    if artifact.langfuse_run_id:
        print(
            f"Langfuse run: {artifact.langfuse_run_id}"
            f" ({artifact.langfuse_run_url or 'brak URL'})"
        )
    print(f"Surowy JSON: {raw_path}")
    print(f"Raport Markdown: {report_path}")
    print(f"Arkusz audytu JSON: {audit_json_path}")
    print(f"Arkusz audytu Markdown: {audit_md_path}")


def _eval_abstention(
    dataset_path: Path,
    split: EvalSplit,
    limit: int | None,
    concurrency: int,
    out_dir: Path,
    report_out: Path | None,
    no_langfuse: bool,
    yes: bool,
    chunk_set: str | None,
) -> int:
    settings = _settings_for_chunk_set(chunk_set)
    use_langfuse = not no_langfuse
    ensure_langfuse_ready(settings, use_langfuse=use_langfuse)

    loaded = load_verified_dataset_with_metadata(
        dataset_path, settings.techqa_dir, split=split
    )
    selected_items = (
        list(loaded.items[:limit]) if limit is not None else list(loaded.items)
    )
    chat_model = make_chat_model(settings)
    judge_model, judge_info = make_judge_model(settings)
    _print_vector_warnings(settings)

    if not yes:
        confirmed = confirm_eval_run(
            items=selected_items,
            split=split,
            chat_model=settings.chat_model,
            chat_reasoning_effort=settings.chat_reasoning_effort,
            judge_model_info=judge_info,
            use_langfuse=use_langfuse,
            dataset_name=DEFAULT_LANGFUSE_DATASET_NAME,
        )
        if not confirmed:
            print("Przerwano przebieg ewaluacji.")
            return 0

    async def _run() -> EvalRunArtifact:
        pool = create_pool(settings.database_url)
        async with pool:
            return await run_abstention_eval(
                dataset=loaded,
                settings=settings,
                pool=pool,
                split=split,
                limit=limit,
                concurrency=concurrency,
                use_langfuse=use_langfuse,
                chat_model=chat_model,
                judge_model=judge_model,
                judge_model_info=judge_info,
            )

    artifact = asyncio.run(_run(), loop_factory=asyncio.SelectorEventLoop)
    raw_path = out_dir / f"{artifact.config.run_name}.json"
    write_raw_run(raw_path, artifact)

    md_path = (
        report_out
        if report_out is not None
        else out_dir / f"{artifact.config.run_name}.md"
    )
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(render_markdown_report(artifact), encoding="utf-8")

    audit_entries = sample_for_manual_audit(artifact)
    audit_json_path, audit_md_path = export_manual_audit(
        audit_entries, out_dir, artifact.config.run_name
    )

    _print_eval_summary(artifact, raw_path, md_path, audit_json_path, audit_md_path)
    return _check_fallbacks(
        artifact.config.retrieval_method, [item.retrieval for item in artifact.items]
    )


def _print_agreement_summary(summary: JudgeAgreementSummary) -> None:
    def _pct(val: float | None) -> str:
        return f"{val * 100:.1f}%" if val is not None else "n/d"

    def _kappa(val: float | None, note: str | None) -> str:
        if val is not None:
            return f"{val:.3f}"
        return f"n/d ({note})" if note else "n/d"

    print(f"Próbka / ocenione ręcznie: {summary.n_sampled} / {summary.n_reviewed}")
    print(
        f"Wsparcie cytatów (n={summary.n_citation_pairs}):"
        f" zgodność={_pct(summary.citation_agreement_rate)},"
        f" kappa={_kappa(summary.citation_cohens_kappa, summary.citation_kappa_note)}"
    )
    print(
        f"Zgodność referencyjna (n={summary.n_reference_pairs}):"
        f" zgodność={_pct(summary.reference_agreement_rate)},"
        f" kappa={_kappa(summary.reference_cohens_kappa, summary.reference_kappa_note)}"
    )
    if summary.n_abstained_sampled > 0:
        print(
            f"Warstwa abstained (przegląd jakościowy):"
            f" {summary.n_abstained_reviewed}/{summary.n_abstained_sampled} ocenionych"
            f" (uzasadnione={summary.abstained_justified_count},"
            f" nieuzasadnione={summary.abstained_unjustified_count})"
        )


def _eval_judge_agreement(
    run_path: Path,
    audit_path: Path,
    report_out: Path | None,
) -> int:
    summary = evaluate_judge_agreement(run_path, audit_path)
    _print_agreement_summary(summary)
    if report_out is not None:
        artifact = EvalRunArtifact.model_validate_json(
            run_path.read_text(encoding="utf-8")
        )
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(
            render_markdown_report(artifact, agreement=summary),
            encoding="utf-8",
        )
        print(f"Zaktualizowano raport Markdown: {report_out}")
    return 0


def _print_conflicts_summary(
    artifact: ConflictEvalRunArtifact,
    raw_path: Path,
    report_path: Path,
) -> None:
    s = artifact.summary

    def _pct(val: float | None) -> str:
        return f"{val * 100:.1f}%" if val is not None else "n/d"

    print(f"Przebieg: {artifact.config.run_name}")
    print(f"Ocenione: {s.n_evaluated}/{s.n_total} (failed={s.n_failed})")
    print(
        f"Sprawdzian 2b: overall_state_accuracy={_pct(s.overall_state_accuracy)},"
        f" scope_distinction_accuracy={_pct(s.scope_distinction_accuracy)},"
        " different_version_misclassified_as_contradiction="
        f"{s.different_version_misclassified_as_contradiction},"
        f" false_conflict_rate={_pct(s.false_conflict_rate)},"
        f" citation_invariants_pass_rate={_pct(s.citation_invariants_pass_rate)}"
    )
    if artifact.langfuse_run_id:
        print(
            f"Langfuse run: {artifact.langfuse_run_id}"
            f" ({artifact.langfuse_run_url or 'brak URL'})"
        )
    print(f"Surowy JSON: {raw_path}")
    print(f"Raport Markdown: {report_path}")


def _eval_conflicts(
    dataset_path: Path,
    limit: int | None,
    concurrency: int,
    out_dir: Path,
    report_out: Path | None,
    no_langfuse: bool,
    yes: bool,
) -> int:
    settings = Settings()
    use_langfuse = not no_langfuse
    ensure_langfuse_ready(settings, use_langfuse=use_langfuse)

    loaded = load_conflicts_dataset(dataset_path)
    selected_items = (
        list(loaded.items[:limit]) if limit is not None else list(loaded.items)
    )
    chat_model = make_chat_model(settings)
    _print_vector_warnings(settings)

    if not yes:
        confirmed = confirm_conflicts_eval_run(
            items=selected_items,
            chat_model=settings.chat_model,
            chat_reasoning_effort=settings.chat_reasoning_effort,
            use_langfuse=use_langfuse,
            dataset_name=DEFAULT_CONFLICTS_LANGFUSE_DATASET_NAME,
        )
        if not confirmed:
            print("Przerwano przebieg ewaluacji.")
            return 0

    async def _run() -> ConflictEvalRunArtifact:
        pool = create_pool(settings.database_url)
        async with pool:
            return await run_conflicts_eval(
                dataset=loaded,
                settings=settings,
                pool=pool,
                limit=limit,
                concurrency=concurrency,
                use_langfuse=use_langfuse,
                chat_model=chat_model,
            )

    artifact = asyncio.run(_run(), loop_factory=asyncio.SelectorEventLoop)
    raw_path = out_dir / f"{artifact.config.run_name}.json"
    write_conflicts_raw_run(raw_path, artifact)

    md_path = (
        report_out
        if report_out is not None
        else out_dir / f"{artifact.config.run_name}.md"
    )
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(render_conflicts_markdown_report(artifact), encoding="utf-8")

    _print_conflicts_summary(artifact, raw_path, md_path)
    return _check_fallbacks(
        artifact.config.retrieval_method, [item.retrieval for item in artifact.items]
    )


def main(argv: Sequence[str] | None = None) -> int:
    # Konsola Windows domyślnie nie jest UTF-8; polskie komunikaty i treść dokumentów.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True, metavar="polecenie")
    reranking = commands.add_parser("eval-reranking", help="eksperyment z rerankingiem")
    reranking_commands = reranking.add_subparsers(
        dest="reranking_command", required=True
    )
    reranking_retrieval = reranking_commands.add_parser("retrieval")
    reranking_retrieval.add_argument("--split", choices=("dev", "test"), default="dev")
    reranking_retrieval.add_argument(
        "--dataset", type=Path, default=DEFAULT_RETRIEVAL_DATASET_PATH
    )
    reranking_retrieval.add_argument("--data-dir", type=Path, default=None)
    reranking_retrieval.add_argument(
        "--protocol", type=Path, default=Path("evals/reranking/protocol.json")
    )
    reranking_retrieval.add_argument("--chunk-set", default=None)
    reranking_retrieval.add_argument(
        "--limit", type=int, default=None, help="liczba pytań dev do próbki"
    )
    reranking_retrieval.add_argument(
        "--output",
        type=Path,
        default=Path("../data/evals/reranking/retrieval-dev.json"),
    )
    reranking_retrieval.add_argument(
        "--quota-ledger", type=Path, default=Path("../data/evals/reranking/quota.json")
    )
    reranking_retrieval.add_argument(
        "--quota-limit",
        type=int,
        required=True,
        help="dostępny limit prób dla wskazanego ledgeru",
    )
    reranking_answers = reranking_commands.add_parser("answers")
    reranking_answers.add_argument("--split", choices=("dev", "test"), default="dev")
    reranking_answers.add_argument(
        "--dataset", type=Path, default=DEFAULT_ABSTENTION_DATASET_PATH
    )
    reranking_answers.add_argument("--data-dir", type=Path, default=None)
    reranking_answers.add_argument(
        "--protocol", type=Path, default=Path("evals/reranking/protocol.json")
    )
    reranking_answers.add_argument("--chunk-set", default=None)
    reranking_answers.add_argument("--limit", type=int, default=None)
    reranking_answers.add_argument(
        "--arm", choices=("baseline", "reranked"), required=True
    )
    reranking_answers.add_argument("--repeat", type=int, choices=(1, 2), required=True)
    reranking_answers.add_argument("--output", type=Path, required=True)
    reranking_answers.add_argument(
        "--quota-ledger", type=Path, default=Path("../data/evals/reranking/quota.json")
    )
    reranking_answers.add_argument("--quota-limit", type=int, required=True)
    reranking_freeze = reranking_commands.add_parser("freeze")
    reranking_freeze.add_argument("--retrieval-run", type=Path, required=True)
    reranking_freeze.add_argument("--answers-run", type=Path, nargs=4, required=True)
    reranking_freeze.add_argument(
        "--retrieval-dataset", type=Path, default=DEFAULT_RETRIEVAL_DATASET_PATH
    )
    reranking_freeze.add_argument(
        "--answers-dataset", type=Path, default=DEFAULT_ABSTENTION_DATASET_PATH
    )
    reranking_freeze.add_argument("--data-dir", type=Path, default=None)
    reranking_freeze.add_argument(
        "--output", type=Path, default=Path("evals/reranking/protocol.json")
    )
    commands.add_parser("migrate", help="stosuje brakujące migracje schematu")
    importer = commands.add_parser(
        "import-techqa", help="importuje migawkę TechQA do bazy"
    )
    importer.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="katalog z danymi (domyślnie TECHQA_DIR)",
    )
    importer.add_argument(
        "--chunker",
        choices=CHUNKER_VARIANTS,
        default=ChunkerConfig.variant,
        help="wariant chunkera; import buduje tylko jego zestaw fragmentów",
    )
    importer.add_argument(
        "--subset",
        type=Path,
        default=None,
        help="plik podkorpusu; importuje go jako osobną migawkę",
    )
    importer.add_argument(
        "--llm-concurrency",
        type=int,
        default=DEFAULT_CONCURRENCY,
        help="warianty z LLM: liczba równoległych wywołań (domyślnie %(default)s)",
    )
    importer.add_argument(
        "--llm-timeout",
        type=float,
        default=DEFAULT_LLM_TIMEOUT_S,
        help="warianty z LLM: limit jednego wywołania w s (domyślnie %(default)s)",
    )
    importer.add_argument(
        "--llm-cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help="warianty z LLM: pamięć podręczna i zużycie (domyślnie %(default)s)",
    )
    subset_preparer = commands.add_parser(
        "eval-prepare-chunking-subset",
        help="wyznacza zamrożony podkorpus eksperymentu z chunkingiem",
    )
    subset_preparer.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_SUBSET_PATH,
        help=f"docelowy plik (domyślnie {DEFAULT_SUBSET_PATH.as_posix()})",
    )
    subset_preparer.add_argument(
        "--size",
        type=int,
        default=DEFAULT_SUBSET_SIZE,
        help=f"docelowa liczba dokumentów (domyślnie {DEFAULT_SUBSET_SIZE})",
    )
    subset_preparer.add_argument(
        "--neighbors",
        type=int,
        default=DEFAULT_SUBSET_NEIGHBORS,
        help=f"dokumenty BM25 na pytanie (domyślnie {DEFAULT_SUBSET_NEIGHBORS})",
    )
    subset_preparer.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SUBSET_SEED,
        help=f"ziarno losowego dopełnienia (domyślnie {DEFAULT_SUBSET_SEED})",
    )
    subset_preparer.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="katalog z danymi TechQA (domyślnie TECHQA_DIR)",
    )
    subset_preparer.add_argument(
        "--force",
        action="store_true",
        help="zastępuje istniejący (zamrożony) plik podkorpusu",
    )
    synthetic = commands.add_parser(
        "import-synthetic-conflicts",
        help="importuje migawkę syntetyczną synthetic@v1 (dokumenty autorskie)",
    )
    synthetic.add_argument(
        "--file",
        type=Path,
        default=None,
        help="plik documents.json (domyślnie app/synthetic/documents.json)",
    )
    demo_audits = commands.add_parser(
        "import-demo-audits",
        help="seeduje 4 przykłady demo audytów z pilotażu (idempotentnie)",
    )
    demo_audits.add_argument(
        "--file",
        type=Path,
        default=None,
        help="plik demo_audits.json (domyślnie app/auditing/demo_audits.json)",
    )
    demo_audits.add_argument(
        "--chunk-set",
        default=None,
        help="id zestawu fragmentów (domyślnie aktywny zestaw TechQA)",
    )
    searcher = commands.add_parser(
        "search", help="wyszukuje fragmenty (BM25 albo tsvector)"
    )
    searcher.add_argument("query", metavar="QUERY", help="zapytanie")
    searcher.add_argument("--method", choices=("bm25", "fts"), default="bm25")
    searcher.add_argument("--k", type=int, default=10, help="liczba wyników")
    searcher.add_argument(
        "--chunk-set",
        default=None,
        help="id zestawu (domyślnie techqa@<rewizja>/sections-v1)",
    )
    searcher.add_argument(
        "--include-synthetic",
        action="store_true",
        help="dołącza zestaw syntetyczny (synthetic@v1/sections-v1)",
    )
    builder = commands.add_parser(
        "build-embeddings",
        help="buduje brakujące wektory fragmentów (idempotentnie, z wznawianiem)",
    )
    builder.add_argument(
        "--chunk-set-id",
        dest="chunk_set_ids",
        action="append",
        default=None,
        help="id zestawu; można powtórzyć (domyślnie aktywny TechQA i syntetyczny)",
    )
    builder.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="liczba tekstów w paczce (domyślnie EMBEDDING_BATCH_SIZE)",
    )
    preparer = commands.add_parser(
        "eval-prepare-abstention",
        help="eksportuje kandydatów abstynencji z top-k BM25 do weryfikacji",
    )
    preparer.add_argument(
        "--out-dir",
        type=Path,
        default=Path("../data/evals"),
        help="katalog wyjściowy (domyślnie ../data/evals)",
    )
    preparer.add_argument(
        "--unanswerable",
        type=int,
        default=80,
        help="liczba kandydatów is_impossible=true (domyślnie 80)",
    )
    preparer.add_argument(
        "--answerable",
        type=int,
        default=60,
        help="liczba kandydatów is_impossible=false (domyślnie 60)",
    )
    preparer.add_argument(
        "--k",
        type=int,
        default=10,
        help="liczba trafień BM25 na kandydata (domyślnie 10)",
    )
    preparer.add_argument(
        "--chunk-set",
        default=None,
        help="id zestawu fragmentów (domyślnie techqa@<rewizja>/sections-v1)",
    )
    preparer.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="katalog z danymi TechQA (domyślnie TECHQA_DIR)",
    )
    preparer.add_argument(
        "--force",
        action="store_true",
        help="pozwól nadpisać istniejący plik abstention-labels-template.json",
    )
    freezer = commands.add_parser(
        "eval-freeze-abstention",
        help="waliduje szablon etykiet i zapisuje zamrożony plik abstention-dataset",
    )
    freezer.add_argument(
        "--input",
        dest="input_path",
        type=Path,
        required=True,
        help="ścieżka do uzupełnionego szablonu etykiet JSON",
    )
    freezer.add_argument(
        "--output",
        dest="output_path",
        type=Path,
        default=Path("evals/abstention-dataset.json"),
        help="docelowa ścieżka zamrożonego pliku etykiet",
    )
    freezer.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="katalog z danymi TechQA (domyślnie TECHQA_DIR)",
    )
    audit_preparer = commands.add_parser(
        "eval-prepare-audit-test",
        help="losuje kandydatów i tworzy pusty szablon zestawu testowego audytu",
    )
    audit_preparer.add_argument(
        "--out-dir",
        type=Path,
        default=Path("../data/evals"),
        help="katalog wyjściowy (domyślnie ../data/evals)",
    )
    audit_preparer.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="katalog z danymi TechQA (domyślnie TECHQA_DIR)",
    )
    audit_preparer.add_argument(
        "--force",
        action="store_true",
        help="zastępuje zmienione pliki (po zrobieniu kopii zapasowych)",
    )
    audit_freezer = commands.add_parser(
        "eval-freeze-audit-dataset",
        help="waliduje plik roboczy i zamraża zestaw ewaluacji audytu",
    )
    audit_freezer.add_argument(
        "--input",
        dest="input_path",
        type=Path,
        required=True,
        help="plik roboczy zestawu (JSON)",
    )
    audit_freezer.add_argument(
        "--approved-at",
        required=True,
        help="data zatwierdzenia etykiet przez właściciela projektu (RRRR-MM-DD)",
    )
    audit_freezer.add_argument(
        "--output",
        dest="output_path",
        type=Path,
        default=None,
        help="docelowy plik (domyślnie evals/audit-<split>-dataset.json)",
    )
    audit_eval = commands.add_parser(
        "eval-audit",
        help="uruchamia ewaluację audytu na zamrożonym zestawie",
    )
    audit_eval.add_argument(
        "--split",
        choices=("dev", "test"),
        required=True,
        help="test wymaga zamrożonych progów i tej samej konfiguracji",
    )
    audit_eval.add_argument(
        "--scope",
        choices=("assigned-docs", "full-corpus"),
        required=True,
        help="wyszukiwanie w dokumentach przypadku albo w całej migawce TechQA",
    )
    audit_eval.add_argument(
        "--limit",
        type=int,
        default=None,
        help="tylko dev: pierwsze N przypadków (przebieg jest wtedy nieważny)",
    )
    audit_eval.add_argument(
        "--no-langfuse",
        action="store_true",
        help="uruchamia lokalnie bez zapisu eksperymentu w Langfuse Cloud",
    )
    audit_eval.add_argument(
        "--yes",
        action="store_true",
        help="pomija bramkę potwierdzenia kosztu przed startem",
    )
    audit_thresholds = commands.add_parser(
        "eval-freeze-audit-thresholds",
        help="zapisuje progi zgodności audytu podane przez użytkownika",
    )
    audit_thresholds.add_argument(
        "--claim-threshold",
        type=float,
        required=True,
        help="próg zgodności tez jako ułamek od 0 do 1, ustalony przez człowieka",
    )
    audit_thresholds.add_argument(
        "--note-threshold",
        type=float,
        required=True,
        help="próg zgodności notatek jako ułamek od 0 do 1, ustalony przez człowieka",
    )
    audit_thresholds.add_argument(
        "--dev-run",
        required=True,
        help="nazwa ważnego przebiegu dev assigned-docs (bez .json)",
    )
    audit_thresholds.add_argument(
        "--runs-dir",
        type=Path,
        default=_DEFAULT_EVAL_DIR,
        help="katalog surowych zapisów (domyślnie ../data/evals)",
    )
    audit_reporter = commands.add_parser(
        "eval-report-audit",
        help="generuje raport Markdown z surowych zapisów ewaluacji audytu",
    )
    audit_reporter.add_argument(
        "--run",
        dest="run_names",
        action="append",
        required=True,
        help=(
            "nazwa przebiegu (bez .json); można powtórzyć. Przebiegi testowe z"
            " katalogu dochodzą zawsze"
        ),
    )
    audit_reporter.add_argument(
        "--runs-dir",
        type=Path,
        default=_DEFAULT_EVAL_DIR,
        help="katalog surowych zapisów (domyślnie ../data/evals)",
    )
    audit_reporter.add_argument(
        "--out",
        type=Path,
        default=_DEFAULT_AUDIT_REPORT_PATH,
        help="docelowy plik raportu (domyślnie ../data/evals/audit-eval-report.md)",
    )
    audit_reporter.add_argument(
        "--note",
        dest="notes",
        action="append",
        default=[],
        help="uwaga użytkownika do raportu (bez treści TechQA); można powtórzyć",
    )
    retrieval_preparer = commands.add_parser(
        "eval-prepare-retrieval",
        help="przygotowuje zestaw pytań i próbkę dev do przeglądu powiązań",
    )
    retrieval_preparer.add_argument(
        "--out-dir",
        type=Path,
        default=Path("../data/evals"),
        help="katalog wyjściowy (domyślnie ../data/evals)",
    )
    retrieval_preparer.add_argument(
        "--review-sample",
        type=int,
        default=DEFAULT_REVIEW_SAMPLE,
        help=f"liczba pytań dev do przeglądu (domyślnie {DEFAULT_REVIEW_SAMPLE})",
    )
    retrieval_preparer.add_argument(
        "--chunk-set",
        default=None,
        help="id zestawu fragmentów (domyślnie techqa@<rewizja>/sections-v1)",
    )
    retrieval_preparer.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="katalog z danymi TechQA (domyślnie TECHQA_DIR)",
    )
    retrieval_preparer.add_argument(
        "--abstention-dataset",
        type=Path,
        default=DEFAULT_ABSTENTION_DATASET_PATH,
        help="zamrożony zestaw S-06 do kontroli zgodności splitu",
    )
    retrieval_preparer.add_argument(
        "--force",
        action="store_true",
        help="zastępuje istniejące pliki przeglądu (po zrobieniu kopii zapasowych)",
    )
    retrieval_freezer = commands.add_parser(
        "eval-freeze-retrieval",
        help="waliduje etykiety przeglądu i zapisuje zamrożony retrieval-dataset",
    )
    retrieval_freezer.add_argument(
        "--input",
        dest="input_path",
        type=Path,
        default=Path("../data/evals") / TEMPLATE_JSON_FILENAME,
        help="uzupełniony szablon etykiet JSON",
    )
    retrieval_freezer.add_argument(
        "--output",
        dest="output_path",
        type=Path,
        default=DEFAULT_RETRIEVAL_DATASET_PATH,
        help="docelowa ścieżka zamrożonego zestawu",
    )
    retrieval_freezer.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="katalog z danymi TechQA (domyślnie TECHQA_DIR)",
    )
    retrieval_freezer.add_argument(
        "--review-sample",
        type=int,
        default=DEFAULT_REVIEW_SAMPLE,
        help="liczność próbki użyta przy przygotowaniu",
    )
    retrieval_freezer.add_argument(
        "--abstention-dataset",
        type=Path,
        default=DEFAULT_ABSTENTION_DATASET_PATH,
        help="zamrożony zestaw S-06 do kontroli zgodności splitu",
    )
    retrieval_eval = commands.add_parser(
        "eval-retrieval",
        help="porównuje metody wyszukiwania (Recall@k) na splicie dev albo test",
    )
    retrieval_eval.add_argument(
        "--split",
        choices=("dev", "test"),
        required=True,
        help="test wymaga zamrożonej decyzji dla tej samej konfiguracji",
    )
    retrieval_eval.add_argument(
        "--methods",
        nargs="+",
        choices=ALL_METHODS,
        default=list(ALL_METHODS),
        help="metody do przebiegu (domyślnie wszystkie)",
    )
    retrieval_eval.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_RETRIEVAL_DATASET_PATH,
        help="zamrożony zestaw pytań",
    )
    retrieval_eval.add_argument(
        "--chunk-set",
        default=None,
        help="id zestawu fragmentów (domyślnie CHUNK_SET_ID albo aktywny TechQA)",
    )
    retrieval_eval.add_argument(
        "--decision",
        type=Path,
        default=None,
        help="decyzja S-12; przy --split test zastępuje bramkę decyzji S-04",
    )
    retrieval_eval.add_argument(
        "--out-dir",
        type=Path,
        default=_DEFAULT_EVAL_DIR,
        help="katalog na surowy zapis JSON (domyślnie ../data/evals)",
    )
    retrieval_eval.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="katalog z danymi TechQA (domyślnie TECHQA_DIR)",
    )
    retrieval_eval.add_argument(
        "--no-langfuse",
        action="store_true",
        help="uruchamia lokalnie bez zapisu eksperymentów w Langfuse Cloud",
    )
    chunking_freezer = commands.add_parser(
        "eval-freeze-chunking-decision",
        help="zamraża zwycięzcę eksperymentu z chunkingiem z przebiegów dev",
    )
    chunking_freezer.add_argument(
        "--dev-run",
        action="append",
        type=Path,
        required=True,
        help="surowy JSON eval-retrieval dev; po jednym na wariant",
    )
    chunking_freezer.add_argument(
        "--answer-run",
        action="append",
        type=Path,
        required=True,
        help="surowy JSON eval-abstention dev, w kolejności --dev-run",
    )
    chunking_freezer.add_argument(
        "--databases",
        type=Path,
        required=True,
        help="JSON poza repozytorium: id zestawu -> adres bazy wariantu",
    )
    chunking_freezer.add_argument(
        "--subset", type=Path, default=DEFAULT_SUBSET_PATH, help="plik podkorpusu"
    )
    chunking_freezer.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_CHUNKING_DECISION_PATH,
        help="plik decyzji; istniejącego polecenie nie zastąpi",
    )
    chunking_reporter = commands.add_parser(
        "eval-report-chunking",
        help="generuje tabelę porównawczą wariantów chunkingu (Markdown i JSON)",
    )
    chunking_reporter.add_argument(
        "--decision", type=Path, required=True, help="zamrożona decyzja S-12"
    )
    chunking_reporter.add_argument(
        "--databases",
        type=Path,
        required=True,
        help="JSON poza repozytorium: id zestawu -> adres bazy wariantu",
    )
    chunking_reporter.add_argument(
        "--prices",
        type=Path,
        default=DEFAULT_PRICES_PATH,
        help="cennik modeli",
    )
    chunking_reporter.add_argument(
        "--test-run",
        action="append",
        type=Path,
        default=[],
        help="surowy JSON eval-retrieval test; można powtórzyć",
    )
    chunking_reporter.add_argument(
        "--build-facts",
        type=Path,
        default=None,
        help="JSON: id zestawu -> usage_path i embedding_seconds",
    )
    chunking_reporter.add_argument(
        "--out", type=Path, required=True, help="docelowy plik Markdown"
    )
    decision_freezer = commands.add_parser(
        "eval-freeze-retrieval-decision",
        help="zapisuje w zestawie kandydata z przebiegu dev i podany próg",
    )
    decision_freezer.add_argument(
        "--threshold",
        type=float,
        required=True,
        help="próg recall_chunks@8 jako ułamek od 0 do 1, ustalony przez człowieka",
    )
    decision_freezer.add_argument(
        "--dev-run", required=True, help="nazwa przebiegu dev (bez .json)"
    )
    decision_freezer.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_RETRIEVAL_DATASET_PATH,
        help="zamrożony zestaw pytań",
    )
    decision_freezer.add_argument(
        "--runs-dir",
        type=Path,
        default=_DEFAULT_EVAL_DIR,
        help="katalog surowych zapisów (domyślnie ../data/evals)",
    )
    comparer = commands.add_parser(
        "eval-compare-retrieval",
        help="sprawdza, czy dwa surowe zapisy mają identyczne wyniki",
    )
    comparer.add_argument("first", type=Path, help="pierwszy plik JSON")
    comparer.add_argument("second", type=Path, help="drugi plik JSON")
    reporter = commands.add_parser(
        "eval-report-retrieval",
        help="generuje raport Markdown z surowych zapisów dev i test",
    )
    reporter.add_argument(
        "--test-run", required=True, help="nazwa przebiegu testowego (bez .json)"
    )
    reporter.add_argument(
        "--dev-run",
        default=None,
        help="nazwa przebiegu dev (domyślnie z decyzji)",
    )
    reporter.add_argument(
        "--repeat-run",
        default=None,
        help="nazwa drugiego przebiegu testowego do sprawdzenia odtwarzalności",
    )
    reporter.add_argument(
        "--runs-dir",
        type=Path,
        default=_DEFAULT_EVAL_DIR,
        help="katalog surowych zapisów (domyślnie ../data/evals)",
    )
    reporter.add_argument(
        "--out",
        type=Path,
        default=_DEFAULT_RETRIEVAL_REPORT_PATH,
        help="docelowy plik raportu (domyślnie ../data/evals/retrieval-eval-report.md)",
    )
    reporter.add_argument(
        "--build-chunks", type=int, default=None, help="liczba zbudowanych wektorów"
    )
    reporter.add_argument(
        "--build-seconds", type=float, default=None, help="czas budowy wektorów"
    )
    reporter.add_argument(
        "--build-batch-size", type=int, default=None, help="paczka przy budowie"
    )
    reporter.add_argument("--hardware", default=None, help="opis sprzętu")
    reporter.add_argument(
        "--note",
        dest="notes",
        action="append",
        default=[],
        help="uwaga operatora do raportu (bez treści TechQA); można powtórzyć",
    )
    evaluator = commands.add_parser(
        "eval-abstention",
        help=(
            "uruchamia ewaluację abstynencji i jakości odpowiedzi (Sprawdzian 1b i 2a)"
        ),
    )
    evaluator.add_argument(
        "--dataset",
        type=Path,
        default=Path("evals/abstention-dataset.json"),
        help="ścieżka do zamrożonego pliku etykiet JSON",
    )
    evaluator.add_argument(
        "--chunk-set",
        default=None,
        help="id zestawu fragmentów (domyślnie CHUNK_SET_ID albo aktywny TechQA)",
    )
    evaluator.add_argument(
        "--split",
        choices=("dev", "test", "all"),
        default="all",
        help="split zbioru do ewaluacji (domyślnie all)",
    )
    evaluator.add_argument(
        "--limit",
        type=int,
        default=None,
        help="opcjonalny limit liczby pytań",
    )
    evaluator.add_argument(
        "--concurrency",
        type=int,
        default=2,
        help="maksymalna liczba równoległych pytań (domyślnie 2)",
    )
    evaluator.add_argument(
        "--out-dir",
        type=Path,
        default=Path("../data/evals"),
        help="katalog na surowy zapis JSON i domyślny raport MD",
    )
    evaluator.add_argument(
        "--report-out",
        type=Path,
        default=None,
        help="opcjonalna ścieżka docelowa raportu Markdown",
    )
    evaluator.add_argument(
        "--no-langfuse",
        action="store_true",
        help="uruchamia lokalnie bez zapisu eksperymentu w Langfuse Cloud",
    )
    evaluator.add_argument(
        "--yes",
        action="store_true",
        help="pomija bramkę potwierdzenia kosztu przed startem",
    )
    agreement_cmd = commands.add_parser(
        "eval-judge-agreement",
        help="oblicza zgodność sędziego LLM z ocenami człowieka (Cohen's kappa)",
    )
    agreement_cmd.add_argument(
        "--run",
        dest="run_path",
        type=Path,
        required=True,
        help="ścieżka do surowego zapisu przebiegu JSON",
    )
    agreement_cmd.add_argument(
        "--audit",
        dest="audit_path",
        type=Path,
        required=True,
        help="ścieżka do uzupełnionego pliku audytu ręcznego JSON",
    )
    agreement_cmd.add_argument(
        "--report-out",
        type=Path,
        default=None,
        help="opcjonalna ścieżka docelowa raportu Markdown z sekcją walidacji",
    )
    conflicts_cmd = commands.add_parser(
        "eval-conflicts",
        help="uruchamia ewaluację wykrywania sprzecznych źródeł (Sprawdzian 2b)",
    )
    conflicts_cmd.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_CONFLICTS_DATASET_PATH,
        help="ścieżka do zbioru conflicts-dataset.json",
    )
    conflicts_cmd.add_argument(
        "--limit",
        type=int,
        default=None,
        help="opcjonalny limit liczby przypadków",
    )
    conflicts_cmd.add_argument(
        "--concurrency",
        type=int,
        default=2,
        help="maksymalna liczba równoległych pytań (domyślnie 2)",
    )
    conflicts_cmd.add_argument(
        "--out-dir",
        type=Path,
        default=Path("../data/evals"),
        help="katalog na surowy zapis JSON i domyślny raport MD",
    )
    conflicts_cmd.add_argument(
        "--report-out",
        type=Path,
        default=None,
        help="opcjonalna ścieżka docelowa raportu Markdown",
    )
    conflicts_cmd.add_argument(
        "--no-langfuse",
        action="store_true",
        help="uruchamia lokalnie bez zapisu eksperymentu w Langfuse Cloud",
    )
    conflicts_cmd.add_argument(
        "--yes",
        action="store_true",
        help="pomija bramkę potwierdzenia kosztu przed startem",
    )
    args = parser.parse_args(argv)

    try:
        if args.command == "eval-reranking":
            if args.reranking_command == "freeze":
                return _freeze_reranking_protocol(args)
            if args.reranking_command == "answers":
                return _eval_reranking_answers(args)
            return _eval_reranking_retrieval(args)
        if args.command == "migrate":
            return _migrate()
        if args.command == "import-techqa":
            return _import_techqa(
                args.data_dir,
                args.chunker,
                args.subset,
                args.llm_cache_dir,
                args.llm_concurrency,
                args.llm_timeout,
            )
        if args.command == "eval-prepare-chunking-subset":
            return _eval_prepare_chunking_subset(
                args.out,
                args.size,
                args.neighbors,
                args.seed,
                args.data_dir,
                args.force,
            )
        if args.command == "search":
            return _search(
                args.query,
                args.method,
                args.k,
                args.chunk_set,
                args.include_synthetic,
            )
        if args.command == "build-embeddings":
            return _build_embeddings(args.chunk_set_ids, args.batch_size)
        if args.command == "import-synthetic-conflicts":
            return _import_synthetic(args.file)
        if args.command == "import-demo-audits":
            return _import_demo_audits(args.file, args.chunk_set)
        if args.command == "eval-prepare-abstention":
            return _eval_prepare_abstention(
                args.out_dir,
                args.unanswerable,
                args.answerable,
                args.k,
                args.chunk_set,
                args.data_dir,
                args.force,
            )
        if args.command == "eval-freeze-abstention":
            return _eval_freeze_abstention(
                args.input_path, args.output_path, args.data_dir
            )
        if args.command == "eval-prepare-audit-test":
            return _eval_prepare_audit_test(args.out_dir, args.data_dir, args.force)
        if args.command == "eval-freeze-audit-dataset":
            return _eval_freeze_audit_dataset(
                args.input_path, args.output_path, args.approved_at
            )
        if args.command == "eval-audit":
            return _eval_audit(
                args.split, args.scope, args.limit, args.no_langfuse, args.yes
            )
        if args.command == "eval-freeze-audit-thresholds":
            return _eval_freeze_audit_thresholds(
                args.claim_threshold,
                args.note_threshold,
                args.dev_run,
                args.runs_dir,
            )
        if args.command == "eval-report-audit":
            return _eval_report_audit(
                args.run_names, args.runs_dir, args.out, args.notes
            )
        if args.command == "eval-prepare-retrieval":
            return _eval_prepare_retrieval(
                args.out_dir,
                args.review_sample,
                args.chunk_set,
                args.data_dir,
                args.abstention_dataset,
                args.force,
            )
        if args.command == "eval-freeze-retrieval":
            return _eval_freeze_retrieval(
                args.input_path,
                args.output_path,
                args.data_dir,
                args.review_sample,
                args.abstention_dataset,
            )
        if args.command == "eval-retrieval":
            return _eval_retrieval(
                args.split,
                args.methods,
                args.dataset,
                args.out_dir,
                args.data_dir,
                args.no_langfuse,
                args.chunk_set,
                args.decision,
            )
        if args.command == "eval-freeze-chunking-decision":
            return _eval_freeze_chunking_decision(
                args.out,
                args.dev_run,
                args.answer_run,
                args.databases,
                args.subset,
            )
        if args.command == "eval-report-chunking":
            return _eval_report_chunking(
                args.decision,
                args.databases,
                args.prices,
                args.out,
                args.test_run,
                args.build_facts,
            )
        if args.command == "eval-freeze-retrieval-decision":
            return _eval_freeze_retrieval_decision(
                args.threshold, args.dev_run, args.dataset, args.runs_dir
            )
        if args.command == "eval-compare-retrieval":
            return _eval_compare_retrieval(args.first, args.second)
        if args.command == "eval-report-retrieval":
            return _eval_report_retrieval(
                args.test_run,
                args.dev_run,
                args.repeat_run,
                args.runs_dir,
                args.out,
                EmbeddingBuildFacts(
                    chunks=args.build_chunks,
                    seconds=args.build_seconds,
                    batch_size=args.build_batch_size,
                    hardware=args.hardware,
                ),
                args.notes,
            )
        if args.command == "eval-abstention":
            return _eval_abstention(
                args.dataset,
                args.split,
                args.limit,
                args.concurrency,
                args.out_dir,
                args.report_out,
                args.no_langfuse,
                args.yes,
                args.chunk_set,
            )
        if args.command == "eval-judge-agreement":
            return _eval_judge_agreement(
                args.run_path, args.audit_path, args.report_out
            )
        if args.command == "eval-conflicts":
            return _eval_conflicts(
                args.dataset,
                args.limit,
                args.concurrency,
                args.out_dir,
                args.report_out,
                args.no_langfuse,
                args.yes,
            )
    except Exception as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
