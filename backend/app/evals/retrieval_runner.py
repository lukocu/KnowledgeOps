"""Runner porównania metod wyszukiwania na zamrożonym zestawie (S-04).

Kolejność: konfiguracja i jej hash, blokada splitu testowego, kontrole przed
startem, embeddingi pytań, wyszukiwanie, publikacja w Langfuse. Pierwszy błąd
przerywa przebieg: ewaluacja nie degraduje się po cichu do innej metody.
"""

import hashlib
import json
import time
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, get_args

import psycopg
from langfuse import Langfuse
from psycopg import AsyncConnection

from app.embeddings import EmbeddingConfig
from app.embeddings_index import Coverage, embedding_coverage
from app.evals.chunking_decision import ChunkingDecision
from app.evals.dataset import DatasetError, Split
from app.evals.metrics import percentile
from app.evals.retrieval_artifact import (
    LangfuseRunRef,
    LatencyStats,
    MethodResult,
    RetrievalRunArtifact,
    RetrievalRunConfig,
    RetrievalRunInfo,
    RetrievalRunResult,
)
from app.evals.retrieval_dataset import (
    LoadedRetrievalDataset,
    RetrievalDatasetMetadata,
    RetrievalItem,
    parse_decision,
)
from app.evals.retrieval_langfuse import publish_retrieval_experiments
from app.evals.retrieval_metrics import KS, aggregate_rankings, score_ranking
from app.evals.runner import ensure_langfuse_ready
from app.evals.snapshot_scope import SubsetScope, check_snapshot_scope
from app.retrieval import (
    DEFAULT_RETRIEVAL_PARAMS,
    ChunkSetReproInfo,
    EmbedQueryFn,
    RetrievalMethod,
    RetrievalParams,
    RetrievedChunk,
    retrieve,
)
from app.settings import Settings

ALL_METHODS: tuple[RetrievalMethod, ...] = get_args(RetrievalMethod)
VECTOR_METHODS: frozenset[str] = frozenset({"vector", "hybrid"})
# Zapytanie sprawdzające dostępność Ollamy; ładuje też model przed pomiarem czasu.
_PROBE_QUERY = "test"

# Postgres nie buduje tsquery dla części długich pytań (np. ze stosem wywołań).
# To ograniczenie samego `fts_and` (`websearch_to_tsquery`), a nie awaria przebiegu.
_TOO_COMPLEX_MESSAGE = "tsquery is too complex"
TOO_COMPLEX_QUERY_ERROR = "tsquery_too_complex"

# (pytanie, metoda, k, embedding pytania) -> fragmenty w kolejności rang.
RetrieveFn = Callable[
    [str, RetrievalMethod, int, EmbedQueryFn | None],
    Awaitable[list[RetrievedChunk]],
]


class RetrievalGateError(RuntimeError):
    """Przebieg testowy bez zamrożonej decyzji albo z inną konfiguracją."""


class RetrievalPreflightError(RuntimeError):
    """Kontrola przed startem nie przeszła."""


@dataclass(frozen=True)
class VectorIndexState:
    """Stan wektorów w bazie dla przeszukiwanego zestawu."""

    coverage: Coverage
    registered_config_sha256: str | None  # wiersz w `embedding_configs`


def make_retrieve_fn(
    conn: AsyncConnection,
    *,
    chunk_set_id: str,
    params: RetrievalParams,
    embedding_config_id: str,
) -> RetrieveFn:
    """Wyszukiwanie tylko w zestawie TechQA, jak w ewaluacji S-06."""

    async def run(
        query: str,
        method: RetrievalMethod,
        k: int,
        embed_query_fn: EmbedQueryFn | None,
    ) -> list[RetrievedChunk]:
        return await retrieve(
            conn,
            query,
            method=method,
            chunk_set_id=chunk_set_id,
            k=k,
            embed_query_fn=embed_query_fn,
            params=params,
            embedding_config_id=embedding_config_id,
        )

    return run


def read_vector_index_state(
    conn: psycopg.Connection, *, embedding_config_id: str, chunk_set_id: str
) -> VectorIndexState:
    coverage = embedding_coverage(
        conn, embedding_config_id=embedding_config_id, chunk_set_ids=[chunk_set_id]
    )
    row = conn.execute(
        "SELECT config_sha256 FROM embedding_configs WHERE id = %s",
        (embedding_config_id,),
    ).fetchone()
    return VectorIndexState(
        coverage=coverage,
        registered_config_sha256=None if row is None else str(row[0]),
    )


def normalize_methods(methods: Sequence[str]) -> list[RetrievalMethod]:
    """Stała kolejność bez powtórzeń: kolejność flag nie może zmieniać hasha."""
    unknown = sorted(set(methods) - set(ALL_METHODS))
    if unknown:
        raise ValueError(f"nieznane metody wyszukiwania: {', '.join(unknown)}")
    selected = [method for method in ALL_METHODS if method in methods]
    if not selected:
        raise ValueError("lista metod jest pusta")
    return selected


def build_retrieval_run_config(
    *,
    dataset: RetrievalDatasetMetadata,
    repro_info: ChunkSetReproInfo,
    embedding_config: EmbeddingConfig,
    params: RetrievalParams,
    methods: Sequence[RetrievalMethod],
    subset_scope: SubsetScope | None = None,
    gold_doc_ids: Collection[str] = (),
) -> RetrievalRunConfig:
    check_snapshot_scope(
        dataset_snapshot_id=dataset.snapshot_id,
        chunk_set_snapshot_id=repro_info.snapshot_id,
        scope=subset_scope,
        gold_doc_ids=gold_doc_ids,
    )
    return RetrievalRunConfig(
        # Przeszukiwana migawka: dla podkorpusu inna niż w zestawie pytań.
        snapshot_id=repro_info.snapshot_id,
        train_json_sha256=dataset.train_json_sha256,
        dataset_sha256=dataset.dataset_sha256,
        chunk_set_id=repro_info.chunk_set_id,
        chunker_config_sha256=repro_info.config_sha256,
        chunk_set_state_sha256=repro_info.state_sha256,
        embedding_config_id=embedding_config.config_id,
        embedding_config_sha256=embedding_config.config_sha256(),
        retrieval_params=params,
        methods=list(methods),
        ks=list(KS),
    )


def assert_test_run_allowed(
    dataset: RetrievalDatasetMetadata, config_sha256: str
) -> None:
    """Split testowy tylko po zamrożeniu decyzji dla dokładnie tej konfiguracji."""
    decision = parse_decision(dataset.decision)
    if decision is None:
        raise RetrievalGateError(
            "Przebieg testowy wymaga zamrożonej decyzji (decision). Najpierw uruchom"
            " przebieg dev i eval-freeze-retrieval-decision."
        )
    if decision.config_sha256 != config_sha256:
        raise RetrievalGateError(
            f"Hash konfiguracji przebiegu ({config_sha256}) różni się od"
            f" decision.config_sha256 ({decision.config_sha256}). Przebieg testowy"
            " musi mieć konfigurację przebiegu dev, na którym zapadła decyzja."
        )


def _check_vector_index(
    state_fn: Callable[[], VectorIndexState], config: RetrievalRunConfig
) -> None:
    state = state_fn()
    coverage = state.coverage
    if coverage.total == 0 or coverage.missing != 0:
        raise RetrievalPreflightError(
            f"Niepełne pokrycie wektorów {config.embedding_config_id} w"
            f" {config.chunk_set_id}: {coverage.current}/{coverage.total}, missing ="
            f" {coverage.missing}. Uruchom build-embeddings."
        )
    if state.registered_config_sha256 != config.embedding_config_sha256:
        raise RetrievalPreflightError(
            f"Wektory {config.embedding_config_id} zbudowano z inną konfiguracją"
            " embeddingów niż obecne ustawienia"
        )


def _latency_stats(latencies_ms: Sequence[float]) -> LatencyStats:
    p50 = percentile(latencies_ms, 50)
    p95 = percentile(latencies_ms, 95)
    assert p50 is not None and p95 is not None  # lista nie jest pusta
    return LatencyStats(n=len(latencies_ms), p50_ms=p50, p95_ms=p95)


def _fixed_embedding(vector: list[float]) -> EmbedQueryFn:
    async def embed(_query: str) -> list[float]:
        return vector

    return embed


async def _embed_questions(
    items: Sequence[RetrievalItem], embed_query_fn: EmbedQueryFn
) -> tuple[dict[str, list[float]], list[float]]:
    """Jeden wektor na pytanie, wspólny dla `vector` i `hybrid`."""
    vectors: dict[str, list[float]] = {}
    latencies: list[float] = []
    for item in items:
        started = time.perf_counter()
        vectors[item.question_id] = await embed_query_fn(item.question)
        latencies.append((time.perf_counter() - started) * 1000)
    return vectors, latencies


async def _run_method(
    method: RetrievalMethod,
    items: Sequence[RetrievalItem],
    *,
    vectors: dict[str, list[float]],
    retrieve_fn: RetrieveFn,
    depth: int,
    invalid_excluded: int,
) -> tuple[MethodResult, LatencyStats]:
    rankings = []
    latencies: list[float] = []
    for item in items:
        embed = (
            _fixed_embedding(vectors[item.question_id])
            if method in VECTOR_METHODS
            else None
        )
        started = time.perf_counter()
        # Zawsze `candidate_depth` fragmentów: obie miary liczą się z tej listy.
        query_error = None
        try:
            chunks = await retrieve_fn(item.question, method, depth, embed)
        except psycopg.Error as error:
            if method != "fts_and" or _TOO_COMPLEX_MESSAGE not in str(error):
                raise
            chunks, query_error = [], TOO_COMPLEX_QUERY_ERROR
        latencies.append((time.perf_counter() - started) * 1000)
        rankings.append(
            score_ranking(
                question_id=item.question_id,
                gold_doc_id=item.gold_doc_id,
                doc_ids=[chunk.doc_id for chunk in chunks],
                chunk_ids=[chunk.chunk_id for chunk in chunks],
                query_error=query_error,
            )
        )
    result = MethodResult(
        method=method,
        metrics=aggregate_rankings(rankings, invalid_excluded=invalid_excluded),
        items=rankings,
    )
    return result, _latency_stats(latencies)


def _experiment_metadata(result: RetrievalRunResult) -> dict[str, Any]:
    config = result.config
    return {
        "split": result.split,
        "config_sha256": result.config_sha256,
        "dataset_sha256": config.dataset_sha256,
        "snapshot_id": config.snapshot_id,
        "train_json_sha256": config.train_json_sha256,
        "chunk_set_id": config.chunk_set_id,
        "chunker_config_sha256": config.chunker_config_sha256,
        "chunk_set_state_sha256": config.chunk_set_state_sha256,
        "embedding_config_id": config.embedding_config_id,
        "embedding_config_sha256": config.embedding_config_sha256,
        "vector_search": config.retrieval_params.vector_search,
        "candidate_depth": config.retrieval_params.candidate_depth,
        "rrf_k": config.retrieval_params.rrf_k,
        "ks": ",".join(str(k) for k in config.ks),
    }


def default_retrieval_run_name(
    split: Split, config_sha256: str, *, now: datetime | None = None
) -> str:
    """Nazwa surowego zapisu: `retrieval-<split>-<config8>-<UTC>`."""
    current = now if now is not None else datetime.now(UTC)
    return f"retrieval-{split}-{config_sha256[:8]}-{current.strftime('%Y%m%dT%H%M%SZ')}"


async def run_retrieval_eval(
    *,
    dataset: LoadedRetrievalDataset,
    settings: Settings,
    repro_info: ChunkSetReproInfo,
    retrieve_fn: RetrieveFn,
    embed_query_fn: EmbedQueryFn,
    vector_state_fn: Callable[[], VectorIndexState],
    methods: Sequence[str] = ALL_METHODS,
    params: RetrievalParams = DEFAULT_RETRIEVAL_PARAMS,
    use_langfuse: bool = True,
    langfuse_client: Langfuse | None = None,
    run_name: str | None = None,
    progress: Callable[[str], None] | None = None,
    save_computed: Callable[[RetrievalRunArtifact], None] | None = None,
    subset_scope: SubsetScope | None = None,
    chunking_decision: ChunkingDecision | None = None,
) -> RetrievalRunArtifact:
    """Przebieg wszystkich metod na splicie, z którym wczytano `dataset`."""
    selected = normalize_methods(methods)
    if params.candidate_depth < max(KS):
        raise ValueError(f"candidate_depth musi wynosić co najmniej {max(KS)}")
    split = dataset.metadata.split
    items = sorted(dataset.items, key=lambda item: item.question_id)
    if not items:
        raise DatasetError(f"Split {split} nie ma aktywnych pytań")
    if any(item.split != split for item in items):
        raise DatasetError(f"Zestaw {split} zawiera pytania innego splitu")

    config = build_retrieval_run_config(
        dataset=dataset.metadata,
        repro_info=repro_info,
        embedding_config=EmbeddingConfig.from_settings(settings),
        params=params,
        methods=selected,
        subset_scope=subset_scope,
        gold_doc_ids={item.gold_doc_id for item in items},
    )
    config_sha256 = config.config_sha256()
    # Przed jakimkolwiek wyszukiwaniem na pytaniach testowych.
    if split == "test":
        if chunking_decision is None:
            assert_test_run_allowed(dataset.metadata, config_sha256)
        elif not chunking_decision.allows(config_sha256, config.dataset_sha256):
            raise RetrievalGateError(
                f"Hash konfiguracji przebiegu ({config_sha256}) albo zestaw pytań"
                " nie jest dozwolony przez decyzję S-12"
            )

    active_langfuse = ensure_langfuse_ready(
        settings, use_langfuse=use_langfuse, langfuse_client=langfuse_client
    )
    uses_vectors = any(method in VECTOR_METHODS for method in selected)
    started_at = datetime.now(UTC)
    effective_run_name = run_name or default_retrieval_run_name(
        split, config_sha256, now=started_at
    )

    def report(message: str) -> None:
        if progress is not None:
            progress(message)

    vectors: dict[str, list[float]] = {}
    embedding_latency: LatencyStats | None = None
    if uses_vectors:
        _check_vector_index(vector_state_fn, config)
        await embed_query_fn(_PROBE_QUERY)
        report(f"Embeddingi pytań: {len(items)}")
        vectors, latencies = await _embed_questions(items, embed_query_fn)
        embedding_latency = _latency_stats(latencies)

    results: list[MethodResult] = []
    retrieval_latency: dict[str, LatencyStats] = {}
    for method in selected:
        report(f"Metoda {method}: {len(items)} pytań")
        result, stats = await _run_method(
            method,
            items,
            vectors=vectors,
            retrieve_fn=retrieve_fn,
            depth=params.candidate_depth,
            invalid_excluded=dataset.metadata.invalid_count,
        )
        results.append(result)
        retrieval_latency[method] = stats

    run_result = RetrievalRunResult(
        split=split,
        config_sha256=config_sha256,
        config=config,
        dataset=dataset.metadata,
        methods=results,
    )

    def build_artifact(
        references: dict[str, LangfuseRunRef], *, published: bool
    ) -> RetrievalRunArtifact:
        return RetrievalRunArtifact(
            result=run_result,
            run=RetrievalRunInfo(
                run_name=effective_run_name,
                started_at=started_at.isoformat(),
                finished_at=datetime.now(UTC).isoformat(),
                use_langfuse=published,
                langfuse=references,
                embedding_latency=embedding_latency,
                retrieval_latency=retrieval_latency,
                query_vector_sha256={
                    question_id: hashlib.sha256(
                        json.dumps(vector).encode("utf-8")
                    ).hexdigest()
                    for question_id, vector in vectors.items()
                },
            ),
        )

    references: dict[str, LangfuseRunRef] = {}
    if active_langfuse is not None:
        # Przed publikacją: błąd Langfuse nie może zgubić policzonych wyników.
        if save_computed is not None:
            save_computed(build_artifact({}, published=False))
        report("Zapis eksperymentów w Langfuse")
        references = await publish_retrieval_experiments(
            active_langfuse,
            split=split,
            items=items,
            results=results,
            config_sha256=config_sha256,
            started_at=started_at,
            metadata=_experiment_metadata(run_result),
            dataset_metadata={
                # Zbiór pytań w Langfuse jest wspólny dla pełnej migawki
                # i podkorpusów.
                "snapshot_id": dataset.metadata.snapshot_id,
                "train_json_sha256": config.train_json_sha256,
                "dataset_sha256": config.dataset_sha256,
            },
        )

    return build_artifact(references, published=active_langfuse is not None)
