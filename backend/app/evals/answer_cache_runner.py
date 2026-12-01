"""CLI eksperymentu cache odpowiedzi (S-14).

Bez kosztów: `validate` (manifest), `smoke` (trzy ramiona na stubach, bez bazy
i sieci; sprawdza narzędzie i nie jest ewaluacją), `plan` (żądania i górne
liczby wywołań), `calibrate` (odtworzenie progu z artefaktu dev) i `freeze`
(protokół; tworzy tylko tymczasową bazę). Płatne: `pilot`, `collect` i `run`.
Wymagają `--confirm-paid`, a `pilot` i `collect` także jawnych limitów; `run`
bierze limity z zamrożonego protokołu.
"""

import argparse
import asyncio
import hashlib
import itertools
import json
import math
import os
import re
import sys
import time
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, ConfigDict, ValidationError

from app.answering.graph import AnswerGraph, build_answer_graph
from app.answering.model import (
    ModelNotConfiguredError,
    make_chat_model,
    make_judge_model,
)
from app.answering.schemas import (
    AnsweredResult,
    ClaimVerdict,
    ConflictCheckOutput,
    DraftClaim,
    DraftOutput,
    VerifyOutput,
)
from app.db import AsyncPool
from app.embeddings import (
    EmbeddingUnavailableError,
    embed_documents,
    make_embeddings,
    make_query_embedder,
)
from app.evals.answer_cache import (
    ARMS,
    ActiveChunk,
    Arm,
    CacheArm,
    CacheRequest,
    CorpusState,
    ServedRequest,
    SourceVersion,
    digest,
    read_context_version,
    text_sha256,
)
from app.evals.answer_cache_corpus import (
    CORPUS_NOTICE,
    ChargeFn,
    CorpusError,
    CorpusProvider,
    DatabaseCorpusProvider,
    ScenarioCorpus,
)
from app.evals.answer_cache_dataset import (
    DEFAULT_MANIFEST_PATH,
    AnswerCacheDataset,
    Passage,
    Scenario,
    Step,
    format_review,
    load_dataset,
    verify_against_techqa,
)
from app.evals.answer_cache_protocol import (
    MAX_CHAT_CALLS_PER_REQUEST,
    MAX_JUDGE_CALLS_PER_ROW,
    PILOT_PROVISIONAL_THRESHOLD,
    THRESHOLD_GRID,
    BudgetedChatModel,
    BudgetExhaustedError,
    BudgetLedger,
    BudgetLimits,
    CalibrationRequest,
    CalibrationResult,
    Hold,
    JudgeRecord,
    MeasurementRow,
    Observation,
    PlannedScenario,
    Pricing,
    ProtocolError,
    RetrievalState,
    RunRegistry,
    Spend,
    Stage,
    arm_order,
    build_protocol,
    calibrate,
    calibration_scenarios,
    calibration_split_problems,
    config_differences,
    effective_config,
    estimate_full_run,
    frozen_test_scenarios,
    measurement_summary,
    pilot_scenarios,
    pilot_split_problems,
    require_protocol,
    row_usage,
    scenarios_sha256,
    stage_plan,
    stage_scenarios,
    usage_upper_bound,
    write_protocol,
)
from app.evals.dataset import DatasetError
from app.evals.judge import EvalJudge
from app.evals.reranking_runner import _write
from app.evals.runner import extract_token_usage
from app.retrieval import EmbedQueryFn
from app.settings import Settings, get_settings

DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[3] / "data/evals/answer-cache"
# Próg tylko dla stubowego embeddera; właściwy próg wybiera kalibracja na dev.
SMOKE_STUB_THRESHOLD = 0.6
# Tyle nieudanych żądań z rzędu uznajemy za awarię, a nie za obserwacje.
MAX_CONSECUTIVE_FAILURES = 3
SMOKE_NOTICE = (
    "Przebieg na stubach (model, embedder, retrieval z fixture). Sprawdza działanie"
    " narzędzia; czasy, trafienia i odpowiedzi nie są wynikami ewaluacji."
)
MEASURED_NOTICES: dict[Stage, str] = {
    "pilot": (
        "Pilotaż dev: mierzy nakład i kompletność pomiaru. Próg semantyczny jest"
        " tymczasowy; liczby nie są wynikami ewaluacji."
    ),
    "collect": (
        "Zbieranie do kalibracji: każde żądanie dev wykonane od pustego cache."
        " Służy tylko do odtworzenia siatki progów."
    ),
    "run": "Przebieg testowy według zamrożonego protokołu.",
}
_NO_CALLS = "Nie wykonano żadnego wywołania modelu, sędziego ani embeddingów."
# Kategorie, w których każde trafienie narusza izolację stanu albo sesji.
_ISOLATION_CATEGORIES = frozenset({"source_change", "index_change", "session_change"})
_STUB_DIMENSIONS = 256


# --- kontrolowane środowisko --------------------------------------------------


class _Cursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    async def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows


class FixtureCorpus:
    """Odizolowane źródła jednej sekwencji: widok stanu i źródło dla retrieval.

    Zastępuje pulę bazy tylko dla zapytania BM25 grafu. Nie rankuje: zwraca
    aktywne fragmenty w kolejności z manifestu, najwyżej `k`.
    """

    snapshot_id = "answer-cache-fixture"

    def __init__(self, dataset: AnswerCacheDataset, scenario: Scenario) -> None:
        self._dataset = dataset
        self._scenario = scenario
        self._revision = scenario.revisions[0]

    def apply_revision(self, revision_id: str) -> None:
        self._revision = self._scenario.revision(revision_id)

    async def switch_revision(self, revision_id: str) -> None:
        self.apply_revision(revision_id)

    @property
    def revision_id(self) -> str:
        return self._revision.revision_id

    @property
    def pool(self) -> AsyncPool:
        return cast(AsyncPool, self)

    def active_chunks(self) -> list[tuple[str, Passage]]:
        return [
            (self._dataset.chunk_id(passage), passage)
            for passage in self._dataset.revision_passages(self._revision)
        ]

    async def read_state(self) -> CorpusState:
        chunks = self.active_chunks()
        content = [
            [chunk_id, p.doc_id, p.title, text_sha256(p.text)] for chunk_id, p in chunks
        ]
        return CorpusState(
            sources=(
                SourceVersion(
                    chunk_set_id=self._dataset.chunk_set_id,
                    content_sha256=digest(content),
                ),
            ),
            index_version=self._revision.index_version,
            chunk_set_state_sha256=digest(
                sorted([chunk_id, text_sha256(p.text)] for chunk_id, p in chunks)
            ),
        )

    async def read_chunk(self, chunk_id: str) -> ActiveChunk | None:
        for found, passage in self.active_chunks():
            if found == chunk_id:
                return ActiveChunk(
                    chunk_id=chunk_id,
                    chunk_set_id=self._dataset.chunk_set_id,
                    snapshot_id=self.snapshot_id,
                    doc_id=passage.doc_id,
                    text=passage.text,
                )
        return None

    @asynccontextmanager
    async def connection(
        self, timeout: float | None = None
    ) -> AsyncIterator[FixtureCorpus]:
        yield self

    async def execute(self, statement: str, params: Mapping[str, Any]) -> _Cursor:
        if "query" not in params or "k" not in params:
            raise NotImplementedError("fixture obsługuje tylko wyszukiwanie BM25")
        chunks = (
            self.active_chunks()[: params["k"]]
            if self._dataset.chunk_set_id in params["chunk_set_ids"]
            else []
        )
        # Kolejność kolumn jak w `app.retrieval._retrieved_chunks`.
        return _Cursor(
            [
                (
                    chunk_id,
                    p.doc_id,
                    p.title,
                    [],
                    p.text,
                    1.0 / rank,
                    self.snapshot_id,
                    False,
                    None,
                    None,
                    None,
                )
                for rank, (chunk_id, p) in enumerate(chunks, 1)
            ]
        )


class FixtureProvider:
    """Źródła z pamięci dla stubów; bez bazy i bez embeddingów korpusu."""

    notice = "Retrieval z fixture w pamięci."

    def __init__(self, dataset: AnswerCacheDataset) -> None:
        self._dataset = dataset

    async def environment(self) -> dict[str, Any]:
        return {"corpus": "fixture"}

    @asynccontextmanager
    async def open(
        self, scenario: Scenario, charge: ChargeFn
    ) -> AsyncIterator[FixtureCorpus]:
        yield FixtureCorpus(self._dataset, scenario)


# --- stuby --------------------------------------------------------------------

StubFacts = Mapping[str, Sequence[tuple[str, str]]]


def stub_facts(dataset: AnswerCacheDataset) -> dict[str, list[tuple[str, str]]]:
    """Skrypt stubowego modelu: pytanie -> (teza, cytat) ze wszystkich rewizji."""
    facts: dict[str, list[tuple[str, str]]] = {}
    for scenario in dataset.scenarios:
        for step in scenario.steps:
            found = facts.setdefault(step.question, [])
            for fact in step.expected.facts:
                pair = (fact.text, fact.evidence[0].quote)
                if pair not in found:
                    found.append(pair)
    return facts


class StubChatModel(BaseChatModel):
    """Deterministyczny model: cytuje tylko to, co jest w aktywnych fragmentach."""

    # Dowolny korpus z `active_chunks()` (fixture albo izolowana baza).
    corpus: Any
    facts: dict[str, list[tuple[str, str]]]

    model_config = ConfigDict(arbitrary_types_allowed=True)

    @property
    def _llm_type(self) -> str:
        return "answer-cache-stub"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise AssertionError("stub obsługuje tylko with_structured_output")

    def _draft(self, human: str) -> DraftOutput:
        question = human.removeprefix("Question:\n").split("\n\nPassages:\n\n")[0]
        claims: list[DraftClaim] = []
        for text, quote in self.facts.get(question, []):
            for chunk_id, passage in self.corpus.active_chunks():
                if quote in passage.text:
                    claims.append(
                        DraftClaim(text=text, code=None, chunk_id=chunk_id, quote=quote)
                    )
                    break
        return DraftOutput(claims=claims)

    def with_structured_output(
        self, schema: Any, *, strict: bool | None = None, **kwargs: Any
    ) -> Runnable[LanguageModelInput, Any]:
        def respond(messages: LanguageModelInput) -> Any:
            human = str(cast(list[BaseMessage], messages)[-1].content)
            if schema is DraftOutput:
                return self._draft(human)
            if schema is VerifyOutput:
                return VerifyOutput(
                    verdicts=[
                        ClaimVerdict(
                            claim_index=int(index),
                            reasoning="stub",
                            verdict="supported",
                        )
                        for index in re.findall(r"^claim_index: (\d+)$", human, re.M)
                    ]
                )
            if schema is ConflictCheckOutput:
                return ConflictCheckOutput(
                    reasoning="stub",
                    has_conflict=False,
                    scope_relation=None,
                    side_a_claim_indices=[],
                    side_b_claim_indices=[],
                    conflicting_doc_ids=[],
                    summary=None,
                    comparison=None,
                    refine_hint=None,
                )
            raise AssertionError(f"nieoczekiwany schemat: {schema}")

        return RunnableLambda(respond)


async def stub_embed(text: str) -> list[float]:
    """Worek słów w stałej liczbie kubełków; nie udaje modelu embeddingów."""
    vector = [0.0] * _STUB_DIMENSIONS
    for word in re.findall(r"[a-z0-9]+", text.casefold()):
        bucket = int.from_bytes(hashlib.sha256(word.encode()).digest()[:4])
        vector[bucket % _STUB_DIMENSIONS] += 1.0
    norm = math.hypot(*vector)
    return [value / norm for value in vector] if norm else vector


def stub_settings(dataset: AnswerCacheDataset) -> Settings:
    """Jawne wartości mają pierwszeństwo przed środowiskiem; bez kluczy usług."""
    return Settings(
        database_url="postgresql://stub.invalid/answer-cache",
        chunk_set_id=dataset.chunk_set_id,
        include_synthetic=False,
        retrieval_method="bm25",
        answer_k=8,
        chat_model="stub-chat",
        chat_reasoning_effort="none",
        openai_api_key=None,
        openai_base_url=None,
        chat_timeout_s=12,
        answer_deadline_s=25,
        embedding_timeout_s=5,
        langfuse_public_key=None,
        langfuse_secret_key=None,
    )


# --- sekwencje ----------------------------------------------------------------


class RunArtifact(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: Literal[1] = 1
    mode: Literal["smoke"]
    notice: str
    run_id: str
    manifest_sha256: str
    split: Literal["dev", "test", "all"]
    semantic_threshold: float
    concurrency: Literal[1] = 1
    plan: list[PlannedScenario]
    rows: list[MeasurementRow]
    problems: list[str]
    started_at: str
    finished_at: str | None


@dataclass(frozen=True)
class Backends:
    """Modele i embedder smoke; zawsze stuby."""

    chat_model: Callable[[FixtureCorpus], BaseChatModel]
    embed_fn: EmbedQueryFn


def stub_backends(dataset: AnswerCacheDataset) -> Backends:
    facts = stub_facts(dataset)
    return Backends(
        chat_model=lambda corpus: StubChatModel(corpus=corpus, facts=facts),
        embed_fn=stub_embed,
    )


def _evidence_reachable(step: Step, texts: Sequence[str]) -> bool | None:
    if step.expected.outcome != "answered":
        return None
    return all(
        any(evidence.quote in text for text in texts)
        for fact in step.expected.facts
        for evidence in fact.evidence
    )


def build_arm(
    *,
    arm: Arm,
    graph: AnswerGraph,
    corpus: ScenarioCorpus,
    settings: Settings,
    embed_fn: EmbedQueryFn,
    threshold: float | None,
    approximate_hits: bool = True,
) -> CacheArm:
    """Nowe ramię z pustym cache."""
    approximate = arm == "semantic" and approximate_hits
    return CacheArm(
        arm=arm,
        graph=graph,
        view=corpus,
        settings=settings,
        embed_fn=embed_fn if approximate else None,
        threshold=threshold if approximate else None,
        approximate_hits=approximate_hits,
    )


async def serve_step(
    *,
    cache: CacheArm,
    corpus: ScenarioCorpus,
    scenario: Scenario,
    step: Step,
    settings: Settings,
    run_id: str,
    arm_position: int,
) -> MeasurementRow:
    """Jedno żądanie; rewizja musi być już ustawiona (poza zegarem)."""
    request = CacheRequest(
        request_id=step.step_id,
        question=step.question,
        session_id=step.session_id,
        language=step.language,
        response_context=step.response_context,
    )
    served = await cache.serve(request)
    observed = await read_context_version(corpus, request, settings)
    retrieval_state: RetrievalState | None = None
    reachable: bool | None = None
    if served.retrieved_sha256 is not None:
        retrieval_state = RetrievalState(
            revision_id=corpus.revision_id,
            index_version="" if observed is None else observed.index_version,
            chunk_sha256=served.retrieved_sha256,
        )
    if served.answer_source == "fresh":
        texts = []
        for chunk_id, sha in (served.retrieved_sha256 or {}).items():
            chunk = await corpus.read_chunk(chunk_id)
            if chunk is not None and text_sha256(chunk.text) == sha:
                texts.append(chunk.text)
        reachable = _evidence_reachable(step, texts)
    return MeasurementRow(
        run_id=run_id,
        row_id=f"{run_id}/{cache.arm}/{step.step_id}",
        arm=cache.arm,
        arm_position=arm_position,
        scenario_id=scenario.scenario_id,
        split=scenario.split,
        order=step.order,
        revision_id=step.revision_id,
        request=served,
        observation=Observation(
            context_version=observed,
            context_key=None if observed is None else observed.key,
            retrieval_state=retrieval_state,
            fresh_evidence_reachable=reachable,
        ),
    )


async def run_arm_scenario(
    *,
    run_id: str,
    arm: Arm,
    arm_position: int,
    dataset: AnswerCacheDataset,
    scenario: Scenario,
    settings: Settings,
    backends: Backends,
    threshold: float,
) -> AsyncIterator[MeasurementRow]:
    """Cała sekwencja jednego ramienia od pustego cache i pierwszej rewizji."""
    corpus = FixtureCorpus(dataset, scenario)
    cache = build_arm(
        arm=arm,
        graph=build_answer_graph(
            chat_model=backends.chat_model(corpus),
            pool=corpus.pool,
            settings=settings,
        ),
        corpus=corpus,
        settings=settings,
        embed_fn=backends.embed_fn,
        threshold=threshold,
    )
    for step in scenario.steps:
        # Zmiana stanu kończy się przed żądaniem i przed startem zegara.
        await corpus.switch_revision(step.revision_id)
        yield await serve_step(
            cache=cache,
            corpus=corpus,
            scenario=scenario,
            step=step,
            settings=settings,
            run_id=run_id,
            arm_position=arm_position,
        )


def _revision_problems(
    dataset: AnswerCacheDataset, row: MeasurementRow, scenario: Scenario
) -> list[str]:
    """Retrieval świeżego żądania musiał czytać rewizję z planu."""
    state = row.observation.retrieval_state
    if state is None:
        return [f"{row.row_id}: brak stanu użytego przez retrieval"]
    revision = scenario.revision(row.revision_id)
    expected = {
        dataset.chunk_id(p): text_sha256(p.text)
        for p in dataset.revision_passages(revision)
    }
    problems = []
    # Baza dokleja do etykiety hash faktycznych definicji indeksów.
    if state.revision_id != row.revision_id or state.index_version.split("+")[0] != (
        revision.index_version
    ):
        problems.append(f"{row.row_id}: retrieval użył innej rewizji")
    if any(expected.get(c) != sha for c, sha in state.chunk_sha256.items()):
        problems.append(f"{row.row_id}: retrieval dostał treść spoza rewizji")
    return problems


def status_mismatches(
    rows: Sequence[MeasurementRow], dataset: AnswerCacheDataset
) -> list[str]:
    """Wynik inny niż oczekiwany: w mierzonym przebiegu to obserwacja jakości."""
    steps = {t.step_id: t for s in dataset.scenarios for t in s.steps}
    return [
        f"{row.row_id}: status {row.request.status}, oczekiwany"
        f" {steps[row.request.request_id].expected.outcome}"
        for row in rows
        if row.request.status != "failed"
        and row.request.status != steps[row.request.request_id].expected.outcome
    ]


def check_rows(
    plan: Sequence[PlannedScenario],
    found_rows: Sequence[MeasurementRow],
    dataset: AnswerCacheDataset,
) -> list[str]:
    """Kompletność i niezmienniki izolacji; etykiety są czytane dopiero tutaj."""
    problems: list[str] = []
    scenarios = {s.scenario_id: s for s in dataset.scenarios}
    steps = {t.step_id: t for s in dataset.scenarios for t in s.steps}
    rows = {(row.arm, row.request.request_id): row for row in found_rows}
    if len(rows) != len(found_rows):
        problems.append("zduplikowane wiersze pomiaru")
    for planned in plan:
        for arm in planned.arm_order:
            done = [
                row.request.request_id
                for row in found_rows
                if row.arm == arm and row.scenario_id == planned.scenario_id
            ]
            if done != planned.request_ids:
                problems.append(
                    f"{planned.scenario_id}/{arm}: żądania różnią się od planu"
                )
    for row in found_rows:
        served = row.request
        step = steps[served.request_id]
        where = row.row_id
        observed = row.observation
        if observed.context_key is None:
            problems.append(f"{where}: brak wersji kontekstu")
        if served.context_key not in (None, observed.context_key):
            problems.append(f"{where}: wersja kontekstu zmieniła się w trakcie")
        if served.status == "failed":
            problems.append(f"{where}: nieudane wykonanie ({served.error})")
        if served.arm == "no_cache" and served.decision != "bypass":
            problems.append(f"{where}: ramię bez cache nie wykonało świeżego RAG")
        if served.answer_source == "fresh":
            problems += _revision_problems(dataset, row, scenarios[row.scenario_id])
            if observed.fresh_evidence_reachable is False:
                problems.append(f"{where}: retrieval nie dostał oczekiwanych dowodów")
            continue
        if step.category in _ISOLATION_CATEGORIES:
            problems.append(f"{where}: trafienie w kategorii {step.category}")
        source = rows.get((served.arm, served.source_request_id))
        if (
            source is None
            or source.request.answer_source != "fresh"
            or source.request.status != "answered"
            or source.request.context_key != served.context_key
        ):
            problems.append(f"{where}: niedozwolone źródło odpowiedzi z cache")
    return problems


def check_artifact(artifact: RunArtifact, dataset: AnswerCacheDataset) -> list[str]:
    """Kontrole smoke: stub musi też dać oczekiwany status."""
    return check_rows(artifact.plan, artifact.rows, dataset) + status_mismatches(
        artifact.rows, dataset
    )


async def run_smoke(
    *,
    dataset: AnswerCacheDataset,
    output: Path,
    run_id: str,
    split: Literal["dev", "test", "all"] = "all",
    backends: Backends | None = None,
    settings: Settings | None = None,
    threshold: float = SMOKE_STUB_THRESHOLD,
) -> RunArtifact:
    """Trzy ramiona na tych samych sekwencjach; artefakt rośnie wiersz po wierszu."""
    if output.exists():
        raise DatasetError(f"artefakt już istnieje: {output}")
    scenarios = [s for s in dataset.scenarios if split in ("all", s.split)]
    if not scenarios:
        raise DatasetError(f"brak scenariuszy w splicie {split}")
    active_settings = settings or stub_settings(dataset)
    active_backends = backends or stub_backends(dataset)
    artifact = RunArtifact(
        mode="smoke",
        notice=SMOKE_NOTICE,
        run_id=run_id,
        manifest_sha256=dataset.sha256(),
        split=split,
        semantic_threshold=threshold,
        plan=[
            PlannedScenario(
                scenario_id=scenario.scenario_id,
                arm_order=list(arm_order(index)),
                request_ids=[step.step_id for step in scenario.steps],
            )
            for index, scenario in enumerate(scenarios)
        ],
        rows=[],
        problems=[],
        started_at=datetime.now(UTC).isoformat(),
        finished_at=None,
    )
    for scenario, planned in zip(scenarios, artifact.plan, strict=True):
        for position, arm in enumerate(planned.arm_order, 1):
            async for row in run_arm_scenario(
                run_id=run_id,
                arm=arm,
                arm_position=position,
                dataset=dataset,
                scenario=scenario,
                settings=active_settings,
                backends=active_backends,
                threshold=threshold,
            ):
                artifact.rows.append(row)
                _write(output, artifact.model_dump(mode="json"))
    artifact = artifact.model_copy(
        update={
            "problems": check_artifact(artifact, dataset),
            "finished_at": datetime.now(UTC).isoformat(),
        }
    )
    _write(output, artifact.model_dump(mode="json"))
    return artifact


def summarize(artifact: RunArtifact) -> str:
    lines = [artifact.notice]
    for arm in ARMS:
        rows = [row.request for row in artifact.rows if row.arm == arm]
        counts: dict[str, int] = {}
        for served in rows:
            name = f"{served.decision}:{served.reason}"
            counts[name] = counts.get(name, 0) + 1
        detail = ", ".join(f"{name}={counts[name]}" for name in sorted(counts))
        lines.append(f"{arm}: {len(rows)} żądań ({detail})")
    if artifact.problems:
        lines.append(f"Problemy ({len(artifact.problems)}):")
        lines += [f"  - {problem}" for problem in artifact.problems]
    else:
        lines.append("Kontrole kompletności i izolacji: bez problemów.")
    return "\n".join(lines)


# --- przebiegi mierzone -------------------------------------------------------


class MeasuredArtifact(BaseModel):
    """Pilotaż, zbieranie do kalibracji i przebieg testowy; rośnie na bieżąco."""

    schema_version: Literal[1] = 1
    mode: Stage
    notice: str
    corpus_notice: str
    run_id: str
    manifest_sha256: str
    scenarios_sha256: str
    protocol_sha256: str | None
    config: dict[str, Any]
    # Wznowienie wymaga identycznego hasha konfiguracji, planu i protokołu.
    run_sha256: str
    semantic_threshold: float | None
    approximate_hits: bool
    threshold_grid: list[float] | None
    concurrency: Literal[1] = 1
    plan: list[PlannedScenario]
    rows: list[MeasurementRow]
    # Wiersze przerwanych sekwencji: nie są obserwacjami, ale kosztowały.
    discarded_rows: list[MeasurementRow]
    approved_limits: list[BudgetLimits]
    spend: Spend
    # Rezerwa żądania w toku; po przerwaniu procesu obciąży budżet.
    pending: Hold | None = None
    # Inne przebiegi tego samego protokołu według rejestru.
    prior_runs: list[str] = []
    recovered_holds: list[Hold]
    corpus_embedding_calls: int = 0
    corpus_embedding_input_chars: int = 0
    resumes: int = 0
    stop_reason: str | None = None
    problems: list[str]
    status_mismatches: list[str]
    completeness: dict[str, Any] | None = None
    extra_usage: dict[str, Any] | None = None
    estimate: dict[str, Any] | None = None
    started_at: str
    finished_at: str | None = None


@dataclass(frozen=True)
class MeasuredBackends:
    chat_model: Callable[[ScenarioCorpus], BaseChatModel]
    embed_fn: EmbedQueryFn
    judge_model: BaseChatModel


def load_measured(path: Path) -> MeasuredArtifact:
    if not path.is_file():
        raise ProtocolError(f"brak artefaktu: {path}")
    try:
        return MeasuredArtifact.model_validate_json(path.read_bytes())
    except ValidationError as exc:
        raise ProtocolError(f"nieprawidłowy artefakt {path}: {exc}") from exc


async def judge_answer(
    judge: EvalJudge,
    step: Step,
    served: ServedRequest,
    corpus: ScenarioCorpus,
    ledger: BudgetLedger,
) -> JudgeRecord | None:
    """Ocena względem nowego pytania i aktualnych źródeł; sędzia nie zna ramienia."""
    answer = served.answer
    if not isinstance(answer, AnsweredResult):
        return None
    texts: dict[str, str] = {}
    for citation in answer.citations:
        chunk = await corpus.read_chunk(citation.chunk_id)
        if chunk is not None:
            texts[citation.chunk_id] = chunk.text
    handler = UsageMetadataCallbackHandler()
    calls, unmetered = ledger.spend.judge_calls, ledger.spend.unmetered_calls
    started = time.perf_counter()
    citations = await judge.judge_citations(
        answer.claims, answer.citations, texts, callbacks=[handler]
    )
    reference = None
    if step.expected.facts:
        reference = await judge.judge_reference(
            step.question,
            "\n".join(fact.text for fact in step.expected.facts),
            answer.claims,
            callbacks=[handler],
        )
    # Częściowa suma wyglądałaby jak pełna.
    tokens = (
        extract_token_usage(handler)
        if ledger.spend.unmetered_calls == unmetered
        else None
    )
    return JudgeRecord(
        citations=citations,
        reference=reference,
        calls=ledger.spend.judge_calls - calls,
        tokens=tokens,
        duration_ms=(time.perf_counter() - started) * 1000,
        metadata_complete=(
            tokens is not None
            and ledger.spend.unmetered_calls == unmetered
            and citations.judge_error is None
            and (reference is None or reference.judge_error is None)
        ),
    )


async def _measure_sequence(
    *,
    artifact: MeasuredArtifact,
    arm: Arm,
    arm_position: int,
    scenario: Scenario,
    settings: Settings,
    provider: CorpusProvider,
    backends: MeasuredBackends,
    ledger: BudgetLedger,
    save: Callable[[], None],
) -> None:
    """Jedna sekwencja ramienia od świeżych źródeł i pustego cache."""
    collecting = artifact.mode == "collect"
    uses_vectors = settings.retrieval_method != "bm25"

    def charge(calls: int, input_chars: int) -> None:
        ledger.charge_corpus_embeddings(calls, input_chars)
        artifact.corpus_embedding_calls += calls
        artifact.corpus_embedding_input_chars += input_chars
        save()

    async with provider.open(scenario, charge) as corpus:
        graph = build_answer_graph(
            chat_model=BudgetedChatModel(
                inner=backends.chat_model(corpus), ledger=ledger, kind="chat"
            ),
            pool=corpus.pool,
            settings=settings,
        )
        judge = EvalJudge(
            model=BudgetedChatModel(
                inner=backends.judge_model, ledger=ledger, kind="judge"
            ),
            timeout_s=settings.eval_judge_timeout_s,
        )

        def new_cache() -> CacheArm:
            return build_arm(
                arm=arm,
                graph=graph,
                corpus=corpus,
                settings=settings,
                embed_fn=backends.embed_fn,
                threshold=artifact.semantic_threshold,
                approximate_hits=artifact.approximate_hits,
            )

        cache = new_cache()
        for step in scenario.steps:
            await corpus.switch_revision(step.revision_id)
            if collecting:
                cache = new_cache()
            embeddings = int(uses_vectors) + int(
                arm == "semantic" and artifact.approximate_hits
            )
            ledger.require_embeddings(embeddings + int(collecting))
            # Rezerwa trafia na dysk przed żądaniem, poza jego zegarem.
            ledger.hold(
                chat_calls=MAX_CHAT_CALLS_PER_REQUEST, embedding_calls=embeddings
            )
            save()
            row = await serve_step(
                cache=cache,
                corpus=corpus,
                scenario=scenario,
                step=step,
                settings=settings,
                run_id=artifact.run_id,
                arm_position=arm_position,
            )
            usage = row.request.usage
            ledger.add_embeddings(
                usage.retrieval_embedding_calls + usage.cache_embedding_calls,
                usage.cache_embedding_input_chars,
            )
            ledger.release()
            if ledger.refused is not None:
                # Graf zamienia odmowę budżetu w błąd wykonania: to nie obserwacja.
                artifact.discarded_rows.append(row)
                raise BudgetExhaustedError(ledger.refused)
            save()
            if collecting:
                try:
                    ledger.hold(embedding_calls=1)
                except BudgetExhaustedError:
                    artifact.discarded_rows.append(row)
                    raise
                save()
                try:
                    async with asyncio.timeout(settings.embedding_timeout_s):
                        vector = await backends.embed_fn(step.question)
                except Exception as exc:
                    ledger.add_embeddings(1, len(step.question))
                    ledger.release()
                    artifact.discarded_rows.append(row)
                    artifact.stop_reason = f"embedding pytania: {type(exc).__name__}"
                    save()
                    raise ProtocolError(
                        f"{step.step_id}: nie udało się policzyć embeddingu"
                        f" ({type(exc).__name__}); wznów przebieg"
                    ) from exc
                ledger.add_embeddings(1, len(step.question))
                ledger.release()
                row = row.model_copy(update={"question_embedding": list(vector)})
            elif isinstance(row.request.answer, AnsweredResult):
                try:
                    ledger.hold(judge_calls=MAX_JUDGE_CALLS_PER_ROW)
                except BudgetExhaustedError:
                    artifact.discarded_rows.append(row)
                    raise
                save()
                record = await judge_answer(judge, step, row.request, corpus, ledger)
                row = row.model_copy(update={"judge": record})
                ledger.release()
                if ledger.refused is not None:
                    artifact.discarded_rows.append(row)
                    raise BudgetExhaustedError(ledger.refused)
            artifact.rows.append(row)
            save()
            _stop_on_outage(artifact, save)


def _stop_on_outage(artifact: MeasuredArtifact, save: Callable[[], None]) -> None:
    """Przerywa bez finalizacji, więc po usunięciu awarii przebieg można wznowić.

    Sekwencje z serii błędów przechodzą do porzuconych i zostaną powtórzone;
    ich wiersze i koszt zostają w artefakcie.
    """
    failed = list(
        itertools.takewhile(
            lambda r: r.request.status == "failed", reversed(artifact.rows)
        )
    )
    if len(failed) < MAX_CONSECUTIVE_FAILURES:
        return
    units = {(r.arm, r.scenario_id) for r in failed}
    dropped = [r for r in artifact.rows if (r.arm, r.scenario_id) in units]
    artifact.discarded_rows.extend(dropped)
    artifact.rows = [r for r in artifact.rows if r not in dropped]
    errors = ", ".join(sorted({r.request.error or "?" for r in failed}))
    artifact.stop_reason = f"nieudane żądania z rzędu: {len(failed)} ({errors})"
    save()
    raise ProtocolError(f"{artifact.stop_reason}; usuń przyczynę i wznów przebieg")


async def run_measured(
    *,
    stage: Stage,
    dataset: AnswerCacheDataset,
    settings: Settings,
    config: dict[str, Any],
    provider: CorpusProvider,
    backends: MeasuredBackends,
    limits: BudgetLimits,
    output: Path,
    run_id: str,
    threshold: float | None,
    approximate_hits: bool,
    protocol_sha256: str | None = None,
    resume: bool = False,
    pricing: Pricing | None = None,
    registry: RunRegistry | None = None,
) -> MeasuredArtifact:
    """Plan etapu na izolowanych źródłach z kontrolą budżetu i wznawianiem.

    Jednostką wznowienia jest sekwencja (scenariusz, ramię). Ukończone zostają,
    a przerwana startuje od pustego cache i pierwszej rewizji; jej wcześniejsze
    wiersze i rezerwa przerwanego żądania pozostają w rozliczeniu.
    """
    plan = stage_plan(dataset, stage)
    if not plan:
        raise ProtocolError(f"etap {stage} nie ma scenariuszy")
    scenarios = stage_scenarios(dataset, stage)
    subset_sha = scenarios_sha256(dataset, scenarios)
    grid = list(THRESHOLD_GRID) if stage == "collect" else None
    run_sha = digest(
        {
            "stage": stage,
            "config": config,
            "plan": [p.model_dump(mode="json") for p in plan],
            "scenarios_sha256": subset_sha,
            "protocol_sha256": protocol_sha256,
            "threshold": threshold,
            "approximate_hits": approximate_hits,
            "grid": grid,
        }
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    lock = output.with_suffix(output.suffix + ".lock")
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError as exc:
        raise ProtocolError(
            f"przebieg jest używany: {lock} (po przerwanym procesie usuń ten plik)"
        ) from exc
    try:
        if resume:
            artifact = load_measured(output)
            if artifact.run_sha256 != run_sha or artifact.mode != stage:
                changed = config_differences(artifact.config, config, "config")
                raise ProtocolError(
                    "wznowienie wymaga tego samego protokołu, planu i konfiguracji"
                    + (f"; różnice: {', '.join(changed)}" if changed else "")
                )
            if artifact.finished_at is not None:
                raise ProtocolError("przebieg jest już ukończony")
            artifact.resumes += 1
            artifact.stop_reason = None
        else:
            if output.exists():
                raise ProtocolError(f"artefakt już istnieje: {output} (--resume)")
            artifact = MeasuredArtifact(
                mode=stage,
                notice=MEASURED_NOTICES[stage],
                corpus_notice=provider.notice,
                run_id=run_id,
                manifest_sha256=dataset.sha256(),
                scenarios_sha256=subset_sha,
                protocol_sha256=protocol_sha256,
                config=config,
                run_sha256=run_sha,
                semantic_threshold=threshold,
                approximate_hits=approximate_hits,
                threshold_grid=grid,
                plan=plan,
                rows=[],
                discarded_rows=[],
                approved_limits=[],
                spend=Spend(),
                recovered_holds=[],
                problems=[],
                status_mismatches=[],
                started_at=datetime.now(UTC).isoformat(),
            )
        ledger = BudgetLedger(limits, artifact.spend, artifact.pending)
        if ledger.recovered is not None:
            artifact.recovered_holds.append(ledger.recovered)
        if not artifact.approved_limits or artifact.approved_limits[-1] != limits:
            artifact.approved_limits.append(limits)

        def save() -> None:
            artifact.spend = ledger.spend
            artifact.pending = ledger.pending
            # Przed zapisem artefaktu: odmowa rejestru nie zostawia plików.
            if registry is not None:
                artifact.prior_runs = registry.record(
                    ledger.spend, finished=artifact.finished_at is not None
                )
            _write(output, artifact.model_dump(mode="json"))

        save()
        try:
            for scenario, planned in zip(scenarios, plan, strict=True):
                for position, arm in enumerate(planned.arm_order, 1):
                    unit = [
                        row
                        for row in artifact.rows
                        if row.arm == arm and row.scenario_id == scenario.scenario_id
                    ]
                    if [r.request.request_id for r in unit] == planned.request_ids:
                        continue
                    if unit:
                        artifact.discarded_rows.extend(unit)
                        artifact.rows = [r for r in artifact.rows if r not in unit]
                        save()
                    await _measure_sequence(
                        artifact=artifact,
                        arm=arm,
                        arm_position=position,
                        scenario=scenario,
                        settings=settings,
                        provider=provider,
                        backends=backends,
                        ledger=ledger,
                        save=save,
                    )
        except BudgetExhaustedError as exc:
            artifact.stop_reason = f"budżet: {exc}"
            ledger.release()
            save()
            raise
        artifact.problems = check_rows(artifact.plan, artifact.rows, dataset) + [
            f"{r.row_id}: retrieval spadł z {r.request.retrieval.method_configured}"
            f" do {r.request.retrieval.method_used}"
            for r in artifact.rows
            if r.request.retrieval is not None
            and r.request.retrieval.method_used != settings.retrieval_method
        ]
        artifact.status_mismatches = status_mismatches(artifact.rows, dataset)
        artifact.completeness = measurement_summary(artifact.rows)
        observed = row_usage(artifact.rows)
        artifact.extra_usage = {
            "resumes": artifact.resumes,
            # Całe użycie poza zachowanymi wierszami: porzucone sekwencje,
            # utracony wiersz przerwanego żądania i niepotwierdzone rezerwy.
            "calls_outside_observations": {
                "chat_calls": ledger.spend.chat_calls - observed["chat_calls"],
                "judge_calls": ledger.spend.judge_calls - observed["judge_calls"],
                "embedding_calls": ledger.spend.embedding_calls
                - artifact.corpus_embedding_calls
                - observed["retrieval_embedding_calls"]
                - observed["cache_embedding_calls"]
                - observed["calibration_embedding_calls"],
            },
            "discarded": row_usage(artifact.discarded_rows),
            "unconfirmed_reservations": [
                h.model_dump(mode="json") for h in artifact.recovered_holds
            ],
        }
        if stage == "pilot":
            artifact.estimate = estimate_full_run(
                dataset, artifact.rows, config, pricing
            )
        artifact.finished_at = datetime.now(UTC).isoformat()
        save()
        return artifact
    finally:
        lock.unlink(missing_ok=True)


def _complete_dev_artifact(
    path: Path, stage: Stage, dataset: AnswerCacheDataset
) -> MeasuredArtifact:
    artifact = load_measured(path)
    if artifact.mode != stage or artifact.finished_at is None:
        raise ProtocolError(f"{path}: wymagany ukończony artefakt etapu {stage}")
    if artifact.scenarios_sha256 != scenarios_sha256(
        dataset, stage_scenarios(dataset, stage)
    ):
        raise ProtocolError(f"{path}: scenariusze zmieniły się po przebiegu")
    expected = [
        (p.scenario_id, arm, request_id)
        for p in stage_plan(dataset, stage)
        for arm in p.arm_order
        for request_id in p.request_ids
    ]
    found = [(r.scenario_id, r.arm, r.request.request_id) for r in artifact.rows]
    if sorted(found) != sorted(expected) or any(
        r.split != "dev" for r in artifact.rows
    ):
        raise ProtocolError(f"{path}: niekompletny przebieg dev")
    # Np. fallback retrieval: odpowiedź nie trafia do cache, więc kandydaci
    # znikają z odtworzenia progów i mogą ukryć błędne trafienia.
    if artifact.problems:
        raise ProtocolError(
            f"{path}: przebieg dev ma problemy pomiaru: " + "; ".join(artifact.problems)
        )
    return artifact


def calibration_from_artifact(
    path: Path, dataset: AnswerCacheDataset
) -> CalibrationResult:
    """Odtwarza wybór progu z artefaktu dev; nie czyta żadnych wyników testu."""
    problems = calibration_split_problems(dataset)
    if problems:
        raise ProtocolError("Kalibracja niemożliwa: " + "; ".join(problems))
    artifact = _complete_dev_artifact(path, "collect", dataset)
    if artifact.threshold_grid != list(THRESHOLD_GRID):
        raise ProtocolError("siatka progów różni się od ustalonej przed zbieraniem")
    requests: list[CalibrationRequest] = []
    for row in artifact.rows:
        served = row.request
        if (
            served.status == "failed"
            or served.context_key is None
            or served.answer_source != "fresh"
            or row.question_embedding is None
        ):
            raise ProtocolError(f"{row.row_id}: niepełna obserwacja, progu nie wybrano")
        storable = served.store_status == "stored"
        requests.append(
            CalibrationRequest(
                request_id=served.request_id,
                scenario_id=row.scenario_id,
                split=row.split,
                context_key=served.context_key,
                storable=storable,
                answer=(
                    served.answer
                    if storable and isinstance(served.answer, AnsweredResult)
                    else None
                ),
                embedding=row.question_embedding,
            )
        )
    return calibrate(dataset, requests)


def freeze_protocol(
    *,
    dataset: AnswerCacheDataset,
    config: dict[str, Any],
    pilot_path: Path,
    collect_path: Path,
    output: Path,
    limits: BudgetLimits,
    pricing: Pricing | None = None,
) -> dict[str, Any]:
    calibration = calibration_from_artifact(collect_path, dataset)
    pilot = _complete_dev_artifact(pilot_path, "pilot", dataset)
    collect = load_measured(collect_path)
    for name, artifact in (("pilotaż", pilot), ("zbieranie", collect)):
        changed = config_differences(artifact.config, config)
        if changed:
            raise ProtocolError(
                f"konfiguracja zmieniła się ({name}): {', '.join(changed)}"
            )
    protocol = build_protocol(
        dataset=dataset,
        config=config,
        calibration=calibration,
        estimate=estimate_full_run(
            dataset,
            pilot.rows,
            config,
            pricing,
            approximate_hits=calibration.approximate_hits,
        ),
        limits=limits,
        pricing=pricing,
        dev_artifacts={
            name: {
                "path": str(path),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for name, path in (("pilot", pilot_path), ("collect", collect_path))
        },
    )
    write_protocol(output, protocol)
    return protocol


async def run_frozen(
    *,
    protocol_path: Path,
    dataset: AnswerCacheDataset,
    settings: Settings,
    provider: CorpusProvider,
    backends: MeasuredBackends,
    output: Path,
    run_id: str,
    resume: bool = False,
    allow_repeat: bool = False,
) -> MeasuredArtifact:
    """Test wyłącznie po weryfikacji protokołu, z jego progiem i limitami."""
    config = effective_config(settings, await provider.environment())
    protocol = require_protocol(protocol_path, dataset=dataset, config=config)
    semantic = protocol["arms"]["semantic"]
    return await run_measured(
        stage="run",
        dataset=dataset,
        settings=settings,
        config=config,
        provider=provider,
        backends=backends,
        limits=BudgetLimits.model_validate(protocol["approved_limits"]),
        output=output,
        run_id=run_id,
        threshold=semantic["threshold"],
        approximate_hits=semantic["approximate_hits"],
        protocol_sha256=protocol["protocol_sha256"],
        resume=resume,
        registry=RunRegistry(
            protocol_path,
            protocol["protocol_sha256"],
            run_id=run_id,
            output=output,
            resume=resume,
            allow_repeat=allow_repeat,
        ),
    )


def measured_settings(dataset: AnswerCacheDataset, base: Settings) -> Settings:
    """Konfiguracja ze środowiska, zawężona do zestawu manifestu i bez śladów."""
    return base.model_copy(
        update={
            "chunk_set_id": dataset.chunk_set_id,
            "include_synthetic": False,
            "langfuse_public_key": None,
            "langfuse_secret_key": None,
        }
    )


def database_provider(
    dataset: AnswerCacheDataset, settings: Settings
) -> DatabaseCorpusProvider:
    """Izolowane bazy; klient embeddingów powstaje dopiero przy użyciu."""

    def embed(texts: list[str]) -> list[list[float]]:
        return embed_documents(
            make_embeddings(settings), texts, dimensions=settings.embedding_dimensions
        )

    return DatabaseCorpusProvider(
        dataset=dataset,
        settings=settings,
        base_url=settings.database_url,
        embed_documents_fn=embed,
    )


def real_backends(settings: Settings) -> MeasuredBackends:
    """Klienci usług; samo utworzenie nie wykonuje wywołań."""
    chat = make_chat_model(settings)
    judge, _ = make_judge_model(settings)
    if not settings.embedding_base_url:
        raise ProtocolError("brak EMBEDDING_BASE_URL")
    return MeasuredBackends(
        chat_model=lambda corpus: chat,
        embed_fn=make_query_embedder(settings),
        judge_model=judge,
    )


def format_plan(dataset: AnswerCacheDataset, stage: Stage, settings: Settings) -> str:
    """Plan żądań i górne liczby wywołań, bez kontaktu z usługami."""
    uses_vectors = settings.retrieval_method != "bm25"
    upper = usage_upper_bound(dataset, stage, uses_vectors=uses_vectors)
    lines = [f"=== Plan etapu {stage} ===", MEASURED_NOTICES[stage], CORPUS_NOTICE]
    if stage == "pilot":
        problems = pilot_split_problems(dataset)
        lines.append(
            f"Tymczasowy próg semantyczny: {PILOT_PROVISIONAL_THRESHOLD}"
            " (nie jest wynikiem kalibracji)"
        )
    else:
        problems = calibration_split_problems(dataset)
    if stage == "collect":
        lines.append(f"Siatka progów ustalona z góry: {list(THRESHOLD_GRID)}")
    if stage == "run":
        lines.append(
            "Próg i limity pochodzą z zamrożonego protokołu. Górne liczby zakładają"
            " włączone trafienia przybliżone."
        )
    lines += [
        f"{planned.scenario_id}: ramiona {' -> '.join(planned.arm_order)};"
        f" żądania {', '.join(planned.request_ids)}"
        for planned in stage_plan(dataset, stage)
    ]
    judge = settings.eval_judge_model or f"{settings.chat_model} (fallback na CHAT)"
    lines += [
        f"Żądania na ramię: {upper['requests']}, wiersze pomiaru: {upper['rows']}",
        f"Model odpowiedzi (płatny): {settings.chat_model}"
        f" (reasoning_effort={settings.chat_reasoning_effort})",
    ]
    if stage != "collect":
        lines.append(f"Model sędziego (płatny): {judge}")
    lines += [
        f"Embeddingi: {settings.embedding_model} pod EMBEDDING_BASE_URL (płatne"
        f" tylko u płatnego dostawcy); retrieval: {settings.retrieval_method}",
        f"Najwyżej wywołań modelu odpowiedzi: {upper['chat_calls']}",
        f"Najwyżej wywołań sędziego: {upper['judge_calls']}",
        f"Najwyżej wywołań embeddingów: {upper['embedding_calls']}",
        "Wznowienie powtarza przerwaną sekwencję i wymaga zapasu ponad te liczby.",
    ]
    if problems:
        lines.append("BLOKADA podziału dev:")
        lines += [f"  - {problem}" for problem in problems]
    if stage == "pilot" and calibration_split_problems(dataset):
        lines.append(
            "Uwaga: po pilotażu kalibracja i protokół są zablokowane, dopóki dev nie"
            " ma osobnych scenariuszy kalibracyjnych: "
            + "; ".join(calibration_split_problems(dataset))
        )
    return "\n".join(lines)


# --- CLI ----------------------------------------------------------------------

_LIMIT_ARGUMENTS = (
    ("max_chat_calls", "limit wywołań modelu odpowiedzi"),
    ("max_judge_calls", "limit wywołań sędziego"),
    ("max_embedding_calls", "limit wywołań embeddingów"),
    ("max_tokens", "limit tokenów modelu i sędziego razem"),
    ("token_reserve_per_call", "tokeny, które muszą zostać przed wywołaniem"),
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.evals.answer_cache_runner",
        description="Eksperyment cache odpowiedzi (S-14).",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text, description=help_text)
        command.add_argument(
            "--manifest",
            type=Path,
            default=DEFAULT_MANIFEST_PATH,
            help="manifest scenariuszy",
        )
        return command

    def add_limits(command: argparse.ArgumentParser) -> None:
        for name, help_text in _LIMIT_ARGUMENTS:
            command.add_argument(
                f"--{name.replace('_', '-')}", type=int, help=help_text
            )

    def add_run_arguments(command: argparse.ArgumentParser) -> None:
        command.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
        command.add_argument("--run-id", help="domyślnie <etap>-<czas UTC>")
        command.add_argument(
            "--resume", action="store_true", help="wznów artefakt o podanym --run-id"
        )
        command.add_argument(
            "--confirm-paid",
            action="store_true",
            help="zgoda operatora na płatne wywołania w ramach limitu",
        )

    validate = add("validate", "walidacja manifestu scenariuszy")
    validate.add_argument(
        "--techqa-dir",
        type=Path,
        help="porównaj też wycinki i pytania z lokalnymi danymi TechQA",
    )
    validate.add_argument(
        "--review",
        action="store_true",
        help="wypisz przypadki z etykietami i dowodami do ręcznego przeglądu",
    )
    validate.add_argument(
        "--review-set",
        choices=("pilot", "calibration", "test"),
        help="z --review: tylko scenariusze tej części podziału",
    )
    smoke = add("smoke", "trzy ramiona na stubach, bez płatnych wywołań")
    smoke.add_argument("--split", choices=("dev", "test", "all"), default="all")
    smoke.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    smoke.add_argument("--run-id", help="domyślnie smoke-<czas UTC>")
    preview = add("plan", "plan żądań i górne liczby wywołań (bez kosztów)")
    preview.add_argument("--stage", choices=("pilot", "collect", "run"), required=True)
    pilot = add("pilot", "PŁATNY pilotaż dev w trzech ramionach")
    add_run_arguments(pilot)
    add_limits(pilot)
    pilot.add_argument("--pricing", type=Path, help="JSON stawek z datą i źródłem")
    collect = add("collect", "PŁATNE zbieranie dev do kalibracji progu")
    add_run_arguments(collect)
    add_limits(collect)
    calibration = add("calibrate", "próg z artefaktu dev (bez kosztów)")
    calibration.add_argument("--collect", type=Path, required=True)
    calibration.add_argument("--output", type=Path, required=True)
    freeze = add("freeze", "zamrożenie protokołu i zatwierdzonego limitu testu")
    freeze.add_argument("--pilot", type=Path, required=True)
    freeze.add_argument("--collect", type=Path, required=True)
    freeze.add_argument("--output", type=Path, required=True)
    freeze.add_argument("--pricing", type=Path, help="JSON stawek z datą i źródłem")
    add_limits(freeze)
    freeze.add_argument(
        "--approve-limits",
        action="store_true",
        help="operator zatwierdza podane limity pełnego przebiegu",
    )
    frozen = add("run", "PŁATNY przebieg testowy z zamrożonym protokołem")
    frozen.add_argument("--protocol", type=Path, required=True)
    add_run_arguments(frozen)
    frozen.add_argument(
        "--allow-repeat",
        action="store_true",
        help="kolejny przebieg tego samego protokołu, z pełnym limitem i ujawnieniem",
    )
    return parser


def _limits(args: argparse.Namespace) -> BudgetLimits:
    values = {name: getattr(args, name) for name, _ in _LIMIT_ARGUMENTS}
    missing = [f"--{k.replace('_', '-')}" for k, v in values.items() if v is None]
    if missing:
        raise ProtocolError(f"wymagane jawne limity: {', '.join(missing)}")
    try:
        return BudgetLimits.model_validate(values)
    except ValidationError as exc:
        raise ProtocolError(f"nieprawidłowe limity: {exc}") from exc


def _pricing(path: Path | None) -> Pricing | None:
    if path is None:
        return None
    try:
        return Pricing.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        raise ProtocolError(f"nieprawidłowy plik stawek {path}: {exc}") from exc


def _preview_settings(dataset: AnswerCacheDataset) -> Settings:
    """Nazwy modeli ze środowiska; podgląd nie łączy się z bazą."""
    url = os.environ.get("DATABASE_URL", "postgresql://preview.invalid/none")
    return measured_settings(dataset, Settings(database_url=url))


def _environment_settings(dataset: AnswerCacheDataset) -> Settings:
    try:
        loaded = get_settings()
    except ValidationError as exc:
        # Bez wartości ze środowiska w komunikacie.
        fields = ", ".join(str(error["loc"][0]) for error in exc.errors())
        raise ProtocolError(f"niepełna konfiguracja środowiska: {fields}") from None
    return measured_settings(dataset, loaded)


def _run_async[T](coroutine: Coroutine[Any, Any, T]) -> T:
    # psycopg async nie działa na ProactorEventLoop (domyślnym na Windows).
    if sys.platform == "win32":
        return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
    return asyncio.run(coroutine)


def _report_measured(artifact: MeasuredArtifact, output: Path) -> int:
    print(artifact.notice)
    print(artifact.corpus_notice)
    print(
        json.dumps(
            {
                "spend": artifact.spend.model_dump(mode="json"),
                "corpus_embedding_calls": artifact.corpus_embedding_calls,
                "completeness": artifact.completeness,
                "extra_usage": artifact.extra_usage,
                "estimate": artifact.estimate,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    for title, found in (
        ("Status inny niż oczekiwany (obserwacje)", artifact.status_mismatches),
        ("Problemy pomiaru", artifact.problems),
    ):
        if found:
            print(f"{title} ({len(found)}):")
            for line in found:
                print(f"  - {line}")
    print(f"Artefakt: {output}")
    return 1 if artifact.problems else 0


def _paid_command(args: argparse.Namespace, dataset: AnswerCacheDataset) -> int:
    stage = cast(Stage, args.command)
    if args.resume and not args.run_id:
        raise ProtocolError("--resume wymaga --run-id")
    run_id = args.run_id or f"{stage}-{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}"
    output = args.output_dir / f"{run_id}.json"
    if stage == "run" and not args.protocol.is_file():
        raise ProtocolError(f"brak zamrożonego protokołu: {args.protocol}")
    print(format_plan(dataset, stage, _preview_settings(dataset)))
    if stage != "run":
        print(
            "Limity podane przez operatora: "
            + ", ".join(
                f"{name}="
                + ("brak" if (value := getattr(args, name)) is None else str(value))
                for name, _ in _LIMIT_ARGUMENTS
            )
        )
    if stage != "run":
        problems = (
            pilot_split_problems(dataset)
            if stage == "pilot"
            else calibration_split_problems(dataset)
        )
        if problems:
            raise ProtocolError("; ".join(problems))
    if not args.confirm_paid:
        print(f"Brak --confirm-paid. {_NO_CALLS}", file=sys.stderr)
        return 2
    limits = None if stage == "run" else _limits(args)
    pricing = _pricing(args.pricing) if stage == "pilot" else None
    settings = _environment_settings(dataset)
    provider = database_provider(dataset, settings)
    backends = real_backends(settings)

    async def execute() -> MeasuredArtifact:
        if limits is None:
            return await run_frozen(
                protocol_path=args.protocol,
                dataset=dataset,
                settings=settings,
                provider=provider,
                backends=backends,
                output=output,
                run_id=run_id,
                resume=args.resume,
                allow_repeat=args.allow_repeat,
            )
        config = effective_config(settings, await provider.environment())
        return await run_measured(
            stage=stage,
            dataset=dataset,
            settings=settings,
            config=config,
            provider=provider,
            backends=backends,
            limits=limits,
            output=output,
            run_id=run_id,
            threshold=PILOT_PROVISIONAL_THRESHOLD if stage == "pilot" else None,
            approximate_hits=stage == "pilot",
            resume=args.resume,
            pricing=pricing,
        )

    try:
        artifact = _run_async(execute())
    except BudgetExhaustedError as exc:
        print(f"Zatrzymano na limicie: {exc}. Artefakt: {output}", file=sys.stderr)
        return 1
    return _report_measured(artifact, output)


def _calibrate_command(args: argparse.Namespace, dataset: AnswerCacheDataset) -> int:
    result = calibration_from_artifact(args.collect, dataset)
    if args.output.exists():
        raise ProtocolError(f"artefakt już istnieje: {args.output}")
    _write(args.output, result.model_dump(mode="json"))
    print(result.rule)
    print("próg | bezpieczne | błędne | niejasne | dokładne")
    for row in result.table:
        print(
            f"{row.threshold:.2f} | {row.safe_hits} | {row.confirmed_false_hits}"
            f" | {row.unclear_hits} | {row.exact_hits}"
        )
    if result.threshold is None:
        print(
            "Żaden próg nie spełnia warunku: trafienia przybliżone wyłączone, brak"
            " podstaw do rekomendacji wariantu semantycznego."
        )
    else:
        print(f"Wybrany próg: {result.threshold:.2f}")
    print(f"Wynik: {args.output}")
    return 0


def _freeze_command(args: argparse.Namespace, dataset: AnswerCacheDataset) -> int:
    limits = _limits(args)
    if not args.approve_limits:
        print(
            "Brak --approve-limits: protokół wymaga limitu zatwierdzonego przez"
            " operatora.",
            file=sys.stderr,
        )
        return 2
    if args.output.exists():
        raise ProtocolError("Protokół już istnieje; nie można go nadpisać")
    # Przed utworzeniem bazy: czytelny błąd, gdy podział dev lub artefakt nie pasuje.
    calibration_from_artifact(args.collect, dataset)
    settings = _environment_settings(dataset)
    provider = database_provider(dataset, settings)
    config = effective_config(settings, _run_async(provider.environment()))
    protocol = freeze_protocol(
        dataset=dataset,
        config=config,
        pilot_path=args.pilot,
        collect_path=args.collect,
        output=args.output,
        limits=limits,
        pricing=_pricing(args.pricing),
    )
    print(json.dumps(protocol["estimate"], ensure_ascii=False, indent=2))
    if not protocol["limits_cover_call_upper_bound"]:
        print(
            "Uwaga: limity są niższe niż górne liczby wywołań; przebieg może"
            " zatrzymać się niekompletny."
        )
    print(f"Protokół {protocol['protocol_sha256']}: {args.output}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Konsola Windows bywa w cp1250, a dowody zawierają inne znaki.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")
    try:
        dataset = load_dataset(args.manifest)
        if args.command == "validate":
            if args.techqa_dir is not None:
                verify_against_techqa(dataset, args.techqa_dir)
            if args.review or args.review_set:
                subsets = {
                    "pilot": pilot_scenarios,
                    "calibration": calibration_scenarios,
                    "test": frozen_test_scenarios,
                }
                print(
                    format_review(
                        dataset,
                        None
                        if args.review_set is None
                        else subsets[args.review_set](dataset),
                    )
                )
            requests = sum(len(s.steps) for s in dataset.scenarios)
            print(
                f"Manifest poprawny: {len(dataset.scenarios)} scenariuszy,"
                f" {requests} żądań, sha256 {dataset.sha256()}."
                + (
                    " Wycinki zgodne z lokalnymi danymi TechQA."
                    if args.techqa_dir is not None
                    else " Nie porównano z lokalnymi danymi TechQA (--techqa-dir)."
                )
            )
            return 0
        if args.command == "plan":
            print(format_plan(dataset, args.stage, _preview_settings(dataset)))
            print(_NO_CALLS)
            return 0
        if args.command in ("pilot", "collect", "run"):
            return _paid_command(args, dataset)
        if args.command == "calibrate":
            return _calibrate_command(args, dataset)
        if args.command == "freeze":
            return _freeze_command(args, dataset)
        run_id = args.run_id or f"smoke-{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}"
        output = args.output_dir / f"{run_id}.json"
        artifact = asyncio.run(
            run_smoke(dataset=dataset, output=output, run_id=run_id, split=args.split)
        )
    except (
        DatasetError,
        ProtocolError,
        CorpusError,
        ModelNotConfiguredError,
        EmbeddingUnavailableError,
    ) as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
        return 1
    print(summarize(artifact))
    print(f"Artefakt: {output}")
    return 1 if artifact.problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
