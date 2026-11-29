"""Warianty chunkera z LLM (S-12): `context-v1` i `topics-v1`.

`context-v1` zostawia fragmenty `sections-v1` i dopisuje każdemu kontekst używany
tylko w wyszukiwaniu. W `topics-v1` model wskazuje linie, od których zaczynają się
tematy, a tekst fragmentu zawsze jest wycinkiem dokumentu po offsetach.

Wyniki trafiają do pamięci podręcznej JSONL poza repozytorium. Ponowna budowa czyta
ją najpierw, więc nie woła modelu drugi raz, a przerwaną budowę można wznowić.
Zapisywany jest też fallback po niepoprawnych odpowiedziach. Błędy API nie dają
fallbacku: przerywają budowę.
"""

import asyncio
import hashlib
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import openai
from langchain_core.exceptions import OutputParserException
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from app.techqa.chunking import (
    Chunk,
    ChunkerConfig,
    ChunkerVariant,
    Piece,
    SourceDocument,
    chunk_document,
    chunk_segments,
)
from app.techqa.prompts import load_prompt, prompt_version

BASE_VARIANT: ChunkerVariant = "sections-v1"
CONTEXT_WINDOW_CHARS = 12_000
MAX_DOCUMENT_CHARS = 24_000
MAX_CONTEXT_CHARS = 400

MAX_ATTEMPTS = 3
# Odstępy przed drugą i trzecią próbą po błędzie sieci albo limitu.
RETRY_DELAYS_S = (5.0, 20.0)
DEFAULT_CONCURRENCY = 4
# Dłuższy niż `CHAT_TIMEOUT_S` aplikacji: budowa nie ma budżetu czasu pytania.
DEFAULT_LLM_TIMEOUT_S = 60.0
# Względem `backend/`, jak pozostałe dane lokalne; katalog `/data/` jest poza repo.
DEFAULT_CACHE_DIR = Path("../data/chunking-cache")
USAGE_FILENAME = "build-usage.json"

_PROMPT_NAMES = {"context-v1": "chunk_context", "topics-v1": "topic_boundaries"}

_TRANSIENT_ERRORS = (
    TimeoutError,
    openai.APIConnectionError,  # także APITimeoutError
    openai.RateLimitError,
    openai.InternalServerError,
)
# Odpowiedź dotarła, ale nie da się jej użyć.
_INVALID_RESPONSE_ERRORS = (
    ValidationError,
    OutputParserException,
    openai.LengthFinishReasonError,
    openai.ContentFilterFinishReasonError,
)


class LlmBuildError(RuntimeError):
    """Budowy nie da się dokończyć; zapisane odpowiedzi zostają w pamięci podręcznej."""


class ContextOutput(BaseModel):
    context: str


class TopicBoundary(BaseModel):
    start_line: int
    topic: str


class TopicsOutput(BaseModel):
    boundaries: list[TopicBoundary]


def llm_chunker_config(variant: ChunkerVariant, llm_model: str) -> ChunkerConfig:
    """Konfiguracja wariantu z LLM dla bieżącej treści promptu."""
    if variant not in _PROMPT_NAMES:
        raise ValueError(f"wariant {variant} nie używa LLM")
    return ChunkerConfig(
        variant=variant,
        llm_model=llm_model,
        prompt_version=prompt_version(_PROMPT_NAMES[variant]),
        base_variant=BASE_VARIANT,
        context_window_chars=CONTEXT_WINDOW_CHARS,
        max_document_chars=MAX_DOCUMENT_CHARS,
    )


def _base_config(config: ChunkerConfig) -> ChunkerConfig:
    assert config.base_variant is not None
    return ChunkerConfig(
        variant=config.base_variant,
        max_chars=config.max_chars,
        overlap_chars=config.overlap_chars,
        heading_pattern=config.heading_pattern,
        normalizer=config.normalizer,
    )


# --- zapytania i walidacja odpowiedzi ----------------------------------------


def context_window(text: str, start: int, end: int, size: int) -> str:
    """Wycinek dokumentu do `size` znaków z fragmentem możliwie pośrodku."""
    if len(text) <= size:
        return text
    low = max(0, start - max(0, size - (end - start)) // 2)
    high = min(len(text), low + size)
    return text[max(0, high - size) : high]


def context_message(title: str, window: str, chunk: str) -> str:
    return (
        f"Title: {title}\n\n"
        f"<excerpt>\n{window}\n</excerpt>\n\n"
        f"<chunk>\n{chunk}\n</chunk>"
    )


def topics_message(text: str) -> str:
    lines = text.split("\n")
    return "\n".join(f"{number}| {line}" for number, line in enumerate(lines, start=1))


Validator = Callable[[BaseModel], dict[str, Any] | None]


def _validate_context(output: BaseModel) -> dict[str, Any] | None:
    assert isinstance(output, ContextOutput)
    context = output.context.strip()
    # Postgres nie przyjmuje znaku NUL w tekście.
    if not context or len(context) > MAX_CONTEXT_CHARS or "\x00" in context:
        return None
    return {"context": context}


def _topics_validator(line_count: int) -> Validator:
    def validate(output: BaseModel) -> dict[str, Any] | None:
        assert isinstance(output, TopicsOutput)
        starts = [boundary.start_line for boundary in output.boundaries]
        if not starts or starts[0] != 1 or starts[-1] > line_count:
            return None
        if any(b <= a for a, b in zip(starts, starts[1:], strict=False)):
            return None
        if any("\x00" in boundary.topic for boundary in output.boundaries):
            return None
        return {
            "boundaries": [
                {"start_line": b.start_line, "topic": " ".join(b.topic.split())}
                for b in output.boundaries
            ]
        }

    return validate


def _topic_pieces(text: str, boundaries: Sequence[TopicBoundary]) -> list[Piece]:
    """Numery linii na zakresy w znormalizowanym tekście; temat trafia do nagłówków."""
    line_starts = [0]
    for line in text.split("\n"):
        line_starts.append(line_starts[-1] + len(line) + 1)
    offsets = [line_starts[b.start_line - 1] for b in boundaries]
    ends = [*offsets[1:], len(text)]
    return [
        ((start, end), (boundary.topic,) if boundary.topic else ())
        for start, end, boundary in zip(offsets, ends, boundaries, strict=True)
    ]


@dataclass(frozen=True)
class _Request:
    doc_id: str
    message: str
    schema: type[BaseModel]
    validate: Validator

    @property
    def input_sha256(self) -> str:
        return hashlib.sha256(self.message.encode("utf-8")).hexdigest()


# Klucz pamięci podręcznej: (doc_id, wejście_sha256, model, prompt_version).
CacheKey = tuple[str, str, str, str]


# --- pamięć podręczna i zużycie ----------------------------------------------


class _Cache:
    """Plik JSONL z wynikami; `output: null` to zapisany fallback."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: dict[CacheKey, dict[str, Any] | None] = {}
        self._needs_newline = False
        if not path.is_file():
            return
        content = path.read_text(encoding="utf-8")
        self._needs_newline = bool(content) and not content.endswith("\n")
        # Tylko po LF: `splitlines` rozcinałoby też po znakach z treści JSON.
        for line in content.split("\n"):
            try:
                record = json.loads(line)
                key = (
                    record["doc_id"],
                    record["input_sha256"],
                    record["model"],
                    record["prompt_version"],
                )
                self.entries[key] = record["output"]
            except ValueError, KeyError, TypeError:
                continue  # pusty albo urwany wiersz po przerwanym zapisie

    def append(
        self,
        key: CacheKey,
        output: dict[str, Any] | None,
        *,
        calls: int,
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        doc_id, input_sha256, model, version = key
        record = {
            "doc_id": doc_id,
            "input_sha256": input_sha256,
            "model": model,
            "prompt_version": version,
            "output": output,
            "calls": calls,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        prefix = "\n" if self._needs_newline else ""
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(prefix + json.dumps(record, ensure_ascii=False) + "\n")
        self._needs_newline = False
        self.entries[key] = output


@dataclass
class BuildUsage:
    """Zużycie jednego uruchomienia budowy."""

    calls: int = 0  # wszystkie próby, także nieudane
    cache_hits: int = 0
    # Fragmenty bez kontekstu (`context-v1`) albo dokumenty dzielone bazowym
    # wariantem (`topics-v1`), także wzięte z pamięci podręcznej.
    fallbacks: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    # Odpowiedzi bez danych o tokenach: sumy tokenów są wtedy zaniżone.
    calls_without_usage: int = 0
    duration_s: float = 0.0
    completed: bool = False


_TOTAL_FIELDS = (
    "calls",
    "input_tokens",
    "output_tokens",
    "calls_without_usage",
    "duration_s",
)


def _read_usage_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("oczekiwano obiektu JSON")
    except ValueError as exc:
        # Nie nadpisujemy: to jedyny zapis kosztu wcześniejszych uruchomień.
        raise LlmBuildError(f"Nieprawidłowy plik zużycia {path}: {exc}") from exc
    return data


def _record_usage(path: Path, config: ChunkerConfig, usage: BuildUsage) -> None:
    """Dopisuje uruchomienie do `build-usage.json`.

    `totals` sumuje wszystkie uruchomienia konfiguracji, więc budowa z pamięci
    podręcznej nie zeruje kosztu pierwszej budowy.
    """
    data = _read_usage_file(path)
    key = config.config_sha256()
    runs = [*data.get(key, {}).get("runs", []), asdict(usage)]
    data[key] = {
        "variant": config.variant,
        "llm_model": config.llm_model,
        "prompt_version": config.prompt_version,
        "totals": {name: sum(run[name] for run in runs) for name in _TOTAL_FIELDS},
        "runs": runs,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


# --- budowa -------------------------------------------------------------------


class LlmChunkBuilder:
    """`ChunkBuilder` dla wariantów z LLM; `usage` opisuje ostatnie uruchomienie."""

    def __init__(
        self,
        model: BaseChatModel,
        *,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        concurrency: int = DEFAULT_CONCURRENCY,
        timeout_s: float = DEFAULT_LLM_TIMEOUT_S,
        retry_delays_s: tuple[float, ...] = RETRY_DELAYS_S,
        progress: Callable[[int, int], None] | None = None,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency musi być dodatnie")
        if timeout_s <= 0:
            raise ValueError("timeout_s musi być dodatni")
        if len(retry_delays_s) != MAX_ATTEMPTS - 1:
            raise ValueError(f"potrzeba {MAX_ATTEMPTS - 1} odstępów między próbami")
        self._model = model
        self._cache_dir = cache_dir
        self._concurrency = concurrency
        self._timeout_s = timeout_s
        self._retry_delays_s = retry_delays_s
        self._progress = progress
        self.usage = BuildUsage()

    def cache_path(self, config: ChunkerConfig) -> Path:
        return self._cache_dir / config.variant / f"{config.config_sha256()}.jsonl"

    def usage_path(self, config: ChunkerConfig) -> Path:
        return self._cache_dir / config.variant / USAGE_FILENAME

    def __call__(
        self, documents: Sequence[SourceDocument], config: ChunkerConfig
    ) -> dict[str, list[Chunk]]:
        if config.variant not in _PROMPT_NAMES:
            raise ValueError(f"wariant {config.variant} nie używa LLM")
        current = prompt_version(_PROMPT_NAMES[config.variant])
        if config.prompt_version != current:
            raise LlmBuildError(
                f"Konfiguracja ma wersję promptu {config.prompt_version}, a plik"
                f" promptu {current}"
            )
        _read_usage_file(self.usage_path(config))  # błąd przed wydaniem tokenów
        self.usage = BuildUsage()
        started = time.perf_counter()
        try:
            if config.variant == "context-v1":
                result = asyncio.run(self._build_context(documents, config))
            else:
                result = asyncio.run(self._build_topics(documents, config))
            self.usage.completed = True
        finally:
            # Także po przerwaniu: wydane tokeny muszą być w kosztach budowy.
            self.usage.duration_s = time.perf_counter() - started
            _record_usage(self.usage_path(config), config, self.usage)
        return result

    async def _build_context(
        self, documents: Sequence[SourceDocument], config: ChunkerConfig
    ) -> dict[str, list[Chunk]]:
        assert config.context_window_chars is not None
        base = _base_config(config)
        chunks_by_doc: dict[str, list[Chunk]] = {}
        requests: dict[str, list[_Request]] = {}
        for document in documents:
            chunks = chunk_document(document.text, base)
            chunks_by_doc[document.doc_id] = chunks
            requests[document.doc_id] = [
                _Request(
                    doc_id=document.doc_id,
                    message=context_message(
                        document.title,
                        context_window(
                            document.text,
                            chunk.start,
                            chunk.end,
                            config.context_window_chars,
                        ),
                        chunk.text,
                    ),
                    schema=ContextOutput,
                    validate=_validate_context,
                )
                for chunk in chunks
            ]
        outputs = await self._resolve(
            [request for found in requests.values() for request in found], config
        )

        result: dict[str, list[Chunk]] = {}
        for doc_id, chunks in chunks_by_doc.items():
            contextual: list[Chunk] = []
            for chunk, request in zip(chunks, requests[doc_id], strict=True):
                output = outputs[self._key(request, config)]
                if output is None:
                    self.usage.fallbacks += 1
                    contextual.append(chunk)
                else:
                    contextual.append(replace(chunk, context=output["context"]))
            result[doc_id] = contextual
        return result

    async def _build_topics(
        self, documents: Sequence[SourceDocument], config: ChunkerConfig
    ) -> dict[str, list[Chunk]]:
        assert config.max_document_chars is not None
        requests: dict[str, _Request] = {
            document.doc_id: _Request(
                doc_id=document.doc_id,
                message=topics_message(document.text),
                schema=TopicsOutput,
                validate=_topics_validator(len(document.text.split("\n"))),
            )
            for document in documents
            if document.text.strip() and len(document.text) <= config.max_document_chars
        }
        outputs = await self._resolve(list(requests.values()), config)

        base = _base_config(config)
        result: dict[str, list[Chunk]] = {}
        for document in documents:
            if not document.text.strip():
                result[document.doc_id] = []
                continue
            request = requests.get(document.doc_id)
            output = None if request is None else outputs[self._key(request, config)]
            if output is None:
                self.usage.fallbacks += 1
                result[document.doc_id] = chunk_document(document.text, base)
                continue
            boundaries = TopicsOutput.model_validate(output).boundaries
            result[document.doc_id] = chunk_segments(
                document.text, _topic_pieces(document.text, boundaries), config
            )
        return result

    def _key(self, request: _Request, config: ChunkerConfig) -> CacheKey:
        assert config.llm_model is not None and config.prompt_version is not None
        return (
            request.doc_id,
            request.input_sha256,
            config.llm_model,
            config.prompt_version,
        )

    async def _resolve(
        self, requests: Sequence[_Request], config: ChunkerConfig
    ) -> dict[CacheKey, dict[str, Any] | None]:
        """Wyniki z pamięci podręcznej, a brakujące z modelu.

        Zapytania o tym samym kluczu są wysyłane raz: inaczej budowa z pamięci
        podręcznej mogłaby dać inny wynik niż pierwsza.
        """
        cache = _Cache(self.cache_path(config))
        unique = {self._key(request, config): request for request in requests}
        outputs: dict[CacheKey, dict[str, Any] | None] = {}
        pending: dict[CacheKey, _Request] = {}
        for key, request in unique.items():
            if key not in cache.entries:
                pending[key] = request
                continue
            stored = cache.entries[key]
            if stored is not None:
                stored = _checked(request, stored)
                if stored is None:
                    pending[key] = request  # wpis nie przechodzi walidacji
                    continue
            outputs[key] = stored
            self.usage.cache_hits += 1

        system = load_prompt(_PROMPT_NAMES[config.variant])
        semaphore = asyncio.Semaphore(self._concurrency)
        done = 0

        async def run(key: CacheKey, request: _Request) -> None:
            nonlocal done
            async with semaphore:
                output, spent = await self._ask(system, request)
                cache.append(
                    key,
                    output,
                    calls=spent.calls,
                    input_tokens=spent.input_tokens,
                    output_tokens=spent.output_tokens,
                )
            outputs[key] = output
            done += 1
            if self._progress is not None:
                self._progress(done, len(pending))

        try:
            # Pierwszy błąd anuluje pozostałe zadania; zapisane wyniki zostają.
            async with asyncio.TaskGroup() as group:
                for key, request in pending.items():
                    group.create_task(run(key, request))
        except BaseExceptionGroup as failures:
            raise failures.exceptions[0] from failures
        return outputs

    async def _ask(
        self, system: str, request: _Request
    ) -> tuple[dict[str, Any] | None, BuildUsage]:
        """Do `MAX_ATTEMPTS` prób; `None` po niepoprawnej ostatniej odpowiedzi.

        Błąd sieci albo limitu w ostatniej próbie i każdy inny błąd API przerywają
        budowę, żeby awaria dostawcy nie stała się trwałym fallbackiem.
        """
        spent = BuildUsage()
        messages = [
            SystemMessage(content=system),
            HumanMessage(content=request.message),
        ]
        for attempt in range(1, MAX_ATTEMPTS + 1):
            spent.calls += 1
            self.usage.calls += 1
            try:
                runnable = self._model.with_structured_output(
                    request.schema, strict=True, include_raw=True
                )
                async with asyncio.timeout(self._timeout_s):
                    response: Any = await runnable.ainvoke(messages)
            except _TRANSIENT_ERRORS as exc:
                if attempt == MAX_ATTEMPTS:
                    raise _build_error(request, exc) from exc
                await asyncio.sleep(self._retry_delays_s[attempt - 1])
                continue
            except _INVALID_RESPONSE_ERRORS as exc:
                completion = getattr(exc, "completion", None)
                usage = getattr(completion, "usage", None)
                self._count_tokens(
                    spent,
                    getattr(usage, "prompt_tokens", None),
                    getattr(usage, "completion_tokens", None),
                )
                continue
            except Exception as exc:
                raise _build_error(request, exc) from exc

            metadata = getattr(response["raw"], "usage_metadata", None) or {}
            self._count_tokens(
                spent, metadata.get("input_tokens"), metadata.get("output_tokens")
            )
            if response["parsed"] is not None:
                output = _checked(request, response["parsed"])
                if output is not None:
                    return output, spent
        return None, spent

    def _count_tokens(
        self, spent: BuildUsage, input_tokens: int | None, output_tokens: int | None
    ) -> None:
        if input_tokens is None or output_tokens is None:
            self.usage.calls_without_usage += 1
            return
        for usage in (spent, self.usage):
            usage.input_tokens += input_tokens
            usage.output_tokens += output_tokens


def _checked(request: _Request, raw: object) -> dict[str, Any] | None:
    try:
        parsed = request.schema.model_validate(raw)
    except ValidationError:
        return None
    return request.validate(parsed)


def _build_error(request: _Request, exc: Exception) -> LlmBuildError:
    return LlmBuildError(
        f"Wywołanie modelu dla dokumentu {request.doc_id} nie powiodło się:"
        f" {type(exc).__name__}: {exc}. Uruchom budowę ponownie: zapisane wyniki są"
        " w pamięci podręcznej."
    )
