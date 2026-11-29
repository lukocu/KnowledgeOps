"""Runner ewaluacji audytu: prawdziwy graf audytu, przypadek po przypadku.

Kolejność: blokada splitu testowego (progi i zestaw), konfiguracja i jej hash (dla
testu zgodny z decyzją), kontrole przed startem (dokumenty, model czatu, embeddingi),
wykonanie po jednym przypadku. Zapis przebiegu powstaje po każdym przypadku, zanim
jego wynik trafi do eksperymentu Langfuse. Zapis zawiera cytaty z dokumentów, więc
należy tylko do `data/evals/`.
"""

import asyncio
import hashlib
import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast, get_args
from urllib.parse import urlsplit

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langfuse import Langfuse
from psycopg import AsyncConnection
from psycopg import Error as DatabaseError
from pydantic import BaseModel, ConfigDict, ValidationError

from app.answering.schemas import ConfiguredRetrievalMethod, RetrievalInfo
from app.auditing.graph import (
    AuditState,
    RetrieveFn,
    build_audit_graph,
    initial_audit_state,
)
from app.auditing.prompts import prompt_versions
from app.auditing.schemas import CaseContext, NoteVerdict
from app.embeddings import EmbeddingConfig
from app.evals.audit_dataset import AuditEvalItem, LoadedAuditDataset
from app.evals.audit_decision import (
    DEFAULT_AUDIT_DECISION_PATH,
    AuditGateError,
    AuditRunEvidence,
    check_audit_test_config,
    check_audit_test_dataset,
    record_official_test_run,
    require_audit_decision,
)
from app.evals.audit_decision import AuditScope as AuditScope
from app.evals.audit_langfuse import (
    AuditLangfuseRef,
    AuditRunSummary,
    AuditTaskResult,
    audit_langfuse_dataset_name,
    run_audit_langfuse_experiment,
)
from app.evals.audit_metrics import (
    SCORING_RULES_VERSION,
    AuditCaseExecution,
    AuditEvaluation,
    evaluate_audit_run,
)
from app.evals.dataset import DatasetError, Split
from app.evals.runner import ensure_langfuse_ready
from app.observability import make_trace_handler, run_config
from app.retrieval import (
    DEFAULT_RETRIEVAL_PARAMS,
    ChunkSetReproInfo,
    ConnectFn,
    EmbedQueryFn,
    RetrievalOutcome,
    RetrievalParams,
    retrieve_with_fallback,
)
from app.settings import Settings

InvalidReason = Literal[
    "limit", "bm25_fallback", "incomplete", "missing_vectors", "infrastructure"
]
_TEST_LOCK_NAME = "audit-test.lock"

_DEFAULT_PROVIDER_HOST = "api.openai.com"
_PREFLIGHT_PROMPT = "Reply with ready=true."
# Zapytanie sprawdzające dostępność embeddingów; ładuje też model przed pomiarem.
_PROBE_QUERY = "test"

# Dokument bez własnych fragmentów to identyczna kopia: import dzieli tylko
# dokument kanoniczny, więc wyszukiwanie musi iść po jego `doc_id`.
_SEARCHABLE_DOCS_SQL = """
SELECT d.doc_id, d.canonical_doc_id
FROM documents d
WHERE d.snapshot_id = %(snapshot_id)s AND d.doc_id = ANY(%(doc_ids)s)
  AND EXISTS (
      SELECT 1 FROM chunks c
      WHERE c.chunk_set_id = %(chunk_set_id)s AND c.doc_id = d.canonical_doc_id
  )
"""


class AuditPreflightError(RuntimeError):
    """Kontrola przed startem nie przeszła."""


class AuditRunConfig(BaseModel):
    """Wszystko, co wpływa na wyniki audytu. Split, zakres i zestaw celowo nie
    wchodzą do konfiguracji: dev i test muszą mieć ten sam hash."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str
    chunk_set_id: str
    chunk_set_state_sha256: str | None
    chat_model: str
    chat_reasoning_effort: str
    chat_provider_host: str  # sam host, bez ścieżki, danych logowania i klucza
    audit_prompt_versions: dict[str, str]
    retrieval_method: ConfiguredRetrievalMethod
    retrieval_params: RetrievalParams
    embedding_config: EmbeddingConfig | None  # `None` dla bm25
    audit_k: int
    audit_max_claims: int
    audit_claim_concurrency: int
    chat_timeout_s: float
    audit_deadline_s: float
    embedding_timeout_s: float
    scoring_rules_version: str

    def config_sha256(self) -> str:
        canonical = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class RetrievedRef(BaseModel):
    """Identyfikatory wyszukanego fragmentu, bez treści."""

    model_config = ConfigDict(frozen=True)

    rank: int
    score: float
    chunk_id: str
    doc_id: str


class RetrievalCall(BaseModel):
    """Jedno wyszukiwanie dla tezy; zapisywane także, gdy audyt potem się nie uda."""

    model_config = ConfigDict(frozen=True)

    query: str
    method_used: ConfiguredRetrievalMethod
    fallback_reason: str | None
    hits: list[RetrievedRef]


class AuditCaseRecord(BaseModel):
    """Pełny zapis wykonania jednego przypadku."""

    model_config = ConfigDict(frozen=True)

    execution: AuditCaseExecution
    doc_ids: list[str]
    # Dokumenty, do których ograniczono wyszukiwanie; `None` dla całej migawki.
    search_doc_ids: list[str] | None
    case_context: CaseContext | None
    retrieval: RetrievalInfo | None  # `None`, gdy audyt się nie udał
    retrieval_calls: list[RetrievalCall]
    trace_id: str | None
    # Audyt przerwał błąd bazy, a nie modelu; taki przebieg jest nieważny.
    infrastructure_error: bool = False

    @property
    def fallback_calls(self) -> int:
        return sum(1 for c in self.retrieval_calls if c.fallback_reason is not None)


class AuditRunArtifact(BaseModel):
    """Zapis przebiegu (`data/evals/audit-<split>-<scope>-<UTC>.json`)."""

    model_config = ConfigDict(frozen=True)

    schema_version: Literal[1] = 1
    run_name: str
    split: Split
    scope: AuditScope
    limit: int | None
    config: AuditRunConfig
    config_sha256: str
    dataset_sha256: str
    dataset_label_origin: str
    dataset_items_total: int
    selected_item_ids: list[str]
    started_at: str
    finished_at: str
    git_commit: str | None
    # `None`: brak danych (np. starszy zapis albo kontener bez zmiennych hosta).
    git_dirty: bool | None = None
    # Fragmenty bez aktualnego wektora; `None` dla bm25 i starszych zapisów.
    missing_vectors: int | None = None
    cases: list[AuditCaseRecord]
    evaluation: AuditEvaluation
    fallback_count: int  # liczba wyszukiwań, które spadły do BM25
    valid: bool
    invalid_reasons: list[InvalidReason]
    langfuse: AuditLangfuseRef | None = None


def chat_provider_host(settings: Settings) -> str:
    if not settings.openai_base_url:
        return _DEFAULT_PROVIDER_HOST
    host = urlsplit(settings.openai_base_url).hostname
    if host is None:
        raise ValueError("OPENAI_BASE_URL nie zawiera nazwy hosta")
    return host


def build_audit_run_config(
    settings: Settings, repro_info: ChunkSetReproInfo
) -> AuditRunConfig:
    return AuditRunConfig(
        snapshot_id=repro_info.snapshot_id,
        chunk_set_id=repro_info.chunk_set_id,
        chunk_set_state_sha256=repro_info.state_sha256,
        chat_model=settings.chat_model,
        chat_reasoning_effort=settings.chat_reasoning_effort,
        chat_provider_host=chat_provider_host(settings),
        audit_prompt_versions=prompt_versions(),
        retrieval_method=settings.retrieval_method,
        retrieval_params=DEFAULT_RETRIEVAL_PARAMS,
        embedding_config=(
            None
            if settings.retrieval_method == "bm25"
            else EmbeddingConfig.from_settings(settings)
        ),
        audit_k=settings.audit_k,
        audit_max_claims=settings.audit_max_claims,
        audit_claim_concurrency=settings.audit_claim_concurrency,
        chat_timeout_s=settings.chat_timeout_s,
        audit_deadline_s=settings.audit_deadline_s,
        embedding_timeout_s=settings.embedding_timeout_s,
        scoring_rules_version=SCORING_RULES_VERSION,
    )


async def read_searchable_doc_ids(
    conn: AsyncConnection,
    *,
    snapshot_id: str,
    chunk_set_id: str,
    doc_ids: Sequence[str],
) -> dict[str, str]:
    """`doc_id` -> `doc_id` z fragmentami; brak klucza oznacza brak fragmentów."""
    cursor = await conn.execute(
        _SEARCHABLE_DOCS_SQL,
        {
            "snapshot_id": snapshot_id,
            "chunk_set_id": chunk_set_id,
            "doc_ids": list(doc_ids),
        },
    )
    rows = await cursor.fetchall()
    return {str(doc_id): str(search_id) for doc_id, search_id in rows}


def make_case_retriever(
    connect: ConnectFn,
    *,
    settings: Settings,
    embed_query_fn: EmbedQueryFn,
    doc_ids: Sequence[str] | None,
    calls: list[RetrievalCall],
) -> RetrieveFn:
    """Wyszukiwanie przypadku: tylko zestaw TechQA, opcjonalnie wybrane dokumenty.

    Każde wywołanie trafia do `calls`, więc spadek do BM25 jest policzony także
    w audycie, który później przekroczy limit czasu.
    """
    embedding_config_id = EmbeddingConfig.from_settings(settings).config_id

    async def run(
        query: str, chunk_set_id: str, include_synthetic: bool, k: int
    ) -> tuple[list[str], RetrievalOutcome]:
        del include_synthetic  # ewaluacja nigdy nie dołącza zestawu syntetycznego
        fell_back = False

        def mark_fallback() -> None:
            nonlocal fell_back
            fell_back = True

        try:
            outcome = await retrieve_with_fallback(
                connect,
                query,
                method=settings.retrieval_method,
                chunk_set_id=chunk_set_id,
                k=k,
                embed_query_fn=embed_query_fn,
                embedding_config_id=embedding_config_id,
                embedding_timeout_s=settings.embedding_timeout_s,
                params=DEFAULT_RETRIEVAL_PARAMS,
                doc_ids=doc_ids,
                on_fallback=mark_fallback,
            )
        except BaseException:
            # Także przerwanie limitem audytu: spadek już nastąpił.
            if fell_back:
                calls.append(
                    RetrievalCall(
                        query=query,
                        method_used="bm25",
                        fallback_reason="embeddings_unavailable",
                        hits=[],
                    )
                )
            raise
        calls.append(
            RetrievalCall(
                query=query,
                method_used=outcome.method_used,
                fallback_reason=outcome.fallback_reason,
                hits=[
                    RetrievedRef(
                        rank=chunk.rank,
                        score=chunk.score,
                        chunk_id=chunk.chunk_id,
                        doc_id=chunk.doc_id,
                    )
                    for chunk in outcome.chunks
                ],
            )
        )
        return [chunk_set_id], outcome

    return run


class _PreflightOutput(BaseModel):
    ready: bool


async def run_audit_preflight(
    *,
    chat_model: BaseChatModel,
    embed_query_fn: EmbedQueryFn,
    settings: Settings,
) -> None:
    """Sprawdza model czatu (strict structured output) i embeddingi zapytania."""
    try:
        runnable = chat_model.with_structured_output(_PreflightOutput, strict=True)
        async with asyncio.timeout(settings.chat_timeout_s):
            reply = await runnable.ainvoke([HumanMessage(content=_PREFLIGHT_PROMPT)])
        _PreflightOutput.model_validate(reply)
    except Exception as exc:
        raise AuditPreflightError(
            f"Model czatu {settings.chat_model} jest niedostępny:"
            f" {type(exc).__name__}: {exc}"
        ) from exc
    if settings.retrieval_method == "bm25":
        return
    try:
        async with asyncio.timeout(settings.embedding_timeout_s):
            await embed_query_fn(_PROBE_QUERY)
    except Exception as exc:
        raise AuditPreflightError(
            f"Embeddingi {settings.embedding_model} są niedostępne:"
            f" {type(exc).__name__}: {exc}"
        ) from exc


def _search_doc_ids(
    item: AuditEvalItem, scope: AuditScope, searchable_docs: Mapping[str, str]
) -> list[str] | None:
    if scope == "full-corpus":
        return None
    return list(dict.fromkeys(searchable_docs[doc_id] for doc_id in item.doc_ids))


async def execute_audit_case(
    item: AuditEvalItem,
    *,
    scope: AuditScope,
    search_doc_ids: list[str] | None,
    settings: Settings,
    chunk_set_id: str,
    chat_model: BaseChatModel,
    connect: ConnectFn,
    embed_query_fn: EmbedQueryFn,
    run_name: str,
    use_langfuse: bool,
) -> AuditCaseRecord:
    """Jeden audyt z limitem `audit_deadline_s`; czas obejmuje tylko `graph.ainvoke`."""
    calls: list[RetrievalCall] = []
    graph = build_audit_graph(
        chat_model=chat_model,
        settings=settings,
        retrieve_fn=make_case_retriever(
            connect,
            settings=settings,
            embed_query_fn=embed_query_fn,
            doc_ids=search_doc_ids,
            calls=calls,
        ),
    )
    handler = make_trace_handler(settings) if use_langfuse else None
    config = run_config(
        settings,
        chunk_set_id=chunk_set_id,
        k=settings.audit_k,
        handler=handler,
        run_name="audit",
        prompt_versions_map=prompt_versions(),
        extra_metadata={
            "include_synthetic": False,
            "eval_run": run_name,
            "eval_item_id": item.id,
            "eval_scope": scope,
        },
    )
    state = initial_audit_state(
        case_description=item.case_description,
        resolution_note=item.resolution_note,
        settings=settings,
        chunk_set_id=chunk_set_id,
        include_synthetic=False,
        k=settings.audit_k,
    )

    final_state: AuditState | None = None
    error: str | None = None
    infrastructure_error = False
    started = time.perf_counter()
    try:
        async with asyncio.timeout(settings.audit_deadline_s) as deadline:
            final_state = cast(AuditState, await graph.ainvoke(state, config))
    except Exception as exc:
        # Obejmuje też przekroczenie czasu puli (`PoolTimeout`).
        infrastructure_error = isinstance(exc, DatabaseError)
        if isinstance(exc, TimeoutError) and deadline.expired():
            error = (
                "TimeoutError: przekroczono audit_deadline_s"
                f" ({settings.audit_deadline_s:g}s)"
            )
        else:
            error = f"{type(exc).__name__}: {exc}"
    latency_ms = (time.perf_counter() - started) * 1000.0

    note_verdict: NoteVerdict | None = None
    if final_state is not None:
        note_verdict = final_state["note_verdict"]
    return AuditCaseRecord(
        execution=AuditCaseExecution(
            item_id=item.id,
            latency_ms=latency_ms,
            error=error,
            note_verdict=note_verdict,
            claims=[] if final_state is None else final_state["claims"],
        ),
        doc_ids=list(item.doc_ids),
        search_doc_ids=search_doc_ids,
        case_context=None if final_state is None else final_state["case_context"],
        retrieval=None if final_state is None else final_state["retrieval"],
        retrieval_calls=calls,
        trace_id=getattr(handler, "last_trace_id", None) if handler else None,
        infrastructure_error=infrastructure_error,
    )


def _git_output(*args: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except OSError, subprocess.SubprocessError:
        return None
    return completed.stdout.strip()


def current_git_state() -> tuple[str | None, bool | None]:
    """`(commit, niezatwierdzone zmiany)`.

    W kontenerze bez gita oba pola podaje host przez `EVAL_GIT_COMMIT` i
    `EVAL_GIT_DIRTY` (`true`/`false`). Danych hosta i lokalnego gita nie mieszamy.
    """
    if from_host := os.environ.get("EVAL_GIT_COMMIT", "").strip().lower():
        if not re.fullmatch(r"[0-9a-f]{7,64}", from_host):
            raise ValueError("EVAL_GIT_COMMIT nie jest hashem commita")
        flag = os.environ.get("EVAL_GIT_DIRTY", "").strip().lower()
        return from_host, {"true": True, "false": False}.get(flag)
    commit = _git_output("rev-parse", "HEAD") or None
    if commit is None:
        return None, None
    status = _git_output("status", "--porcelain")
    return commit, None if status is None else bool(status)


@contextmanager
def audit_test_lock(runs_dir: Path) -> Iterator[None]:
    """Najwyżej jeden przebieg testowy naraz: o rozstrzygnięciu decyduje kolejność."""
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / _TEST_LOCK_NAME
    try:
        path.open("x").close()
    except FileExistsError as exc:
        raise AuditGateError(
            f"Inny przebieg testowy trwa (plik {path}). Jeśli żaden proces nie"
            " działa, np. po awaryjnym przerwaniu, usuń ten plik ręcznie."
        ) from exc
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def default_audit_run_name(
    split: Split, scope: AuditScope, *, now: datetime | None = None
) -> str:
    current = now if now is not None else datetime.now(UTC)
    return f"audit-{split}-{scope}-{current.strftime('%Y%m%dT%H%M%SZ')}"


def write_audit_run(out_dir: Path, artifact: AuditRunArtifact) -> Path:
    """Zapisuje przebieg przez plik tymczasowy; przerwanie nie psuje poprzedniego."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{artifact.run_name}.json"
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(
        artifact.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    temporary.replace(path)
    return path


def load_audit_run(runs_dir: Path, run_name: str) -> AuditRunArtifact:
    """Wczytuje zapis przebiegu; nazwa pliku musi odpowiadać nazwie przebiegu."""
    path = runs_dir / f"{run_name}.json"
    if not path.is_file():
        raise DatasetError(f"Brak zapisu przebiegu {path}")
    try:
        artifact = AuditRunArtifact.model_validate_json(
            path.read_text(encoding="utf-8")
        )
    except (ValidationError, UnicodeDecodeError) as exc:
        raise DatasetError(f"Nieprawidłowy zapis przebiegu {path}: {exc}") from exc
    if artifact.run_name != run_name:
        raise DatasetError(
            f"Plik {path} opisuje przebieg {artifact.run_name}, a nie {run_name}"
        )
    return artifact


def load_audit_test_runs(runs_dir: Path) -> list[AuditRunArtifact]:
    """Wszystkie zapisy przebiegów testowych z katalogu, także nieważne.

    Wzorzec nazw obejmuje zakres, więc pomija pliki przygotowania zestawu testowego
    (`audit-test-template.json` i pokrewne). Uszkodzony zapis zatrzymuje odczyt,
    zamiast po cichu zniknąć.
    """
    names = sorted(
        path.stem
        for scope in get_args(AuditScope)
        for path in runs_dir.glob(f"audit-test-{scope}-*.json")
    )
    return [load_audit_run(runs_dir, name) for name in names]


def audit_run_evidence(artifact: AuditRunArtifact) -> AuditRunEvidence:
    return AuditRunEvidence(
        run_name=artifact.run_name,
        split=artifact.split,
        scope=artifact.scope,
        valid=artifact.valid,
        config_sha256=artifact.config_sha256,
        dataset_sha256=artifact.dataset_sha256,
        started_at=artifact.started_at,
    )


def select_audit_items(
    dataset: LoadedAuditDataset, limit: int | None
) -> list[AuditEvalItem]:
    if limit is not None and limit < 1:
        raise ValueError("limit musi być >= 1")
    if limit is not None and dataset.dataset.split != "dev":
        raise ValueError("--limit jest dozwolony tylko dla splitu dev")
    return list(dataset.dataset.items[:limit])


def estimate_audit_llm_calls(
    items: Sequence[AuditEvalItem], *, max_claims: int
) -> tuple[int, int, int]:
    """`(minimum, przewidywane, maksimum)` wywołań modelu razem z kontrolą wstępną.

    Każdy audyt to ekstrakcja i po jednym wywołaniu na tezę; przewidywana liczba
    zakłada tyle tez, ile jest wzorcowych.
    """
    base = 1 + len(items)
    expected_claims = sum(len(item.claims) for item in items)
    return base, base + expected_claims, base + len(items) * max_claims


def format_audit_cost_confirmation(
    *,
    items: Sequence[AuditEvalItem],
    split: Split,
    scope: AuditScope,
    settings: Settings,
    use_langfuse: bool,
) -> str:
    minimum, expected, maximum = estimate_audit_llm_calls(
        items, max_claims=settings.audit_max_claims
    )
    langfuse_line = (
        f"Langfuse Cloud (dataset: {audit_langfuse_dataset_name(split)})"
        if use_langfuse
        else "LOKALNY (--no-langfuse, bez zapisu w Langfuse Cloud)"
    )
    return "\n".join(
        [
            "=== Podsumowanie przebiegu ewaluacji audytu ===",
            f"Przypadki ({split}, {scope}): {len(items)}",
            (
                f"Model czatu: {settings.chat_model}"
                f" (reasoning_effort={settings.chat_reasoning_effort},"
                f" host: {chat_provider_host(settings)})"
            ),
            f"Wyszukiwanie: {settings.retrieval_method}, k={settings.audit_k}",
            (
                f"Szacowana liczba wywołań LLM: ok. {expected}"
                f" (od {minimum} do {maximum}, z kontrolą wstępną)"
            ),
            f"Tryb rejestrowania: {langfuse_line}",
        ]
    )


def confirm_audit_eval_run(
    *,
    items: Sequence[AuditEvalItem],
    split: Split,
    scope: AuditScope,
    settings: Settings,
    use_langfuse: bool,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
) -> bool:
    print_fn(
        format_audit_cost_confirmation(
            items=items,
            split=split,
            scope=scope,
            settings=settings,
            use_langfuse=use_langfuse,
        )
    )
    reply = input_fn("Kontynuować przebieg ewaluacji? [t/N]: ").strip().lower()
    return reply in {"t", "tak", "y", "yes"}


async def run_audit_eval(
    *,
    dataset: LoadedAuditDataset,
    scope: AuditScope,
    settings: Settings,
    repro_info: ChunkSetReproInfo,
    chat_model: BaseChatModel,
    connect: ConnectFn,
    embed_query_fn: EmbedQueryFn,
    searchable_docs: Mapping[str, str],
    limit: int | None = None,
    use_langfuse: bool = True,
    langfuse_client: Langfuse | None = None,
    run_name: str | None = None,
    progress: Callable[[str], None] | None = None,
    save_fn: Callable[[AuditRunArtifact], None] | None = None,
    decision_path: Path = DEFAULT_AUDIT_DECISION_PATH,
    missing_vectors: int | None = None,
) -> AuditRunArtifact:
    """Przebieg audytów po jednym. `searchable_docs` daje `read_searchable_doc_ids`
    i jest potrzebne tylko w zakresie `assigned-docs`. `decision_path` dotyczy tylko
    splitu testowego: pierwszy ważny przebieg `assigned-docs` zostaje tam zapisany.
    `missing_vectors` > 0 unieważnia przebieg."""
    split = dataset.dataset.split
    # Przed jakimkolwiek wywołaniem modelu.
    decision = None
    if split == "test":
        decision = require_audit_decision(decision_path)
        check_audit_test_dataset(
            decision, scope=scope, dataset_sha256=dataset.dataset_sha256
        )
    items = select_audit_items(dataset, limit)
    active_langfuse = ensure_langfuse_ready(
        settings, use_langfuse=use_langfuse, langfuse_client=langfuse_client
    )
    if dataset.dataset.snapshot_id != repro_info.snapshot_id:
        raise DatasetError(
            f"Zestaw audytu dotyczy migawki {dataset.dataset.snapshot_id}, a zestaw"
            f" fragmentów migawki {repro_info.snapshot_id}"
        )
    if scope == "assigned-docs":
        missing = [
            f"{item.id}: {doc_id}"
            for item in items
            for doc_id in item.doc_ids
            if doc_id not in searchable_docs
        ]
        if missing:
            raise AuditPreflightError(
                f"Przypisane dokumenty bez fragmentów w {repro_info.chunk_set_id}:"
                f" {'; '.join(missing)}"
            )

    config = build_audit_run_config(settings, repro_info)
    if decision is not None:
        # Także przed kontrolą wstępną modelu i embeddingów.
        check_audit_test_config(decision, config.config_sha256())
    await run_audit_preflight(
        chat_model=chat_model, embed_query_fn=embed_query_fn, settings=settings
    )

    started = datetime.now(UTC)
    effective_run_name = run_name or default_audit_run_name(split, scope, now=started)
    git_commit, git_dirty = current_git_state()
    records: dict[str, AuditCaseRecord] = {}

    def build_artifact(langfuse: AuditLangfuseRef | None = None) -> AuditRunArtifact:
        executed = [item for item in items if item.id in records]
        cases = [records[item.id] for item in executed]
        fallback_count = sum(case.fallback_calls for case in cases)
        reasons: list[InvalidReason] = []
        if limit is not None:
            reasons.append("limit")
        if fallback_count:
            reasons.append("bm25_fallback")
        if len(executed) != len(items):
            reasons.append("incomplete")
        if missing_vectors:
            reasons.append("missing_vectors")
        if any(case.infrastructure_error for case in cases):
            reasons.append("infrastructure")
        return AuditRunArtifact(
            run_name=effective_run_name,
            split=split,
            scope=scope,
            limit=limit,
            config=config,
            config_sha256=config.config_sha256(),
            dataset_sha256=dataset.dataset_sha256,
            dataset_label_origin=dataset.dataset.label_origin,
            dataset_items_total=len(dataset.dataset.items),
            selected_item_ids=[item.id for item in items],
            started_at=started.isoformat(),
            finished_at=datetime.now(UTC).isoformat(),
            git_commit=git_commit,
            git_dirty=git_dirty,
            missing_vectors=missing_vectors,
            cases=cases,
            evaluation=evaluate_audit_run(executed, [case.execution for case in cases]),
            fallback_count=fallback_count,
            valid=not reasons,
            invalid_reasons=reasons,
            langfuse=langfuse,
        )

    async def execute(item: AuditEvalItem) -> AuditCaseRecord:
        if progress is not None:
            progress(f"Przypadek {item.id} ({len(records) + 1}/{len(items)})")
        record = await execute_audit_case(
            item,
            scope=scope,
            search_doc_ids=_search_doc_ids(item, scope, searchable_docs),
            settings=settings,
            chunk_set_id=repro_info.chunk_set_id,
            chat_model=chat_model,
            connect=connect,
            embed_query_fn=embed_query_fn,
            run_name=effective_run_name,
            use_langfuse=use_langfuse,
        )
        records[item.id] = record
        # Przed oddaniem wyniku do Langfuse: jego błąd nie może zgubić audytu.
        if save_fn is not None:
            save_fn(build_artifact())
        return record

    def record_if_official() -> None:
        if split != "test" or scope != "assigned-docs" or len(records) != len(items):
            return
        artifact = build_artifact()
        if artifact.valid:
            record_official_test_run(decision_path, audit_run_evidence(artifact))

    async def publish(client: Langfuse) -> AuditLangfuseRef:
        async def execute_for_langfuse(item: AuditEvalItem) -> AuditTaskResult:
            record = await execute(item)
            return AuditTaskResult(
                execution=record.execution,
                fallback_calls=record.fallback_calls,
                output=record.model_dump(mode="json"),
            )

        def summarize() -> AuditRunSummary:
            artifact = build_artifact()
            return AuditRunSummary(
                metrics=artifact.evaluation.metrics,
                fallback_count=artifact.fallback_count,
                valid=artifact.valid,
            )

        return await run_audit_langfuse_experiment(
            client=client,
            split=split,
            run_name=effective_run_name,
            items=items,
            execute_fn=execute_for_langfuse,
            summary_fn=summarize,
            metadata={
                "split": split,
                "scope": scope,
                "limit": limit,
                "config_sha256": config.config_sha256(),
                "dataset_sha256": dataset.dataset_sha256,
                "git_commit": git_commit,
                "git_dirty": git_dirty,
                **config.model_dump(mode="json"),
            },
            dataset_metadata={
                "snapshot_id": dataset.dataset.snapshot_id,
                "dataset_sha256": dataset.dataset_sha256,
                "label_origin": dataset.dataset.label_origin,
            },
        )

    reference: AuditLangfuseRef | None = None
    try:
        if active_langfuse is None:
            for item in items:
                await execute(item)
        else:
            reference = await publish(active_langfuse)
    finally:
        # Poza zadaniem eksperymentu, bo SDK połyka jego błędy. Błąd publikacji po
        # wykonaniu wszystkich audytów nie odbiera przebiegowi pierwszeństwa.
        record_if_official()
    return build_artifact(reference)
