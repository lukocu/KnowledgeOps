"""CLI eksperymentu cache odpowiedzi (S-14).

`validate` sprawdza manifest scenariuszy, a `smoke` odtwarza go we wszystkich
trzech ramionach na stubach: bez bazy, bez sieci i bez płatnych wywołań.
Wyniki smoke sprawdzają działanie narzędzia i nie są wynikami ewaluacji.
`pilot` i `run` wymagają protokołu z fazy 2.
"""

import argparse
import asyncio
import hashlib
import itertools
import math
import re
import sys
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, ConfigDict

from app.answering.graph import build_answer_graph
from app.answering.schemas import (
    ClaimVerdict,
    ConflictCheckOutput,
    DraftClaim,
    DraftOutput,
    VerifyOutput,
)
from app.db import AsyncPool
from app.evals.answer_cache import (
    ARMS,
    ActiveChunk,
    Arm,
    CacheArm,
    CacheRequest,
    ContextVersion,
    CorpusState,
    ServedRequest,
    SourceVersion,
    digest,
    read_context_version,
    text_sha256,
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
from app.evals.dataset import DatasetError
from app.evals.reranking_runner import _write
from app.retrieval import EmbedQueryFn
from app.settings import Settings

DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[3] / "data/evals/answer-cache"
# Próg tylko dla stubowego embeddera; właściwy próg skalibruje faza 2 na dev.
SMOKE_STUB_THRESHOLD = 0.6
SMOKE_NOTICE = (
    "Przebieg na stubach (model, embedder, retrieval z fixture). Sprawdza działanie"
    " narzędzia; czasy, trafienia i odpowiedzi nie są wynikami ewaluacji."
)
_PERMUTATIONS: tuple[tuple[Arm, ...], ...] = tuple(itertools.permutations(ARMS))
# Kategorie, w których każde trafienie narusza izolację stanu albo sesji.
_ISOLATION_CATEGORIES = frozenset({"source_change", "index_change", "session_change"})
_STUB_DIMENSIONS = 256


class ProtocolUnavailableError(RuntimeError):
    """Tryb wymaga zamrożonego protokołu, którego moduł powstaje w fazie 2."""


# --- kontrolowane środowisko --------------------------------------------------


class _Cursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    async def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows


class RetrievalState(BaseModel):
    """Stan, który fixture faktycznie podała ostatniemu wyszukiwaniu."""

    model_config = ConfigDict(frozen=True)

    revision_id: str
    index_version: str
    chunk_sha256: dict[str, str]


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
        self.last_retrieval: RetrievalState | None = None
        self._last_texts: list[str] = []

    def apply_revision(self, revision_id: str) -> None:
        self._revision = self._scenario.revision(revision_id)

    def reset_trace(self) -> None:
        self.last_retrieval = None
        self._last_texts = []

    @property
    def last_texts(self) -> list[str]:
        return list(self._last_texts)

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
        self.last_retrieval = RetrievalState(
            revision_id=self._revision.revision_id,
            index_version=self._revision.index_version,
            chunk_sha256={chunk_id: text_sha256(p.text) for chunk_id, p in chunks},
        )
        self._last_texts = [p.text for _, p in chunks]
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

    corpus: FixtureCorpus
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


# --- przebieg -----------------------------------------------------------------


def arm_order(scenario_index: int) -> tuple[Arm, ...]:
    """Kolejność ramion ustalona z góry: kolejne permutacje dla scenariuszy."""
    return _PERMUTATIONS[scenario_index % len(_PERMUTATIONS)]


class Observation(BaseModel):
    """Kontrola poza zegarem, po zakończeniu żądania."""

    model_config = ConfigDict(frozen=True)

    context_version: ContextVersion | None
    context_key: str | None
    retrieval_state: RetrievalState | None
    # Czy świeży retrieval dostał wszystkie oczekiwane cytaty; `None` przy
    # trafieniu i oczekiwanej odmowie.
    fresh_evidence_reachable: bool | None


class MeasurementRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    row_id: str
    arm: Arm
    arm_position: int
    scenario_id: str
    split: Literal["dev", "test"]
    order: int
    revision_id: str
    request: ServedRequest
    observation: Observation


class PlannedScenario(BaseModel):
    model_config = ConfigDict(frozen=True)

    scenario_id: str
    arm_order: list[Arm]
    request_ids: list[str]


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
    """Modele i embedder przebiegu; w fazie 1 istnieją tylko stuby."""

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
    cache = CacheArm(
        arm=arm,
        graph=build_answer_graph(
            chat_model=backends.chat_model(corpus),
            pool=cast(AsyncPool, corpus),
            settings=settings,
        ),
        view=corpus,
        settings=settings,
        embed_fn=backends.embed_fn if arm == "semantic" else None,
        threshold=threshold if arm == "semantic" else None,
    )
    for step in scenario.steps:
        # Zmiana stanu kończy się przed żądaniem i przed startem zegara.
        corpus.apply_revision(step.revision_id)
        corpus.reset_trace()
        request = CacheRequest(
            request_id=step.step_id,
            question=step.question,
            session_id=step.session_id,
            language=step.language,
            response_context=step.response_context,
        )
        served = await cache.serve(request)
        retrieval_state = corpus.last_retrieval
        observed = await read_context_version(corpus, request, settings)
        yield MeasurementRow(
            run_id=run_id,
            row_id=f"{run_id}/{arm}/{step.step_id}",
            arm=arm,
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
                fresh_evidence_reachable=(
                    _evidence_reachable(step, corpus.last_texts)
                    if served.answer_source == "fresh"
                    else None
                ),
            ),
        )


def check_artifact(artifact: RunArtifact, dataset: AnswerCacheDataset) -> list[str]:
    """Kompletność i niezmienniki izolacji; etykiety są czytane dopiero tutaj."""
    problems: list[str] = []
    steps = {t.step_id: t for s in dataset.scenarios for t in s.steps}
    rows = {(row.arm, row.request.request_id): row for row in artifact.rows}
    if len(rows) != len(artifact.rows):
        problems.append("zduplikowane wiersze pomiaru")
    for planned in artifact.plan:
        for arm in ARMS:
            done = [
                row.request.request_id
                for row in artifact.rows
                if row.arm == arm and row.scenario_id == planned.scenario_id
            ]
            if done != planned.request_ids:
                problems.append(
                    f"{planned.scenario_id}/{arm}: żądania różnią się od planu"
                )
    for row in artifact.rows:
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
        elif served.status != step.expected.outcome:
            problems.append(
                f"{where}: status {served.status}, oczekiwany {step.expected.outcome}"
            )
        if served.arm == "no_cache" and served.decision != "bypass":
            problems.append(f"{where}: ramię bez cache nie wykonało świeżego RAG")
        if served.answer_source == "fresh":
            if observed.retrieval_state is None:
                problems.append(f"{where}: brak stanu użytego przez retrieval")
            elif observed.retrieval_state.revision_id != row.revision_id:
                problems.append(f"{where}: retrieval użył innej rewizji")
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


# --- CLI ----------------------------------------------------------------------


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
    smoke = add("smoke", "trzy ramiona na stubach, bez płatnych wywołań")
    smoke.add_argument("--split", choices=("dev", "test", "all"), default="all")
    smoke.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    smoke.add_argument("--run-id", help="domyślnie smoke-<czas UTC>")
    add("pilot", "pilotaż dev (wymaga protokołu z fazy 2; jeszcze niedostępny)")
    frozen = add(
        "run", "przebieg z zamrożonym protokołem (faza 2; jeszcze niedostępny)"
    )
    frozen.add_argument("--protocol", type=Path, required=True)
    return parser


def _require_protocol_module(mode: str) -> None:
    raise ProtocolUnavailableError(
        f"Tryb {mode} wymaga kontroli budżetu i protokołu z fazy 2"
        " (app.evals.answer_cache_protocol), którego jeszcze nie ma."
        " Nie wykonano żadnego wywołania modelu ani embeddingów."
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Konsola Windows bywa w cp1250, a dowody zawierają inne znaki.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")
    try:
        if args.command in ("pilot", "run"):
            _require_protocol_module(args.command)
        dataset = load_dataset(args.manifest)
        if args.command == "validate":
            if args.techqa_dir is not None:
                verify_against_techqa(dataset, args.techqa_dir)
            if args.review:
                print(format_review(dataset))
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
        run_id = args.run_id or f"smoke-{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}"
        output = args.output_dir / f"{run_id}.json"
        artifact = asyncio.run(
            run_smoke(dataset=dataset, output=output, run_id=run_id, split=args.split)
        )
    except ProtocolUnavailableError as exc:
        print(exc, file=sys.stderr)
        return 2
    except DatasetError as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
        return 1
    print(summarize(artifact))
    print(f"Artefakt: {output}")
    return 1 if artifact.problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
