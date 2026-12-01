"""Izolowany cache odpowiedzi eksperymentu S-14: klucz, polityka trafień i pomiar.

Cache żyje w pamięci jednego obiektu `CacheArm` (jedno ramię, jedna sekwencja)
i nie jest częścią produktu. Każde nietrafienie wykonuje istniejący graf
odpowiedzi. W razie niepewności wygrywa świeży RAG. Ten moduł nie zna etykiet
scenariuszy.
"""

import asyncio
import hashlib
import json
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast, get_args

from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.messages import AIMessage
from langchain_core.outputs import LLMResult
from pydantic import BaseModel, ConfigDict

from app.answering.graph import AnswerGraph, initial_state
from app.answering.nodes import AnswerState
from app.answering.prompts import prompt_versions
from app.answering.schemas import (
    AbstainedResult,
    AnsweredResult,
    AnswerResult,
    ConflictingResult,
    RetrievalInfo,
)
from app.embeddings import EmbeddingConfig
from app.evals.metrics import TokenUsage
from app.evals.runner import extract_token_usage
from app.retrieval import DEFAULT_RETRIEVAL_PARAMS, EmbedQueryFn
from app.settings import Settings

Arm = Literal["no_cache", "exact", "semantic"]
ARMS: tuple[Arm, ...] = get_args(Arm)
Decision = Literal["bypass", "hit_exact", "hit_semantic", "miss"]
Status = Literal["answered", "abstained", "conflicting", "failed"]

# Etapy grafu, z których każdy oznacza jedną próbę wywołania modelu czatu.
_MODEL_STAGES = frozenset({"draft", "verify", "detect_conflict"})
# Podobieństwa różniące się o mniej traktujemy jak remis.
_TIE_EPSILON = 1e-9


def digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- stan źródeł i klucz izolacji ---------------------------------------------


class SourceVersion(BaseModel):
    """Aktywne źródło wraz z hashem jego faktycznej treści."""

    model_config = ConfigDict(frozen=True)

    chunk_set_id: str
    content_sha256: str


@dataclass(frozen=True)
class CorpusState:
    sources: tuple[SourceVersion, ...]  # w kolejności przeszukiwania
    index_version: str | None
    chunk_set_state_sha256: str | None


@dataclass(frozen=True)
class ActiveChunk:
    chunk_id: str
    chunk_set_id: str
    snapshot_id: str
    doc_id: str
    text: str


class CorpusView(Protocol):
    """Odczyt aktywnych źródeł, z których korzysta retrieval."""

    async def read_state(self) -> CorpusState | None: ...

    async def read_chunk(self, chunk_id: str) -> ActiveChunk | None: ...


@dataclass(frozen=True)
class CacheRequest:
    request_id: str
    question: str
    session_id: str
    language: str
    response_context: Mapping[str, str] = field(default_factory=dict)


class ContextVersion(BaseModel):
    """Wszystko, co wchodzi do klucza izolacji."""

    model_config = ConfigDict(frozen=True)

    session_id: str
    language: str
    response_context: dict[str, str]
    sources: list[SourceVersion]
    index_version: str
    chunk_set_state_sha256: str
    retrieval: dict[str, Any]
    model: dict[str, str | None]
    prompt_versions: dict[str, str]

    @property
    def key(self) -> str:
        return digest(self.model_dump(mode="json"))


def build_context_version(
    request: CacheRequest, state: CorpusState | None, settings: Settings
) -> ContextVersion | None:
    """`None`, gdy danych o wersji brakuje albo są niespójne z konfiguracją."""
    if (
        state is None
        or not request.session_id
        or not request.language
        or not state.sources
        or not state.index_version
        or not state.chunk_set_state_sha256
        or any(not s.chunk_set_id or not s.content_sha256 for s in state.sources)
    ):
        return None
    chunk_set_id = settings.effective_chunk_set_id()
    set_ids = [source.chunk_set_id for source in state.sources]
    if set_ids[0] != chunk_set_id or len(set(set_ids)) != len(set_ids):
        return None
    uses_vectors = settings.retrieval_method != "bm25"
    return ContextVersion(
        session_id=request.session_id,
        language=request.language,
        response_context=dict(request.response_context),
        sources=list(state.sources),
        index_version=state.index_version,
        chunk_set_state_sha256=state.chunk_set_state_sha256,
        retrieval={
            "method": settings.retrieval_method,
            "k": settings.answer_k,
            "chunk_set_id": chunk_set_id,
            "include_synthetic": settings.include_synthetic,
            "params": DEFAULT_RETRIEVAL_PARAMS.model_dump(mode="json"),
            "embedding_config_sha256": (
                EmbeddingConfig.from_settings(settings).config_sha256()
                if uses_vectors
                else None
            ),
            "rerank": None,
        },
        model={
            "chat_model": settings.chat_model,
            "chat_reasoning_effort": settings.chat_reasoning_effort,
            # Tylko hash: adres może zawierać dane logowania albo klucz.
            "chat_base_url_sha256": (
                text_sha256(settings.openai_base_url)
                if settings.openai_base_url
                else None
            ),
        },
        prompt_versions=prompt_versions(),
    )


async def read_context_version(
    view: CorpusView, request: CacheRequest, settings: Settings
) -> ContextVersion | None:
    try:
        return build_context_version(request, await view.read_state(), settings)
    except Exception:
        return None


# --- jawne ograniczenia pytania -----------------------------------------------

_TOKEN = re.compile(r"[A-Za-z0-9]+(?:[._\-/+][A-Za-z0-9]+)*(?:['’][a-z]+)?")
_NEGATIONS = frozenset(
    {"not", "no", "never", "without", "cannot", "nor", "none", "neither"}
)
# Wielka litera w tych słowach wynika z budowy zdania, nie z nazwy.
_COMMON_WORDS = frozenset(
    """a after am an and are as at be before but by can could did do does for from
    had has have how i if in is it its may might must my of on or our should so
    that the their then there these they this those to was we were what when where
    which who why will with would you your please need""".split()
)


@dataclass(frozen=True)
class QuestionConstraints:
    """Heurystyka: liczby i wersje, nazwy pisane wielką literą oraz negacja.

    Nie wykrywa np. nazw pisanych małą literą ani antonimów; takie przypadki
    mierzy eksperyment.
    """

    numbers: frozenset[str]
    names: frozenset[str]
    negated: bool
    tokens: frozenset[str]


def extract_constraints(question: str) -> QuestionConstraints:
    found = _TOKEN.findall(question)
    lowered = [token.casefold().replace("’", "'") for token in found]
    numbers = frozenset(t for t in lowered if any(c.isdigit() for c in t))
    negated = any(
        t in _NEGATIONS or t.endswith("n't") or t.startswith("non-") for t in lowered
    )
    names = frozenset(
        low
        for token, low in zip(found, lowered, strict=True)
        if any(c.isupper() for c in token)
        and low not in _COMMON_WORDS
        and low not in _NEGATIONS
        and not low.endswith("n't")
    )
    return QuestionConstraints(numbers, names, negated, frozenset(lowered))


def constraints_match(first: str, second: str) -> bool:
    a, b = extract_constraints(first), extract_constraints(second)
    return (
        a.numbers == b.numbers
        and a.negated == b.negated
        # Nazwa z jednego pytania musi wystąpić w drugim (dowolną wielkością liter).
        and a.names <= b.tokens
        and b.names <= a.tokens
    )


def cosine_similarity(first: Sequence[float], second: Sequence[float]) -> float:
    if len(first) != len(second):
        raise ValueError("różne wymiary wektorów")
    norm = math.hypot(*first) * math.hypot(*second)
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("wektor zerowy albo niepoprawny")
    return math.fsum(a * b for a, b in zip(first, second, strict=True)) / norm


# --- cache i weryfikacja cytatów ----------------------------------------------


@dataclass(frozen=True)
class CacheEntry:
    question: str
    embedding: tuple[float, ...] | None  # bez wektora wpis działa tylko dokładnie
    answer: AnsweredResult
    source_request_id: str
    chunk_sha256: Mapping[str, str]  # cytowane fragmenty w chwili zapisu


def _answer_signature(answer: AnsweredResult) -> str:
    return digest(answer.model_dump(mode="json", include={"claims", "citations"}))


@dataclass(frozen=True)
class SemanticChoice:
    """Najlepszy kandydat i powód: `semantic_match` albo powód odrzucenia."""

    reason: Literal[
        "semantic_match", "below_threshold", "ambiguous_tie", "constraint_mismatch"
    ]
    entry: CacheEntry
    similarity: float


def select_semantic_candidate(
    question: str,
    vector: Sequence[float],
    candidates: Sequence[CacheEntry],
    threshold: float,
) -> SemanticChoice:
    """Reguła trafienia przybliżonego, wspólna dla ramienia i kalibracji.

    Wymaga niepustej listy kandydatów z wektorami; błędny wektor daje `ValueError`.
    Nie sprawdza cytatów: robi to ramię na aktywnych źródłach.
    """
    scored = [
        (cosine_similarity(vector, cast(tuple[float, ...], e.embedding)), e)
        for e in candidates
    ]
    best, entry = max(scored, key=lambda pair: pair[0])
    tied = [e for score, e in scored if best - score <= _TIE_EPSILON]
    if best < threshold:
        return SemanticChoice("below_threshold", entry, best)
    if len({_answer_signature(e.answer) for e in tied}) > 1:
        return SemanticChoice("ambiguous_tie", entry, best)
    if not all(constraints_match(question, e.question) for e in tied):
        return SemanticChoice("constraint_mismatch", entry, best)
    return SemanticChoice("semantic_match", entry, best)


def is_complete_answer(answer: AnsweredResult) -> bool:
    return bool(answer.claims and answer.citations) and answer.omitted_claims == 0


async def citations_verifiable(
    answer: AnsweredResult,
    view: CorpusView,
    *,
    context: ContextVersion,
    chunk_sha256: Mapping[str, str] | None = None,
) -> bool:
    """Sprawdza id, zakres i treść każdego cytatu w aktywnych źródłach.

    Z `chunk_sha256` cytowany fragment musi mieć tę samą treść co przy zapisie.
    """
    numbers = [citation.n for citation in answer.citations]
    if not answer.claims or numbers != list(range(1, len(numbers) + 1)):
        return False
    active_sets = {source.chunk_set_id for source in context.sources}
    covered: set[int] = set()
    for citation in answer.citations:
        if not citation.claims:
            return False
        for cited in citation.claims:
            if (
                not 0 <= cited.claim_index < len(answer.claims)
                or answer.claims[cited.claim_index].citation != citation.n
            ):
                return False
            covered.add(cited.claim_index)
        try:
            chunk = await view.read_chunk(citation.chunk_id)
        except Exception:
            return False
        if (
            chunk is None
            or chunk.chunk_id != citation.chunk_id
            or chunk.chunk_set_id not in active_sets
            or chunk.doc_id != citation.doc_id
            or (chunk.snapshot_id or None) != citation.snapshot_id
        ):
            return False
        if chunk_sha256 is not None and chunk_sha256.get(
            citation.chunk_id
        ) != text_sha256(chunk.text):
            return False
        for cited in citation.claims:
            if not (
                0 <= cited.quote_start < cited.quote_end <= len(chunk.text)
                and chunk.text[cited.quote_start : cited.quote_end] == cited.quote
            ):
                return False
    return covered == set(range(len(answer.claims)))


# --- pomiar -------------------------------------------------------------------


class ServiceUsage(BaseModel):
    """Faktycznie podjęte wywołania usług dla jednego żądania."""

    model_config = ConfigDict(frozen=True)

    chat_calls: int = 0
    chat_tokens: TokenUsage | None = None
    retrieval_embedding_calls: int = 0
    cache_embedding_calls: int = 0
    cache_embedding_input_chars: int = 0
    # Klient embeddingów nie zwraca tokenów, więc ich wywołanie to niepełne dane.
    metadata_complete: bool = True


class ServedRequest(BaseModel):
    """Wynik jednego żądania w jednym ramieniu."""

    model_config = ConfigDict(frozen=True)

    request_id: str
    arm: Arm
    answer_source: Literal["fresh", "cache"]
    # Żądanie, którego świeże wykonanie dało tę odpowiedź.
    source_request_id: str
    decision: Decision
    reason: str
    candidate_request_id: str | None
    similarity: float | None
    store_status: str
    # Wersja kontekstu użyta przez ramię; ramię bez cache jej nie liczy.
    context_version: ContextVersion | None
    context_key: str | None
    latency_ms: float
    status: Status
    error: str | None
    embedding_error: str | None
    answer: AnswerResult | None
    retrieval: RetrievalInfo | None
    # Hashe tekstów, które świeży retrieval podał grafowi; `None` przy trafieniu.
    retrieved_sha256: dict[str, str] | None
    usage: ServiceUsage


@dataclass(frozen=True)
class _Lookup:
    decision: Decision
    reason: str
    entry: CacheEntry | None = None
    candidate_request_id: str | None = None
    similarity: float | None = None


@dataclass
class _Meter:
    """Liczniki jednego żądania."""

    chat_calls: int = 0
    chat_tokens: TokenUsage | None = None
    retrieval_embedding_calls: int = 0
    cache_embedding_calls: int = 0
    cache_embedding_input_chars: int = 0
    embedding: tuple[float, ...] | None = None
    embedding_error: str | None = None

    def usage(self) -> ServiceUsage:
        return ServiceUsage(
            chat_calls=self.chat_calls,
            chat_tokens=self.chat_tokens,
            retrieval_embedding_calls=self.retrieval_embedding_calls,
            cache_embedding_calls=self.cache_embedding_calls,
            cache_embedding_input_chars=self.cache_embedding_input_chars,
            metadata_complete=(
                (self.chat_calls == 0 or self.chat_tokens is not None)
                and self.retrieval_embedding_calls == 0
                and self.cache_embedding_calls == 0
            ),
        )


@dataclass(frozen=True)
class _Fresh:
    state: AnswerState
    error: str | None


class _PerCallUsage(UsageMetadataCallbackHandler):
    """Pamięta, czy którekolwiek wywołanie modelu nie zgłosiło tokenów."""

    def __init__(self) -> None:
        super().__init__()
        self.incomplete = False

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        generation = next(iter(next(iter(response.generations), [])), None)
        message = getattr(generation, "message", None)
        if not (
            isinstance(message, AIMessage)
            and message.usage_metadata
            and message.response_metadata.get("model_name")
        ):
            self.incomplete = True
        super().on_llm_end(response, **kwargs)

    def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        self.incomplete = True


class CacheArm:
    """Jedno ramię eksperymentu z własnym, początkowo pustym cache."""

    def __init__(
        self,
        *,
        arm: Arm,
        graph: AnswerGraph,
        view: CorpusView,
        settings: Settings,
        embed_fn: EmbedQueryFn | None = None,
        threshold: float | None = None,
        approximate_hits: bool = True,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        if arm == "semantic":
            if not approximate_hits:
                if threshold is not None:
                    raise ValueError("wyłączone trafienia przybliżone nie mają progu")
            elif embed_fn is None or threshold is None or not 0 < threshold <= 1:
                raise ValueError("ramię semantic wymaga embeddera i progu z (0, 1]")
        self.arm: Arm = arm
        self._graph = graph
        self._view = view
        self._settings = settings
        self._embed_fn = embed_fn
        self._threshold = threshold
        # Bez trafień przybliżonych ramię semantic nie liczy żadnych embeddingów
        # własnych: zostaje mu koszt klucza, walidacji i zapisu jak w exact.
        self._approximate = arm == "semantic" and approximate_hits
        self._clock = clock
        # klucz kontekstu -> dokładny tekst pytania -> wpis
        self._entries: dict[str, dict[str, CacheEntry]] = {}

    @property
    def size(self) -> int:
        return sum(len(entries) for entries in self._entries.values())

    async def serve(self, request: CacheRequest) -> ServedRequest:
        """Zegar obejmuje wszystko od wyboru kontekstu do gotowego wyniku."""
        meter = _Meter()
        started = self._clock()
        context: ContextVersion | None = None
        if self.arm == "no_cache":
            lookup = _Lookup("bypass", "cache_disabled")
        else:
            context = await read_context_version(self._view, request, self._settings)
            lookup = await self._lookup(request, context, meter)

        answer: AnswerResult | None
        status: Status
        error: str | None = None
        retrieval: RetrievalInfo | None = None
        retrieved_sha256: dict[str, str] | None = None
        if lookup.entry is not None:
            answer = lookup.entry.answer.model_copy(deep=True)
            status = "answered"
            source_request_id = lookup.entry.source_request_id
            store_status = "not_stored:cache_hit"
        else:
            fresh = await self._run_fresh(request.question, meter)
            answer = None if fresh.error else fresh.state.get("answer")
            error = fresh.error
            if answer is None:
                status = "failed"
                error = error or "NoAnswer"
            else:
                status = answer.outcome
            retrieval = fresh.state.get("retrieval")
            retrieved = fresh.state.get("retrieved")
            if retrieved is not None:
                retrieved_sha256 = {c.chunk_id: text_sha256(c.text) for c in retrieved}
            source_request_id = request.request_id
            store_status = await self._store(request, context, fresh, answer, meter)
        latency_ms = (self._clock() - started) * 1000

        return ServedRequest(
            request_id=request.request_id,
            arm=self.arm,
            answer_source="fresh" if lookup.entry is None else "cache",
            source_request_id=source_request_id,
            decision=lookup.decision,
            reason=lookup.reason,
            candidate_request_id=lookup.candidate_request_id,
            similarity=lookup.similarity,
            store_status=store_status,
            context_version=context,
            context_key=None if context is None else context.key,
            latency_ms=latency_ms,
            status=status,
            error=error,
            embedding_error=meter.embedding_error,
            answer=answer,
            retrieval=retrieval,
            retrieved_sha256=retrieved_sha256,
            usage=meter.usage(),
        )

    async def _embed(self, question: str, meter: _Meter) -> tuple[float, ...] | None:
        """Najwyżej jedno wywołanie na żądanie; błąd zostaje w pomiarze."""
        if meter.embedding is not None or meter.embedding_error is not None:
            return meter.embedding
        assert self._embed_fn is not None
        meter.cache_embedding_calls += 1
        meter.cache_embedding_input_chars += len(question)
        try:
            async with asyncio.timeout(self._settings.embedding_timeout_s):
                vector = tuple(await self._embed_fn(question))
            cosine_similarity(vector, vector)  # odrzuca wektor zerowy i NaN
        except Exception as exc:
            meter.embedding_error = type(exc).__name__
            return None
        meter.embedding = vector
        return vector

    async def _verified(
        self,
        entry: CacheEntry,
        context: ContextVersion,
        decision: Decision,
        reason: str,
        similarity: float | None = None,
    ) -> _Lookup:
        if not await citations_verifiable(
            entry.answer, self._view, context=context, chunk_sha256=entry.chunk_sha256
        ):
            return _Lookup(
                "miss",
                "unverifiable_citation",
                candidate_request_id=entry.source_request_id,
                similarity=similarity,
            )
        return _Lookup(decision, reason, entry, entry.source_request_id, similarity)

    async def _lookup(
        self, request: CacheRequest, context: ContextVersion | None, meter: _Meter
    ) -> _Lookup:
        if context is None:
            return _Lookup("miss", "context_unavailable")
        entries = self._entries.get(context.key, {})
        exact = entries.get(request.question)
        if exact is not None:
            return await self._verified(exact, context, "hit_exact", "exact_match")
        if self.arm == "exact":
            return _Lookup("miss", "no_exact_match")
        if not self._approximate:
            return _Lookup("miss", "approximate_disabled")

        candidates = [e for e in entries.values() if e.embedding is not None]
        if not candidates:
            return _Lookup("miss", "no_candidates")
        vector = await self._embed(request.question, meter)
        if vector is None:
            return _Lookup("miss", "embedding_error")
        assert self._threshold is not None
        try:
            chosen = select_semantic_candidate(
                request.question, vector, candidates, self._threshold
            )
        except ValueError as exc:
            meter.embedding_error = type(exc).__name__
            return _Lookup("miss", "embedding_error")
        if chosen.reason != "semantic_match":
            return _Lookup(
                "miss",
                chosen.reason,
                candidate_request_id=chosen.entry.source_request_id,
                similarity=chosen.similarity,
            )
        return await self._verified(
            chosen.entry, context, "hit_semantic", "semantic_match", chosen.similarity
        )

    async def _run_fresh(self, question: str, meter: _Meter) -> _Fresh:
        usage_handler = _PerCallUsage()
        final: AnswerState = {}
        error: str | None = None
        try:
            async with asyncio.timeout(self._settings.answer_deadline_s):
                async for mode, chunk in self._graph.astream(
                    initial_state(question, self._settings),
                    {"callbacks": [usage_handler], "run_name": "answer-cache"},
                    stream_mode=["custom", "values"],
                ):
                    if mode == "values":
                        final = cast(AnswerState, chunk)
                        continue
                    event = cast(dict[str, Any], chunk)
                    if event["status"] != "started":
                        continue
                    if event["stage"] in _MODEL_STAGES:
                        meter.chat_calls += 1
                    elif (
                        event["stage"] == "retrieve"
                        and self._settings.retrieval_method != "bm25"
                    ):
                        meter.retrieval_embedding_calls += 1
        except Exception as exc:
            error = type(exc).__name__
        # Częściowa suma wyglądałaby jak pełna, więc liczy się tylko komplet.
        meter.chat_tokens = (
            None if usage_handler.incomplete else extract_token_usage(usage_handler)
        )
        return _Fresh(final, error)

    async def _store(
        self,
        request: CacheRequest,
        context: ContextVersion | None,
        fresh: _Fresh,
        answer: AnswerResult | None,
        meter: _Meter,
    ) -> str:
        """Zapisuje tylko kompletną odpowiedź z cytatami dla niezmienionego stanu."""
        if self.arm == "no_cache":
            return "not_stored:cache_disabled"
        if context is None:
            return "not_stored:context_unavailable"
        if answer is None:
            return "not_stored:execution_failed"
        if isinstance(answer, AbstainedResult):
            return "not_stored:abstained"
        if isinstance(answer, ConflictingResult):
            return "not_stored:conflicting"
        if not is_complete_answer(answer):
            return "not_stored:incomplete_answer"
        info = fresh.state.get("retrieval")
        if info is None or info.method_used != self._settings.retrieval_method:
            return "not_stored:retrieval_fallback"
        try:
            reason = await self._retrieval_mismatch(context, fresh.state)
            if reason is not None:
                return reason
            after = await read_context_version(self._view, request, self._settings)
            if after is None or after.key != context.key:
                return "not_stored:context_changed"
            if not await citations_verifiable(answer, self._view, context=context):
                return "not_stored:unverifiable_citation"
            cited = {citation.chunk_id for citation in answer.citations}
            hashes = {
                chunk.chunk_id: text_sha256(chunk.text)
                for chunk in fresh.state["retrieved"]
                if chunk.chunk_id in cited
            }
        except Exception as exc:
            return f"not_stored:store_error:{type(exc).__name__}"
        embedding = (
            await self._embed(request.question, meter) if self._approximate else None
        )
        self._entries.setdefault(context.key, {})[request.question] = CacheEntry(
            question=request.question,
            embedding=embedding,
            answer=answer.model_copy(deep=True),
            source_request_id=request.request_id,
            chunk_sha256=hashes,
        )
        if self._approximate and embedding is None:
            return "stored_exact_only"
        return "stored"

    async def _retrieval_mismatch(
        self, context: ContextVersion, state: AnswerState
    ) -> str | None:
        """Retrieval musiał czytać dokładnie ten stan, który opisuje klucz."""
        set_ids = [source.chunk_set_id for source in context.sources]
        if state.get("chunk_set_ids") != set_ids:
            return "not_stored:retrieval_state_mismatch"
        for retrieved in state.get("retrieved", []):
            active = await self._view.read_chunk(retrieved.chunk_id)
            if (
                active is None
                or active.text != retrieved.text
                or active.chunk_set_id not in set_ids
            ):
                return "not_stored:retrieval_state_mismatch"
        return None
