"""Podział dev, budżet, kalibracja progu i zamrożony protokół eksperymentu S-14.

Moduł nie wywołuje usług. Etykiety ponownego użycia czyta tylko kalibracja;
ścieżka cache (`app.evals.answer_cache`) ich nie zna.
"""

import hashlib
import itertools
import json
import math
import os
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import Runnable, RunnableConfig, RunnableLambda
from langchain_core.runnables.config import merge_configs
from pydantic import BaseModel, ConfigDict, Field

from app.answering.model import JudgeModelInfo
from app.answering.prompts import prompt_versions
from app.answering.schemas import AnsweredResult
from app.embeddings import EmbeddingConfig
from app.evals.answer_cache import (
    ARMS,
    Arm,
    CacheEntry,
    ContextVersion,
    ServedRequest,
    digest,
    select_semantic_candidate,
    text_sha256,
)
from app.evals.answer_cache_dataset import (
    CATEGORIES,
    AnswerCacheDataset,
    Category,
    Scenario,
    Step,
)
from app.evals.judge import CitationJudgeResult, ReferenceJudgeResult
from app.evals.metrics import TokenUsage
from app.evals.prompts import prompt_versions as judge_prompt_versions
from app.evals.reranking_runner import _write
from app.evals.runner import extract_token_usage
from app.retrieval import DEFAULT_RETRIEVAL_PARAMS
from app.settings import Settings

# --- ustalenia podjęte przed odczytem wyników ---------------------------------

# Podział dev ustalony z góry, przed jakimkolwiek wynikiem: każdy scenariusz dev
# należy do dokładnie jednej listy, a listy nie dzielą grup dokumentów. Pilotaż
# to podpróbka pokrywająca każdą kategorię; kalibracja ma osobne scenariusze.
PILOT_SCENARIO_IDS: tuple[str, ...] = (
    "dev-db2-prefetchers",
    "dev-was-verbose-gc",
    "dev-datapower-kex",
    "dev-odm-source-change",
    "dev-qradar-index-change",
)
CALIBRATION_SCENARIO_IDS: tuple[str, ...] = (
    "dev-cal-was-java-sdk",
    "dev-cal-vmm-clear-cache",
    "dev-cal-itm-platforms",
    "dev-cal-itm-limits",
    "dev-cal-bpm-refresh-pack",
    "dev-cal-db2-runstats",
)
# Pilotaż poprzedza kalibrację: próg tymczasowy uruchamia ścieżkę semantyczną
# (embedding i wyszukiwanie), ale nie jest wynikiem kalibracji.
PILOT_PROVISIONAL_THRESHOLD = 0.9
THRESHOLD_GRID: tuple[float, ...] = tuple(round(0.70 + i / 100, 2) for i in range(30))
# Górne liczby wywołań jednego żądania: draft, verify, detect_conflict; dwie oceny.
MAX_CHAT_CALLS_PER_REQUEST = 3
MAX_JUDGE_CALLS_PER_ROW = 2

# --- kryteria raportu (zamrażane od protokołu w wersji 2) ----------------------

BLIND_SEED = "answer-cache-s14-blind-v1"
BLIND_SAMPLE_SIZE = 12
# Udział dokładnych powtórzeń wśród powtórzeń; reszta to parafrazy. Założenie.
PRIMARY_EXACT_MIX = 0.5
EXACT_MIXES: tuple[float, ...] = (1.0, PRIMARY_EXACT_MIX, 0.0)
REPEAT_SHARES: tuple[float, ...] = (0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0)
BOOTSTRAP_SAMPLES = 2000
BOOTSTRAP_SEED = 14
INTERVAL_Z = 1.959964
REPORT_CRITERIA: dict[str, Any] = {
    "blind_seed": BLIND_SEED,
    "blind_sample_size": BLIND_SAMPLE_SIZE,
    "primary_exact_mix": PRIMARY_EXACT_MIX,
    "exact_mixes": list(EXACT_MIXES),
    "repeat_shares": list(REPEAT_SHARES),
    "bootstrap_samples": BOOTSTRAP_SAMPLES,
    "bootstrap_seed": BOOTSTRAP_SEED,
    "interval_z": INTERVAL_Z,
    "benefit_uses": "point_estimate",
    "negative_miss_overhead": "clipped_to_zero",
    "break_even_step": 0.01,
    "pair_with_one_operator_reviewed_side_and_differing_outcomes": "incomplete",
}

DECISION: dict[str, Any] = {
    "complete_paired_run_required": True,
    "confirmed_false_semantic_hits_allowed": 0,
    "semantic_blocked_by": [
        "confirmed_hit_not_matching_new_question",
        "invalid_citation",
        "context_violation",
    ],
    "confirmed_false_exact_hits_allowed": 0,
    "exact_requires": [
        "zero_confirmed_false_hits",
        "invariants_kept",
        "no_unresolved_hits",
        "demonstrated_benefit",
    ],
    "critical_isolation_violation": "exclude_variant",
    "unresolved_case": "separate_category_and_no_positive_recommendation",
    "benefit": (
        "expected time or cost below no_cache; break-even is the smallest repeat"
        " share, including miss overhead and warm-up, reported separately for time"
        " and cost"
    ),
    "approximate_hits_disabled": "no_basis_to_recommend_semantic",
    "insufficient_evidence": "keep_rag_without_cache",
}
CLASSIFICATION_RULE = (
    "safe: etykieta dozwala ponowne użycie, a źródłem jest wskazane żądanie albo"
    " wcześniejsze z jego łańcucha dozwolonych użyć. confirmed_false: inny klucz"
    " kontekstu albo trudna para, zmiana źródła, indeksu lub sesji trafiona z"
    " żądania, z którym zestawia ją etykieta (relates_to i jego łańcuch). unclear:"
    " wszystko inne, czyli czego etykiety nie rozstrzygają. Próg jest dopuszczalny"
    " tylko bez confirmed_false i unclear."
)
_CONTRAST_CATEGORIES: frozenset[Category] = frozenset(
    {
        "hard_pair_version",
        "hard_pair_number",
        "hard_pair_product",
        "hard_pair_negation",
        "source_change",
        "index_change",
        "session_change",
    }
)
_PERMUTATIONS: tuple[tuple[Arm, ...], ...] = tuple(itertools.permutations(ARMS))
_CODE_FILES = (
    "evals/answer_cache.py",
    "evals/answer_cache_corpus.py",
    "evals/answer_cache_dataset.py",
    "evals/answer_cache_protocol.py",
    "evals/answer_cache_report.py",
    "evals/answer_cache_runner.py",
    "evals/judge.py",
    "evals/metrics.py",
    "evals/runner.py",
    "answering/graph.py",
    "answering/model.py",
    "answering/nodes.py",
    "answering/schemas.py",
    "retrieval.py",
    "embeddings.py",
    "embeddings_index.py",
    "techqa/search.py",
)
_PROTOCOL_VERSION = 2

Stage = Literal["pilot", "collect", "run"]


class ProtocolError(ValueError):
    """Protokół, artefakt albo podział dev nie spełnia warunków."""


class BudgetExhaustedError(RuntimeError):
    """Kolejne wywołanie przekroczyłoby zatwierdzony limit."""


# --- artefakty pomiaru --------------------------------------------------------


class RetrievalState(BaseModel):
    """Fragmenty, które retrieval faktycznie podał grafowi, i stan tej chwili."""

    model_config = ConfigDict(frozen=True)

    revision_id: str
    index_version: str
    chunk_sha256: dict[str, str]


class Observation(BaseModel):
    """Kontrola poza zegarem, po zakończeniu żądania."""

    model_config = ConfigDict(frozen=True)

    context_version: ContextVersion | None
    context_key: str | None
    retrieval_state: RetrievalState | None
    # Czy świeży retrieval dostał wszystkie oczekiwane cytaty; `None` przy
    # trafieniu i oczekiwanej odmowie.
    fresh_evidence_reachable: bool | None


class JudgeRecord(BaseModel):
    """Ocena jednej odpowiedzi: koszt eksperymentu, poza zegarem żądania."""

    model_config = ConfigDict(frozen=True)

    citations: CitationJudgeResult
    reference: ReferenceJudgeResult | None
    calls: int
    tokens: TokenUsage | None
    duration_ms: float
    metadata_complete: bool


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
    judge: JudgeRecord | None = None
    # Tylko zbieranie do kalibracji: wektor pytania do odtworzenia siatki progów.
    question_embedding: list[float] | None = None


class PlannedScenario(BaseModel):
    model_config = ConfigDict(frozen=True)

    scenario_id: str
    arm_order: list[Arm]
    request_ids: list[str]


# --- budżet -------------------------------------------------------------------


class BudgetLimits(BaseModel):
    """Jawne ograniczenie użycia zatwierdzone przed startem.

    Wiarygodnej górnej granicy tokenów jednego wywołania nie ma (model nie ma
    limitu wyjścia, a klient embeddingów nie zwraca tokenów), więc limity wywołań
    są twarde, a przed każdym wywołaniem modelu musi zostać co najmniej
    `token_reserve_per_call` tokenów. Przed żądaniem musi też zostać zapas na
    wszystkie jego możliwe wywołania, więc przebieg może zatrzymać się przed
    wyczerpaniem limitu. Pojedyncze wywołanie większe niż rezerwa może
    przekroczyć limit tokenów o nadwyżkę; jest to raportowane.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_chat_calls: int = Field(ge=1)
    max_judge_calls: int = Field(ge=0)
    max_embedding_calls: int = Field(ge=0)
    max_tokens: int = Field(ge=1)
    token_reserve_per_call: int = Field(ge=1)


class Spend(BaseModel):
    chat_calls: int = 0
    judge_calls: int = 0
    embedding_calls: int = 0
    embedding_input_chars: int = 0
    # Tokeny obciążające limit; wywołanie bez metadanych obciąża całą rezerwą.
    tokens: int = 0
    reported_tokens: int = 0
    unmetered_calls: int = 0
    over_reservation_calls: int = 0
    max_call_tokens: int = 0


class Hold(BaseModel):
    """Rezerwa zapisana przed żądaniem; po przerwaniu obciąża budżet."""

    model_config = ConfigDict(frozen=True)

    chat_calls: int = 0
    judge_calls: int = 0
    embedding_calls: int = 0
    tokens: int = 0


CallKind = Literal["chat", "judge"]


class BudgetLedger:
    """Liczniki w pamięci; zapis na dysk robi przebieg poza zegarem żądania."""

    def __init__(
        self,
        limits: BudgetLimits,
        spend: Spend | None = None,
        pending: Hold | None = None,
    ) -> None:
        self.limits = limits
        self.spend = Spend() if spend is None else spend.model_copy()
        self.pending: Hold | None = None
        self.recovered: Hold | None = pending
        self.refused: str | None = None
        if pending is not None:
            # Nie wiadomo, które wywołania doszły do usługi: liczymy wszystkie.
            self.spend.chat_calls += pending.chat_calls
            self.spend.judge_calls += pending.judge_calls
            self.spend.embedding_calls += pending.embedding_calls
            self.spend.tokens += pending.tokens

    def _refuse(self, reason: str) -> None:
        self.refused = reason
        raise BudgetExhaustedError(reason)

    def authorize(self, kind: CallKind) -> None:
        """Przed każdym płatnym wywołaniem modelu."""
        used = self.spend.chat_calls if kind == "chat" else self.spend.judge_calls
        allowed = (
            self.limits.max_chat_calls
            if kind == "chat"
            else self.limits.max_judge_calls
        )
        if used + 1 > allowed:
            self._refuse(f"limit wywołań {kind}: {allowed}")
        if self.spend.tokens + self.limits.token_reserve_per_call > (
            self.limits.max_tokens
        ):
            self._refuse(
                f"limit tokenów {self.limits.max_tokens}: zużyto {self.spend.tokens},"
                f" a rezerwa na wywołanie to {self.limits.token_reserve_per_call}"
            )
        if kind == "chat":
            self.spend.chat_calls += 1
        else:
            self.spend.judge_calls += 1

    def settle(self, usage: TokenUsage | None) -> None:
        reserve = self.limits.token_reserve_per_call
        if usage is None:
            self.spend.unmetered_calls += 1
            self.spend.tokens += reserve
            return
        self.spend.tokens += usage.total_tokens
        self.spend.reported_tokens += usage.total_tokens
        self.spend.max_call_tokens = max(self.spend.max_call_tokens, usage.total_tokens)
        if usage.total_tokens > reserve:
            self.spend.over_reservation_calls += 1

    def require_embeddings(self, calls: int) -> None:
        if self.spend.embedding_calls + calls > self.limits.max_embedding_calls:
            self._refuse(
                f"limit wywołań embeddingów: {self.limits.max_embedding_calls}"
            )

    def add_embeddings(self, calls: int, input_chars: int = 0) -> None:
        self.spend.embedding_calls += calls
        self.spend.embedding_input_chars += input_chars

    def charge_corpus_embeddings(self, calls: int, input_chars: int) -> None:
        self.require_embeddings(calls)
        self.add_embeddings(calls, input_chars)

    def hold(
        self, *, chat_calls: int = 0, judge_calls: int = 0, embedding_calls: int = 0
    ) -> None:
        # Zapas na całe żądanie: bez opłacania szkicu, którego nie da się
        # zweryfikować.
        for kind, wanted, used, allowed in (
            ("chat", chat_calls, self.spend.chat_calls, self.limits.max_chat_calls),
            (
                "judge",
                judge_calls,
                self.spend.judge_calls,
                self.limits.max_judge_calls,
            ),
        ):
            if wanted and used + wanted > allowed:
                self._refuse(
                    f"limit wywołań {kind}: {allowed}; zużyto {used}, a żądanie"
                    f" może potrzebować {wanted}"
                )
        reserve = (chat_calls + judge_calls) * self.limits.token_reserve_per_call
        if reserve and self.spend.tokens + reserve > self.limits.max_tokens:
            self._refuse(
                f"limit tokenów {self.limits.max_tokens}: zużyto {self.spend.tokens},"
                f" a rezerwa na żądanie to {reserve}"
            )
        if embedding_calls:
            self.require_embeddings(embedding_calls)
        self.pending = Hold(
            chat_calls=chat_calls,
            judge_calls=judge_calls,
            embedding_calls=embedding_calls,
            tokens=(chat_calls + judge_calls) * self.limits.token_reserve_per_call,
        )

    def release(self) -> None:
        self.pending = None


class RunRegistry:
    """Przebiegi jednego protokołu zapisane obok jego pliku.

    Limit z protokołu dotyczy jednego przebiegu. Kolejny przebieg tego samego
    protokołu wymaga jawnego `allow_repeat`, a wcześniejsze przebiegi i ich
    zużycie trafiają do artefaktu. Rejestr nie chroni przed skopiowaniem
    protokołu w inne miejsce ani przed usunięciem pliku rejestru.
    """

    def __init__(
        self,
        protocol_path: Path,
        protocol_sha256: str,
        *,
        run_id: str,
        output: Path,
        resume: bool = False,
        allow_repeat: bool = False,
    ) -> None:
        self.path = protocol_path.with_name(protocol_path.name + ".runs.json")
        self._sha256 = protocol_sha256
        self._run_id = run_id
        self._output = str(output.resolve())
        self._resume = resume
        self._allow_repeat = allow_repeat
        self._index: int | None = None

    def _read(self) -> dict[str, list[dict[str, Any]]]:
        if not self.path.exists():
            return {}
        try:
            found = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProtocolError(f"nieczytelny rejestr przebiegów: {self.path}") from exc
        if not isinstance(found, dict):
            raise ProtocolError(f"nieprawidłowy rejestr przebiegów: {self.path}")
        return found

    def record(self, spend: Spend, *, finished: bool) -> list[str]:
        """Zapisuje stan przebiegu i zwraca opisy pozostałych przebiegów.

        Pierwsze wywołanie odmawia niedozwolonego powtórzenia, więc musi
        nastąpić przed płatnym wywołaniem.
        """
        lock = self.path.with_name(self.path.name + ".lock")
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError as exc:
            raise ProtocolError(
                f"rejestr przebiegów jest używany: {lock} (po przerwanym procesie"
                " usuń ten plik)"
            ) from exc
        try:
            data = self._read()
            runs = data.setdefault(self._sha256, [])
            index = self._index
            if index is None:
                if self._resume:
                    index = next(
                        (
                            i
                            for i, run in enumerate(runs)
                            if (run["run_id"], run["output"])
                            == (self._run_id, self._output)
                        ),
                        None,
                    )
                if index is None:
                    if runs and not self._allow_repeat:
                        listed = ", ".join(self._describe(run) for run in runs)
                        raise ProtocolError(
                            f"protokół ma już przebiegi: {listed}. Powtórzenie"
                            " wymaga --allow-repeat i zostanie ujawnione w raporcie."
                        )
                    runs.append({})
                    index = len(runs) - 1
            runs[index] = {
                "run_id": self._run_id,
                "output": self._output,
                "finished": finished,
                "spend": spend.model_dump(mode="json"),
                "updated_at": datetime.now(UTC).isoformat(),
            }
            _write(self.path, data)
            self._index = index
            return [self._describe(r) for i, r in enumerate(runs) if i != index]
        finally:
            lock.unlink(missing_ok=True)

    @staticmethod
    def _describe(run: Mapping[str, Any]) -> str:
        spend = run["spend"]
        return (
            f"{run['run_id']} ({'ukończony' if run['finished'] else 'nieukończony'};"
            f" wywołania modelu {spend['chat_calls']}, sędziego"
            f" {spend['judge_calls']}, embeddingów {spend['embedding_calls']},"
            f" tokeny {spend['tokens']})"
        )


class BudgetedChatModel(BaseChatModel):
    """Pyta budżet przed każdym wywołaniem i rozlicza zgłoszone tokeny."""

    inner: BaseChatModel
    ledger: Any
    kind: CallKind

    @property
    def _llm_type(self) -> str:
        return "answer-cache-budgeted"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise AssertionError("eksperyment używa tylko with_structured_output")

    def with_structured_output(
        self, schema: Any, *, strict: bool | None = None, **kwargs: Any
    ) -> Runnable[LanguageModelInput, Any]:
        runnable = self.inner.with_structured_output(schema, strict=strict, **kwargs)

        async def call(value: LanguageModelInput, config: RunnableConfig) -> Any:
            self.ledger.authorize(self.kind)
            handler = UsageMetadataCallbackHandler()
            try:
                return await runnable.ainvoke(
                    value, merge_configs(config, {"callbacks": [handler]})
                )
            finally:
                self.ledger.settle(extract_token_usage(handler))

        return RunnableLambda(call)


# --- podział dev --------------------------------------------------------------


def pilot_scenarios(dataset: AnswerCacheDataset) -> list[Scenario]:
    return [s for s in dataset.scenarios if s.scenario_id in PILOT_SCENARIO_IDS]


def calibration_scenarios(dataset: AnswerCacheDataset) -> list[Scenario]:
    return [s for s in dataset.scenarios if s.scenario_id in CALIBRATION_SCENARIO_IDS]


def frozen_test_scenarios(dataset: AnswerCacheDataset) -> list[Scenario]:
    return [s for s in dataset.scenarios if s.split == "test"]


def pilot_split_problems(dataset: AnswerCacheDataset) -> list[str]:
    found = {s.scenario_id: s for s in pilot_scenarios(dataset)}
    problems = [
        f"brak scenariusza pilotażu w splicie dev: {scenario_id}"
        for scenario_id in PILOT_SCENARIO_IDS
        if scenario_id not in found or found[scenario_id].split != "dev"
    ]
    present = {t.category for s in found.values() for t in s.steps}
    missing = [c for c in CATEGORIES if c not in present]
    if missing:
        problems.append(f"pilotaż nie pokrywa kategorii: {', '.join(missing)}")
    return problems


def calibration_split_problems(dataset: AnswerCacheDataset) -> list[str]:
    """Rozłączny od pilotażu dev, który może potwierdzić i odrzucić próg."""
    scenarios = calibration_scenarios(dataset)
    found = {s.scenario_id: s for s in scenarios}
    problems = [
        f"brak scenariusza kalibracji w splicie dev: {scenario_id}"
        for scenario_id in CALIBRATION_SCENARIO_IDS
        if scenario_id not in found or found[scenario_id].split != "dev"
    ]
    shared_ids = sorted(set(PILOT_SCENARIO_IDS) & set(CALIBRATION_SCENARIO_IDS))
    if shared_ids:
        problems.append(f"scenariusze w pilotażu i kalibracji: {', '.join(shared_ids)}")
    shared_groups = sorted(
        {s.group_id for s in pilot_scenarios(dataset)} & {s.group_id for s in scenarios}
    )
    if shared_groups:
        problems.append(
            f"pilotaż i kalibracja dzielą grupy: {', '.join(shared_groups)}"
        )
    unassigned = sorted(
        s.scenario_id
        for s in dataset.scenarios
        if s.split == "dev"
        and s.scenario_id not in {*PILOT_SCENARIO_IDS, *CALIBRATION_SCENARIO_IDS}
    )
    if unassigned:
        problems.append(
            "scenariusze dev bez przypisania do pilotażu ani kalibracji: "
            + ", ".join(unassigned)
        )
    steps = [t for s in scenarios for t in s.steps]
    if not any(t.category == "paraphrase" and t.reuse.allowed for t in steps):
        problems.append("kalibracja nie ma parafrazy z dozwolonym ponownym użyciem")
    if not any(t.category.startswith("hard_pair_") for t in steps):
        problems.append("kalibracja nie ma żadnej trudnej pary")
    return problems


def scenarios_sha256(dataset: AnswerCacheDataset, scenarios: Sequence[Scenario]) -> str:
    """Hash scenariuszy razem z treścią ich fragmentów."""
    return digest(
        [
            {
                "scenario": scenario.model_dump(mode="json"),
                "passages": [
                    passage.model_dump(mode="json")
                    for revision in scenario.revisions
                    for passage in dataset.revision_passages(revision)
                ],
            }
            for scenario in scenarios
        ]
    )


def source_versions(
    dataset: AnswerCacheDataset, scenarios: Sequence[Scenario]
) -> dict[str, dict[str, Any]]:
    return {
        f"{scenario.scenario_id}/{revision.revision_id}": {
            "index_version": revision.index_version,
            "chunks": {
                dataset.chunk_id(p): text_sha256(p.text)
                for p in dataset.revision_passages(revision)
            },
        }
        for scenario in scenarios
        for revision in scenario.revisions
    }


def arm_order(scenario_index: int) -> tuple[Arm, ...]:
    """Kolejność ramion ustalona z góry: kolejne permutacje dla scenariuszy."""
    return _PERMUTATIONS[scenario_index % len(_PERMUTATIONS)]


def stage_scenarios(dataset: AnswerCacheDataset, stage: Stage) -> list[Scenario]:
    if stage == "pilot":
        return pilot_scenarios(dataset)
    if stage == "collect":
        return calibration_scenarios(dataset)
    return frozen_test_scenarios(dataset)


def stage_plan(dataset: AnswerCacheDataset, stage: Stage) -> list[PlannedScenario]:
    """Zbieranie do kalibracji wykonuje każde żądanie raz, od pustego cache."""
    return [
        PlannedScenario(
            scenario_id=scenario.scenario_id,
            arm_order=["exact"] if stage == "collect" else list(arm_order(index)),
            request_ids=[step.step_id for step in scenario.steps],
        )
        for index, scenario in enumerate(stage_scenarios(dataset, stage))
    ]


def usage_upper_bound(
    dataset: AnswerCacheDataset,
    stage: Stage,
    *,
    uses_vectors: bool,
    approximate_hits: bool = True,
) -> dict[str, int]:
    """Górna liczba wywołań przebiegu bez wznowień."""
    plan = stage_plan(dataset, stage)
    requests = sum(len(p.request_ids) for p in plan)
    rows = sum(len(p.request_ids) * len(p.arm_order) for p in plan)
    if stage == "collect":
        question_embeddings = requests
    else:
        question_embeddings = requests if approximate_hits else 0
    corpus_embeddings = (
        len(
            {
                passage_id
                for s in stage_scenarios(dataset, stage)
                for r in s.revisions
                for passage_id in r.passage_ids
            }
        )
        if uses_vectors
        else 0
    )
    return {
        "requests": requests,
        "rows": rows,
        "chat_calls": rows * MAX_CHAT_CALLS_PER_REQUEST,
        "judge_calls": 0 if stage == "collect" else rows * MAX_JUDGE_CALLS_PER_ROW,
        "embedding_calls": (rows if uses_vectors else 0)
        + question_embeddings
        + corpus_embeddings,
    }


# --- konfiguracja -------------------------------------------------------------


def _public_url(url: str | None) -> str | None:
    """Adres bez danych logowania i parametrów."""
    if not url:
        return None
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def judge_model_info(settings: Settings) -> JudgeModelInfo:
    """Te same reguły co `make_judge_model`, bez tworzenia klienta i bez klucza."""
    return JudgeModelInfo(
        model=settings.eval_judge_model or settings.chat_model,
        reasoning_effort=(
            settings.eval_judge_reasoning_effort or settings.chat_reasoning_effort
        ),
        is_fallback_to_chat_model=not settings.eval_judge_model,
    )


def code_sha256() -> dict[str, str]:
    root = Path(__file__).resolve().parents[1]
    return {
        name: hashlib.sha256(
            (root / name).read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for name in _CODE_FILES
    }


def effective_config(
    settings: Settings, environment: Mapping[str, Any]
) -> dict[str, Any]:
    """Wszystko, co wpływa na odpowiedzi i pomiar; bez sekretów."""
    uses_vectors = settings.retrieval_method != "bm25"
    judge = judge_model_info(settings)
    return {
        "retrieval": {
            "method": settings.retrieval_method,
            "k": settings.answer_k,
            "chunk_set_id": settings.effective_chunk_set_id(),
            "include_synthetic": settings.include_synthetic,
            "params": DEFAULT_RETRIEVAL_PARAMS.model_dump(mode="json"),
            "embedding": EmbeddingConfig.from_settings(settings).model_dump(
                mode="json"
            ),
            "retrieval_uses_vectors": uses_vectors,
            "rerank": None,
        },
        "models": {
            "chat_model": settings.chat_model,
            "chat_reasoning_effort": settings.chat_reasoning_effort,
            "chat_base_url": _public_url(settings.openai_base_url),
            "chat_timeout_s": settings.chat_timeout_s,
            "answer_deadline_s": settings.answer_deadline_s,
            "embedding_timeout_s": settings.embedding_timeout_s,
            "judge_model": judge.model,
            "judge_reasoning_effort": judge.reasoning_effort,
            "judge_is_fallback_to_chat_model": judge.is_fallback_to_chat_model,
            "judge_base_url": _public_url(
                settings.eval_judge_base_url or settings.openai_base_url
            ),
            "judge_timeout_s": settings.eval_judge_timeout_s,
        },
        "prompts": {
            "answer": prompt_versions(),
            "judge": judge_prompt_versions(),
        },
        "code_sha256": code_sha256(),
        "environment": dict(environment),
    }


def config_differences(frozen: Any, current: Any, prefix: str = "") -> list[str]:
    if isinstance(frozen, dict) and isinstance(current, dict):
        return [
            found
            for key in sorted(set(frozen) | set(current))
            for found in config_differences(
                frozen.get(key), current.get(key), f"{prefix}.{key}" if prefix else key
            )
        ]
    return [] if frozen == current else [prefix]


# --- kalibracja ---------------------------------------------------------------

HitClass = Literal["safe", "confirmed_false", "unclear"]


class CalibrationRequest(BaseModel):
    """Świeże wykonanie jednego żądania, z którego odtwarza się decyzje."""

    model_config = ConfigDict(frozen=True)

    request_id: str
    scenario_id: str
    split: Literal["dev", "test"]
    context_key: str
    # Czy polityka cache zapisałaby tę odpowiedź.
    storable: bool
    answer: AnsweredResult | None
    embedding: list[float]


class CalibrationHit(BaseModel):
    model_config = ConfigDict(frozen=True)

    request_id: str
    source_request_id: str
    similarity: float
    verdict: HitClass
    reason: str


class ThresholdResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    threshold: float
    safe_hits: int
    confirmed_false_hits: int
    unclear_hits: int
    exact_hits: int
    hits: list[CalibrationHit]


class CalibrationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: Literal[1] = 1
    rule: str = CLASSIFICATION_RULE
    grid: list[float]
    scenario_ids: list[str]
    scenarios_sha256: str
    requests: int
    approximate_hits: bool
    threshold: float | None
    recommendation_basis: str | None
    table: list[ThresholdResult]


def _allowed_chain(step: Step, steps: Mapping[str, Step]) -> set[str]:
    """Wcześniejsze żądania, z których etykiety (także pośrednio) dozwalają użyć."""
    chain: set[str] = set()
    current = step
    while current.reuse.source_step_id and current.reuse.source_step_id not in chain:
        chain.add(current.reuse.source_step_id)
        current = steps[current.reuse.source_step_id]
    return chain


def classify_hit(
    step: Step,
    source_request_id: str,
    steps: Mapping[str, Step],
    *,
    same_context: bool,
) -> tuple[HitClass, str]:
    if not same_context:
        return "confirmed_false", "context_differs"
    if step.reuse.allowed:
        if source_request_id in _allowed_chain(step, steps):
            return "safe", "labelled_source"
        return "unclear", "source_outside_labelled_chain"
    if step.category in _CONTRAST_CATEGORIES and step.relates_to is not None:
        related = steps[step.relates_to]
        if source_request_id in {step.relates_to, *_allowed_chain(related, steps)}:
            return "confirmed_false", f"contrasted_pair:{step.category}"
    return "unclear", "labels_do_not_decide"


def replay_threshold(
    scenarios: Sequence[Scenario],
    requests: Mapping[str, CalibrationRequest],
    threshold: float,
) -> ThresholdResult:
    """Odtwarza stan cache ramienia semantycznego dla jednego progu.

    Trafienie niczego nie zapisuje, więc zawartość cache zależy od progu. Wybór
    kandydata korzysta z tej samej funkcji co ramię; w niezmienionym kluczu
    kontekstu cytaty zapisanej odpowiedzi pozostają weryfikowalne.
    """
    hits: list[CalibrationHit] = []
    exact_hits = 0
    for scenario in scenarios:
        steps = {step.step_id: step for step in scenario.steps}
        entries: dict[str, dict[str, CacheEntry]] = {}
        keys: dict[str, str] = {}
        for step in scenario.steps:
            request = requests[step.step_id]
            keys[step.step_id] = request.context_key
            stored = entries.setdefault(request.context_key, {})
            if step.question in stored:
                exact_hits += 1
                continue
            candidates = list(stored.values())
            if candidates:
                chosen = select_semantic_candidate(
                    step.question, tuple(request.embedding), candidates, threshold
                )
                if chosen.reason == "semantic_match":
                    source = chosen.entry.source_request_id
                    verdict, reason = classify_hit(
                        step,
                        source,
                        steps,
                        same_context=keys[source] == request.context_key,
                    )
                    hits.append(
                        CalibrationHit(
                            request_id=step.step_id,
                            source_request_id=source,
                            similarity=chosen.similarity,
                            verdict=verdict,
                            reason=reason,
                        )
                    )
                    continue
            if request.storable and request.answer is not None:
                stored[step.question] = CacheEntry(
                    question=step.question,
                    embedding=tuple(request.embedding),
                    answer=request.answer,
                    source_request_id=step.step_id,
                    chunk_sha256={},
                )
    counts = {
        verdict: sum(1 for hit in hits if hit.verdict == verdict)
        for verdict in ("safe", "confirmed_false", "unclear")
    }
    return ThresholdResult(
        threshold=threshold,
        safe_hits=counts["safe"],
        confirmed_false_hits=counts["confirmed_false"],
        unclear_hits=counts["unclear"],
        exact_hits=exact_hits,
        hits=hits,
    )


def select_threshold(table: Sequence[ThresholdResult]) -> float | None:
    """Najwięcej bezpiecznych trafień bez błędnych i niejasnych; remis: wyższy próg."""
    eligible = [
        row
        for row in table
        if row.confirmed_false_hits == 0 and row.unclear_hits == 0 and row.safe_hits > 0
    ]
    if not eligible:
        return None
    return max(eligible, key=lambda r: (r.safe_hits, r.threshold)).threshold


def calibrate(
    dataset: AnswerCacheDataset,
    requests: Sequence[CalibrationRequest],
    grid: Sequence[float] = THRESHOLD_GRID,
) -> CalibrationResult:
    problems = calibration_split_problems(dataset)
    if problems:
        raise ProtocolError("Kalibracja niemożliwa: " + "; ".join(problems))
    scenarios = calibration_scenarios(dataset)
    expected = [t.step_id for s in scenarios for t in s.steps]
    if any(r.split != "dev" for r in requests):
        raise ProtocolError("Kalibracja przyjmuje wyłącznie artefakty dev")
    if sorted(r.request_id for r in requests) != sorted(expected):
        raise ProtocolError(
            "Artefakt nie obejmuje dokładnie scenariuszy kalibracyjnych dev"
        )
    by_id = {r.request_id: r for r in requests}
    table = [replay_threshold(scenarios, by_id, value) for value in grid]
    threshold = select_threshold(table)
    return CalibrationResult(
        grid=list(grid),
        scenario_ids=[s.scenario_id for s in scenarios],
        scenarios_sha256=scenarios_sha256(dataset, scenarios),
        requests=len(requests),
        approximate_hits=threshold is not None,
        threshold=threshold,
        recommendation_basis=(
            None if threshold is not None else "no_basis_to_recommend_semantic"
        ),
        table=table,
    )


# --- pomiar pilotażu i estymacja ----------------------------------------------


def _percentile(values: Sequence[float], share: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def _tokens(values: Sequence[TokenUsage | None]) -> dict[str, int]:
    found = [v for v in values if v is not None]
    return {
        "input_tokens": sum(v.input_tokens for v in found),
        "output_tokens": sum(v.output_tokens for v in found),
        "total_tokens": sum(v.total_tokens for v in found),
    }


def row_usage(rows: Sequence[MeasurementRow]) -> dict[str, Any]:
    """Użycie faktycznie wykonanych połączeń, także z porzuconych wierszy."""
    return {
        "rows": len(rows),
        "fresh_rows": sum(1 for r in rows if r.request.answer_source == "fresh"),
        "chat_calls": sum(r.request.usage.chat_calls for r in rows),
        "chat_tokens": _tokens([r.request.usage.chat_tokens for r in rows]),
        "retrieval_embedding_calls": sum(
            r.request.usage.retrieval_embedding_calls for r in rows
        ),
        "cache_embedding_calls": sum(
            r.request.usage.cache_embedding_calls for r in rows
        ),
        "cache_embedding_input_chars": sum(
            r.request.usage.cache_embedding_input_chars for r in rows
        ),
        "calibration_embedding_calls": sum(
            1 for r in rows if r.question_embedding is not None
        ),
        "judge_calls": sum(r.judge.calls for r in rows if r.judge),
        "judge_tokens": _tokens([r.judge.tokens for r in rows if r.judge]),
    }


def measurement_summary(rows: Sequence[MeasurementRow]) -> dict[str, Any]:
    """Użycie, czas i braki metadanych według ramienia."""
    summary: dict[str, Any] = {}
    for arm in ARMS:
        found = [r for r in rows if r.arm == arm]
        if not found:
            continue
        latency = {}
        for path in ("all", "fresh", "cache"):
            values = [
                r.request.latency_ms
                for r in found
                if path in ("all", r.request.answer_source)
            ]
            latency[path] = {
                "n": len(values),
                "p50_ms": _percentile(values, 0.5),
                "p95_ms": _percentile(values, 0.95),
            }
        judged = [r.judge for r in found if r.judge]
        summary[arm] = {
            **row_usage(found),
            "latency": latency,
            "judge_duration_ms": sum(j.duration_ms for j in judged),
            "incomplete": {
                "failed_rows": sum(1 for r in found if r.request.status == "failed"),
                "rows_with_incomplete_service_metadata": sum(
                    1 for r in found if not r.request.usage.metadata_complete
                ),
                "rows_without_chat_tokens": sum(
                    1
                    for r in found
                    if r.request.usage.chat_calls
                    and r.request.usage.chat_tokens is None
                ),
                "rows_with_untokenized_embeddings": sum(
                    1
                    for r in found
                    if r.request.usage.retrieval_embedding_calls
                    or r.request.usage.cache_embedding_calls
                ),
                "judge_errors": sum(
                    1
                    for j in judged
                    if j.citations.judge_error
                    or (j.reference and j.reference.judge_error)
                ),
                "judge_rows_with_incomplete_metadata": sum(
                    1 for j in judged if not j.metadata_complete
                ),
            },
        }
    return summary


class ModelRate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    input_per_million: float = Field(ge=0)
    output_per_million: float = Field(ge=0)


class Pricing(BaseModel):
    """Stawki zawsze z datą i źródłem."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str = Field(min_length=1)
    as_of: date
    currency: str = Field(min_length=1)
    models: dict[str, ModelRate]


def _cost(
    pricing: Pricing | None, usage: Sequence[tuple[str, Mapping[str, float]]]
) -> dict[str, Any]:
    if pricing is None:
        return {"status": "no_rates", "note": "Brak stawek: kosztu nie wyliczono."}
    missing = sorted({m for m, _ in usage if m not in pricing.models})
    rates = pricing.model_dump(mode="json")
    if missing:
        return {"status": "incomplete_rates", "missing_models": missing, **rates}
    amount = (
        sum(
            tokens["input_tokens"] * pricing.models[model].input_per_million
            + tokens["output_tokens"] * pricing.models[model].output_per_million
            for model, tokens in usage
        )
        / 1_000_000
    )
    return {
        "status": "estimated",
        "amount": amount,
        "note": "Bez embeddingów: klient nie zwraca ich tokenów.",
        **rates,
    }


def estimate_full_run(
    dataset: AnswerCacheDataset,
    pilot_rows: Sequence[MeasurementRow],
    config: Mapping[str, Any],
    pricing: Pricing | None = None,
    *,
    approximate_hits: bool = True,
) -> dict[str, Any]:
    """Nakład pełnego testu: trzy ramiona od pustego cache i ocena sędziego.

    `expected` skaluje średnie ramion z pilotażu (zawierają rozgrzanie cache).
    `cold_cache` zakłada brak trafień w każdym ramieniu. `upper_bound` to górne
    liczby wywołań bez wznowień.
    """
    uses_vectors = bool(config["retrieval"]["retrieval_uses_vectors"])
    upper = usage_upper_bound(
        dataset, "run", uses_vectors=uses_vectors, approximate_hits=approximate_hits
    )
    requests = upper["requests"]
    baseline = [r for r in pilot_rows if r.arm == "no_cache"]
    if not baseline or any(not [r for r in pilot_rows if r.arm == a] for a in ARMS):
        raise ProtocolError("Pilotaż nie ma wierszy wszystkich trzech ramion")

    def scaled(rows: Sequence[MeasurementRow]) -> dict[str, float]:
        usage = row_usage(rows)
        factor = requests / len(rows)
        return {
            "chat_calls": usage["chat_calls"] * factor,
            "chat_input_tokens": usage["chat_tokens"]["input_tokens"] * factor,
            "chat_output_tokens": usage["chat_tokens"]["output_tokens"] * factor,
            "judge_calls": usage["judge_calls"] * factor,
            "judge_input_tokens": usage["judge_tokens"]["input_tokens"] * factor,
            "judge_output_tokens": usage["judge_tokens"]["output_tokens"] * factor,
            "embedding_calls": (
                usage["retrieval_embedding_calls"] + usage["cache_embedding_calls"]
            )
            * factor,
            "request_time_ms": sum(r.request.latency_ms for r in rows) * factor,
            "judge_time_ms": sum(r.judge.duration_ms for r in rows if r.judge) * factor,
        }

    def total(per_arm: Mapping[str, Mapping[str, float]]) -> dict[str, Any]:
        sums = {
            key: sum(values[key] for values in per_arm.values())
            for key in next(iter(per_arm.values()))
        }
        sums["total_tokens"] = sum(
            sums[key]
            for key in (
                "chat_input_tokens",
                "chat_output_tokens",
                "judge_input_tokens",
                "judge_output_tokens",
            )
        )
        models = config["models"]
        usage = [
            (
                str(models[f"{who}_model"]),
                {
                    "input_tokens": sums[f"{who}_input_tokens"],
                    "output_tokens": sums[f"{who}_output_tokens"],
                },
            )
            for who in ("chat", "judge")
        ]
        return {"per_arm": per_arm, "total": sums, "cost": _cost(pricing, usage)}

    # Z wyłączonymi trafieniami przybliżonymi ramię semantic działa jak exact
    # i nie liczy embeddingów pytań.
    sources: dict[Arm, Arm] = {arm: arm for arm in ARMS}
    if not approximate_hits:
        sources["semantic"] = "exact"
    expected = total(
        {
            arm: scaled([r for r in pilot_rows if r.arm == source])
            for arm, source in sources.items()
        }
    )
    cold = total({arm: scaled(baseline) for arm in ARMS})
    per_call = [
        tokens.total_tokens / calls
        for r in pilot_rows
        for calls, tokens in (
            (r.request.usage.chat_calls, r.request.usage.chat_tokens),
            *(((r.judge.calls, r.judge.tokens),) if r.judge else ()),
        )
        if calls and tokens is not None
    ]
    max_mean = math.ceil(max(per_call)) if per_call else None
    incomplete = any(
        (r.request.usage.chat_calls and r.request.usage.chat_tokens is None)
        or (r.judge is not None and not r.judge.metadata_complete)
        for r in pilot_rows
    )
    return {
        "approximate_hits": approximate_hits,
        "test_requests_per_arm": requests,
        "arms": len(ARMS),
        "upper_bound": {
            **upper,
            "tokens_at_largest_observed_call": (
                None
                if max_mean is None
                else max_mean * (upper["chat_calls"] + upper["judge_calls"])
            ),
            "largest_observed_tokens_per_call": max_mean,
            "note": (
                "Tokeny to nie jest gwarantowana granica: model nie ma limitu"
                " wyjścia. Największa wartość to średnia na wywołanie w jednym"
                " wierszu pilotażu."
            ),
        },
        "expected": expected,
        "cold_cache": cold,
        "pilot_token_metadata_complete": not incomplete,
        "embedding_tokens": "unavailable",
    }


# --- zamrożony protokół -------------------------------------------------------


def arm_settings(threshold: float | None) -> dict[str, dict[str, Any]]:
    return {
        "no_cache": {},
        "exact": {},
        "semantic": {
            "approximate_hits": threshold is not None,
            "threshold": threshold,
        },
    }


def _frozen_inputs(
    dataset: AnswerCacheDataset, config: Mapping[str, Any]
) -> dict[str, Any]:
    """Części protokołu, które przebieg liczy od nowa i porównuje."""
    return {
        "dataset_sha256": dataset.sha256(),
        "split_sha256": {
            "pilot": scenarios_sha256(dataset, pilot_scenarios(dataset)),
            "calibration": scenarios_sha256(dataset, calibration_scenarios(dataset)),
            "test": scenarios_sha256(dataset, frozen_test_scenarios(dataset)),
        },
        "test_source_versions": source_versions(
            dataset, frozen_test_scenarios(dataset)
        ),
        "config": json.loads(json.dumps(config)),
        "run_order": [p.model_dump(mode="json") for p in stage_plan(dataset, "run")],
        "decision": DECISION,
        "threshold_grid": list(THRESHOLD_GRID),
        "classification_rule": CLASSIFICATION_RULE,
        "report_criteria": json.loads(json.dumps(REPORT_CRITERIA)),
        "concurrency": 1,
    }


def build_protocol(
    *,
    dataset: AnswerCacheDataset,
    config: Mapping[str, Any],
    calibration: CalibrationResult,
    estimate: Mapping[str, Any],
    limits: BudgetLimits,
    pricing: Pricing | None,
    dev_artifacts: Mapping[str, Mapping[str, str]],
) -> dict[str, Any]:
    problems = pilot_split_problems(dataset) + calibration_split_problems(dataset)
    if problems:
        raise ProtocolError("Nie można zamrozić protokołu: " + "; ".join(problems))
    upper = estimate["upper_bound"]
    protocol: dict[str, Any] = {
        "schema_version": _PROTOCOL_VERSION,
        **_frozen_inputs(dataset, config),
        "arms": arm_settings(calibration.threshold),
        "calibration": calibration.model_dump(mode="json"),
        "estimate": dict(estimate),
        "pricing": (
            {"status": "no_rates"}
            if pricing is None
            else {"status": "provided", **pricing.model_dump(mode="json")}
        ),
        "approved_limits": limits.model_dump(mode="json"),
        "limits_cover_call_upper_bound": (
            limits.max_chat_calls >= upper["chat_calls"]
            and limits.max_judge_calls >= upper["judge_calls"]
            and limits.max_embedding_calls >= upper["embedding_calls"]
        ),
        "dev_artifacts": {k: dict(v) for k, v in dev_artifacts.items()},
        "frozen_at": datetime.now(UTC).isoformat(),
    }
    protocol["protocol_sha256"] = digest(protocol)
    return protocol


def write_protocol(path: Path, protocol: Mapping[str, Any]) -> None:
    if path.exists():
        raise ProtocolError("Protokół już istnieje; nie można go nadpisać")
    _write(path, dict(protocol))


def require_protocol(
    path: Path, *, dataset: AnswerCacheDataset, config: Mapping[str, Any]
) -> dict[str, Any]:
    """Weryfikacja przed jakimkolwiek wywołaniem modelu."""
    if not path.is_file():
        raise ProtocolError(f"Brak zamrożonego protokołu: {path}")
    try:
        protocol = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ProtocolError(f"Nieprawidłowy plik protokołu: {exc}") from exc
    if (
        not isinstance(protocol, dict)
        or protocol.get("schema_version") != _PROTOCOL_VERSION
    ):
        raise ProtocolError("Nieprawidłowy schemat protokołu")
    body = {k: v for k, v in protocol.items() if k != "protocol_sha256"}
    if protocol.get("protocol_sha256") != digest(body):
        raise ProtocolError("Treść protokołu zmieniła się po zamrożeniu")
    current = _frozen_inputs(dataset, config)
    changed = [
        found
        for key, value in current.items()
        for found in config_differences(protocol.get(key), value, key)
    ]
    if changed:
        raise ProtocolError(
            "Bieżące dane lub konfiguracja różnią się od protokołu: "
            + ", ".join(changed)
        )
    calibration = protocol.get("calibration") or {}
    if protocol.get("arms") != arm_settings(calibration.get("threshold")):
        raise ProtocolError("Ustawienia ramion nie wynikają z kalibracji")
    BudgetLimits.model_validate(protocol.get("approved_limits"))
    return protocol
