"""Warianty chunkera z LLM na atrapie modelu: bez sieci i bez prawdziwego dostawcy."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import openai
import psycopg
import pytest
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from psycopg import AsyncConnection
from pydantic import BaseModel

from app.answering.nodes import quote_check
from app.answering.schemas import DraftClaim
from app.retrieval import retrieve, search_bm25
from app.techqa.chunking import (
    Chunk,
    ChunkerConfig,
    ChunkerVariant,
    SourceDocument,
    chunk_document,
)
from app.techqa.importer import import_snapshot
from app.techqa.llm_chunking import (
    ContextOutput,
    LlmBuildError,
    LlmChunkBuilder,
    TopicBoundary,
    TopicsOutput,
    context_window,
    llm_chunker_config,
)
from app.techqa.parse import parse_document
from app.techqa.search import Method, search_chunks
from tests.embedding_helpers import FakeEmbedder, build_fake_embeddings, fake_vector
from tests.techqa.helpers import CHUNK_SET_ID, build_snapshot, fixture_paths

MODEL_NAME = "model-testowy"
# Słowa, których nie ma w żadnej fiksturze: trafienie może pochodzić tylko z kontekstu.
MARKER = "quasarflamingo"
INPUT_TOKENS = 11
OUTPUT_TOKENS = 7

# Odpowiedź atrapy na (schemat, treść zapytania); wyjątek jest zgłaszany z wywołania.
Responder = Callable[[type[BaseModel], str], object]


class FakeChunkingModel(BaseChatModel):
    """Model, którego `with_structured_output(include_raw=True)` woła `responder`."""

    responder: Responder
    messages: list[str] = []
    delay_s: float = 0.0
    active: int = 0
    max_active: int = 0

    @property
    def _llm_type(self) -> str:
        return "fake-chunking"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise AssertionError("budowa ma używać wyłącznie with_structured_output")

    def with_structured_output(
        self,
        schema: Any,
        *,
        include_raw: bool = False,
        strict: bool | None = None,
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, Any]:
        assert include_raw and strict is True

        async def respond(messages: LanguageModelInput) -> Any:
            assert isinstance(messages, list)
            last = messages[-1]
            assert isinstance(last, BaseMessage)
            human = str(last.content)
            self.messages.append(human)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                await asyncio.sleep(self.delay_s)
                parsed = self.responder(schema, human)
            finally:
                self.active -= 1
            raw = AIMessage(
                content="",
                usage_metadata={
                    "input_tokens": INPUT_TOKENS,
                    "output_tokens": OUTPUT_TOKENS,
                    "total_tokens": INPUT_TOKENS + OUTPUT_TOKENS,
                },
            )
            return {"raw": raw, "parsed": parsed, "parsing_error": None}

        return RunnableLambda(respond)


def _builder(
    model: FakeChunkingModel, cache_dir: Path, *, concurrency: int = 4
) -> LlmChunkBuilder:
    return LlmChunkBuilder(
        model,
        cache_dir=cache_dir,
        concurrency=concurrency,
        retry_delays_s=(0.0, 0.0),
    )


def _good_context(schema: type[BaseModel], message: str) -> object:
    assert schema is ContextOutput
    return ContextOutput(context="  Section of a support document.  ")


def _fixed_context(context: str) -> Responder:
    return lambda schema, message: ContextOutput(context=context)


def _two_topics(schema: type[BaseModel], message: str) -> object:
    assert schema is TopicsOutput
    lines = message.split("\n")
    boundaries = [TopicBoundary(start_line=1, topic="  First \n topic ")]
    if len(lines) > 2:
        boundaries.append(TopicBoundary(start_line=len(lines) // 2 + 1, topic="Second"))
    return TopicsOutput(boundaries=boundaries)


def _connection_error() -> openai.APIConnectionError:
    return openai.APIConnectionError(request=httpx2.Request("POST", "http://test"))


def _sequence(*results: object) -> Responder:
    queue = list(results)

    def respond(schema: type[BaseModel], message: str) -> object:
        result = queue.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    return respond


def _long_document(doc_id: str = "doc") -> SourceDocument:
    paragraphs = [
        f"Paragraph {number} describes step {number} of the procedure. " * 4
        for number in range(30)
    ]
    return SourceDocument(doc_id, "Procedure", "\n\n".join(paragraphs))


def _short_document(doc_id: str = "doc") -> SourceDocument:
    return SourceDocument(doc_id, "Title", "First line.\nSecond line.\nThird line.")


def _assert_offsets(text: str, chunks: list[Chunk], max_chars: int) -> None:
    covered_to = 0
    for index, chunk in enumerate(chunks):
        assert chunk.ordinal == index
        assert text[chunk.start : chunk.end] == chunk.text
        assert 0 < len(chunk.text) <= max_chars
        if chunk.start > covered_to:
            assert not text[covered_to : chunk.start].strip(), "niepokryty tekst"
        covered_to = max(covered_to, chunk.end)
    assert not text[covered_to:].strip(), "niepokryty koniec tekstu"


# --- context-v1 ---------------------------------------------------------------


def test_context_keeps_sections_text_and_offsets(tmp_path: Path) -> None:
    document = _long_document()
    config = llm_chunker_config("context-v1", MODEL_NAME)
    model = FakeChunkingModel(responder=_good_context)
    builder = _builder(model, tmp_path)

    chunks = builder([document], config)[document.doc_id]

    base = chunk_document(document.text, ChunkerConfig())
    assert [(c.ordinal, c.headings, c.start, c.end, c.text) for c in chunks] == [
        (c.ordinal, c.headings, c.start, c.end, c.text) for c in base
    ]
    assert {c.context for c in chunks} == {"Section of a support document."}
    assert chunks[0].search_text == f"{chunks[0].context}\n\n{chunks[0].text}"
    assert len(model.messages) == len(chunks) > 1
    assert all("Title: Procedure" in message for message in model.messages)
    usage = builder.usage
    assert (usage.calls, usage.cache_hits, usage.fallbacks) == (len(chunks), 0, 0)
    assert usage.input_tokens == INPUT_TOKENS * len(chunks)
    assert usage.output_tokens == OUTPUT_TOKENS * len(chunks)
    assert usage.completed


def test_context_window_is_limited_and_contains_chunk() -> None:
    text = "".join(f"{number:06d} " for number in range(5000))

    assert context_window("krótki", 0, 6, 100) == "krótki"
    for start in (0, 17_500, len(text) - 700):
        window = context_window(text, start, start + 700, 12_000)
        assert len(window) == 12_000
        assert text[start : start + 700] in window


@pytest.mark.parametrize("invalid", ["", "   ", "x" * 401, "a\x00b"])
def test_invalid_context_falls_back_after_three_attempts(
    tmp_path: Path, invalid: str
) -> None:
    config = llm_chunker_config("context-v1", MODEL_NAME)
    model = FakeChunkingModel(
        responder=lambda schema, message: ContextOutput(context=invalid)
    )
    builder = _builder(model, tmp_path)

    chunks = builder([_short_document()], config)["doc"]

    assert [chunk.context for chunk in chunks] == [None]
    assert chunks[0].search_text == chunks[0].text
    assert (builder.usage.calls, builder.usage.fallbacks) == (3, 1)
    assert builder.usage.input_tokens == 3 * INPUT_TOKENS

    # Fallback też jest w pamięci podręcznej.
    again = _builder(model, tmp_path)
    assert again([_short_document()], config)["doc"] == chunks
    assert (again.usage.calls, again.usage.cache_hits, again.usage.fallbacks) == (
        0,
        1,
        1,
    )


def test_unparsable_then_valid_response_is_used(tmp_path: Path) -> None:
    model = FakeChunkingModel(
        responder=_sequence(None, ContextOutput(context="x" * 400))
    )
    builder = _builder(model, tmp_path)

    chunks = builder([_short_document()], llm_chunker_config("context-v1", MODEL_NAME))[
        "doc"
    ]

    assert chunks[0].context == "x" * 400
    assert (builder.usage.calls, builder.usage.fallbacks) == (2, 0)


def test_network_errors_are_retried(tmp_path: Path) -> None:
    model = FakeChunkingModel(
        responder=_sequence(
            _connection_error(), TimeoutError(), ContextOutput(context="ok")
        )
    )
    builder = _builder(model, tmp_path)

    chunks = builder([_short_document()], llm_chunker_config("context-v1", MODEL_NAME))[
        "doc"
    ]

    assert chunks[0].context == "ok"
    assert builder.usage.calls == 3


@pytest.mark.parametrize(
    ("errors", "calls"),
    [([_connection_error() for _ in range(3)], 3), ([RuntimeError("401")], 1)],
    ids=["sieć", "inny błąd"],
)
def test_api_failure_aborts_build_without_caching_fallback(
    tmp_path: Path, errors: list[Exception], calls: int
) -> None:
    config = llm_chunker_config("context-v1", MODEL_NAME)
    builder = _builder(FakeChunkingModel(responder=_sequence(*errors)), tmp_path)

    with pytest.raises(LlmBuildError, match="dokumentu doc"):
        builder([_short_document()], config)

    assert not builder.cache_path(config).exists()
    assert (builder.usage.calls, builder.usage.completed) == (calls, False)
    # Zużycie przerwanej budowy jest zapisane.
    usage = json.loads(builder.usage_path(config).read_text(encoding="utf-8"))
    assert usage[config.config_sha256()]["totals"]["calls"] == calls


def test_interrupted_build_resumes_from_cache(tmp_path: Path) -> None:
    config = llm_chunker_config("context-v1", MODEL_NAME)
    documents = [
        SourceDocument("a", "A", "Alpha text."),
        SourceDocument("b", "B", "Beta text."),
    ]

    def fail_on_beta(schema: type[BaseModel], message: str) -> object:
        if "Beta" in message:
            raise RuntimeError("przerwanie")
        return ContextOutput(context="kontekst A")

    failing = FakeChunkingModel(responder=fail_on_beta)
    first = _builder(failing, tmp_path, concurrency=1)
    with pytest.raises(LlmBuildError, match="dokumentu b"):
        first(documents, config)
    # Urwany wiersz po przerwanym zapisie nie psuje pamięci podręcznej.
    with first.cache_path(config).open("a", encoding="utf-8") as handle:
        handle.write('{"doc_id": "b", "input_')

    model = FakeChunkingModel(responder=_good_context)
    second = _builder(model, tmp_path)
    result = second(documents, config)

    assert result["a"][0].context == "kontekst A"
    assert len(model.messages) == 1 and "Beta" in model.messages[0]
    assert (second.usage.calls, second.usage.cache_hits) == (1, 1)
    third = _builder(model, tmp_path)
    assert third(documents, config) == result
    assert (third.usage.calls, third.usage.cache_hits) == (0, 2)


def test_usage_totals_survive_cached_rebuild(tmp_path: Path) -> None:
    config = llm_chunker_config("context-v1", MODEL_NAME)
    model = FakeChunkingModel(responder=_good_context)
    for _ in range(2):
        builder = _builder(model, tmp_path)
        builder([_short_document()], config)

    data = json.loads(builder.usage_path(config).read_text(encoding="utf-8"))
    record = data[config.config_sha256()]
    assert builder.usage_path(config) == tmp_path / "context-v1" / "build-usage.json"
    assert record["totals"]["calls"] == 1
    assert record["totals"]["input_tokens"] == INPUT_TOKENS
    assert record["totals"]["output_tokens"] == OUTPUT_TOKENS
    assert [(run["calls"], run["cache_hits"]) for run in record["runs"]] == [
        (1, 0),
        (0, 1),
    ]


def test_concurrency_is_limited(tmp_path: Path) -> None:
    documents = [SourceDocument(f"d{n}", "T", f"Text {n}.") for n in range(8)]
    model = FakeChunkingModel(responder=_good_context, delay_s=0.01)

    _builder(model, tmp_path, concurrency=3)(
        documents, llm_chunker_config("context-v1", MODEL_NAME)
    )

    assert model.max_active == 3


# --- topics-v1 ----------------------------------------------------------------


def test_topics_split_on_lines_and_keep_offsets(tmp_path: Path) -> None:
    document = SourceDocument(
        "doc", "T", "SYMPTOM\nServer stops.\n\nRESOLUTION\nRestart it."
    )

    def respond(schema: type[BaseModel], message: str) -> object:
        assert message.split("\n")[:2] == ["1| SYMPTOM", "2| Server stops."]
        return TopicsOutput(
            boundaries=[
                TopicBoundary(start_line=1, topic=" Symptom \n of stop "),
                TopicBoundary(start_line=4, topic="Resolution"),
            ]
        )

    config = llm_chunker_config("topics-v1", MODEL_NAME)
    chunks = _builder(FakeChunkingModel(responder=respond), tmp_path)(
        [document], config
    )["doc"]

    _assert_offsets(document.text, chunks, config.max_chars)
    assert [(c.headings, c.text, c.context) for c in chunks] == [
        (("Symptom of stop",), "SYMPTOM\nServer stops.", None),
        (("Resolution",), "RESOLUTION\nRestart it.", None),
    ]
    assert all(chunk.search_text == chunk.text for chunk in chunks)


def test_topics_long_segments_are_split_within_limit(tmp_path: Path) -> None:
    document = _long_document()
    config = llm_chunker_config("topics-v1", MODEL_NAME)
    builder = _builder(FakeChunkingModel(responder=_two_topics), tmp_path)

    chunks = builder([document], config)["doc"]

    _assert_offsets(document.text, chunks, config.max_chars)
    headings = [chunk.headings for chunk in chunks]
    assert headings.count(("First topic",)) > 1
    assert headings.count(("Second",)) > 1
    assert builder.usage.fallbacks == 0
    # Nakładanie nie przechodzi przez granicę tematów.
    second_start = next(c.start for c in chunks if c.headings == ("Second",))
    assert all(c.end <= second_start for c in chunks if c.headings == ("First topic",))


@pytest.mark.parametrize(
    "starts",
    [[], [2], [1, 1], [1, 3, 2], [1, 4], [0, 2]],
    ids=["brak", "nie od 1", "powtórzona", "malejące", "poza zakresem", "zero"],
)
def test_invalid_boundaries_fall_back_to_sections(
    tmp_path: Path, starts: list[int]
) -> None:
    document = _short_document()
    config = llm_chunker_config("topics-v1", MODEL_NAME)
    output = TopicsOutput(
        boundaries=[TopicBoundary(start_line=start, topic="t") for start in starts]
    )
    model = FakeChunkingModel(responder=lambda schema, message: output)
    builder = _builder(model, tmp_path)

    chunks = builder([document], config)["doc"]

    assert chunks == chunk_document(document.text, ChunkerConfig())
    assert (builder.usage.calls, builder.usage.fallbacks) == (3, 1)


def test_too_long_and_empty_documents_do_not_call_model(tmp_path: Path) -> None:
    long_text = "\n\n".join(f"Line {number} of a long log." for number in range(1200))
    assert len(long_text) > 24_000
    documents = [SourceDocument("long", "T", long_text), SourceDocument("e", "T", "")]
    model = FakeChunkingModel(responder=_two_topics)
    builder = _builder(model, tmp_path)

    result = builder(documents, llm_chunker_config("topics-v1", MODEL_NAME))

    assert result["long"] == chunk_document(long_text, ChunkerConfig())
    assert result["e"] == []
    assert model.messages == []
    assert (builder.usage.calls, builder.usage.fallbacks) == (0, 1)


def test_stale_prompt_version_is_rejected(tmp_path: Path) -> None:
    config = ChunkerConfig(
        **{
            **llm_chunker_config("topics-v1", MODEL_NAME).to_dict(),
            "prompt_version": "stara",
        }
    )
    model = FakeChunkingModel(responder=_two_topics)
    with pytest.raises(LlmBuildError, match="wersję promptu"):
        _builder(model, tmp_path)([_short_document()], config)
    assert model.messages == []


# --- import i wyszukiwanie ----------------------------------------------------


@pytest.mark.db
@pytest.mark.parametrize("variant", ["context-v1", "topics-v1"])
def test_rebuild_from_cache_gives_same_state_without_calls(
    conn: psycopg.Connection, tmp_path: Path, variant: ChunkerVariant
) -> None:
    data_dir, manifest = build_snapshot(tmp_path)
    config = llm_chunker_config(variant, MODEL_NAME)
    cache_dir = tmp_path / "cache"
    responder = _good_context if variant == "context-v1" else _two_topics
    model = FakeChunkingModel(responder=responder)
    builder = _builder(model, cache_dir)

    first = import_snapshot(conn, data_dir, manifest, config, build_chunks=builder)

    assert builder.usage.calls == len(model.messages) > 0
    assert first.chunk_set_id.endswith(f"/{variant}")

    def forbidden(schema: type[BaseModel], message: str) -> object:
        raise AssertionError("ponowna budowa nie może wołać modelu")

    unused = FakeChunkingModel(responder=forbidden)
    rebuilt = _builder(unused, cache_dir)
    second = import_snapshot(conn, data_dir, manifest, config, build_chunks=rebuilt)

    assert second.state_sha256 == first.state_sha256
    assert second.comparison == "identyczny"
    assert unused.messages == []
    assert rebuilt.usage.calls == 0
    assert rebuilt.usage.cache_hits == builder.usage.calls
    row = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE substring(d.text FROM"
        " c.start_offset + 1 FOR c.end_offset - c.start_offset) = c.text)"
        " FROM chunks c JOIN documents d"
        " ON d.snapshot_id = c.snapshot_id AND d.doc_id = c.doc_id"
    ).fetchone()
    assert row == (first.chunks, first.chunks)


@pytest.mark.db
def test_context_changes_search_hash_and_state_hash(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    data_dir, manifest = build_snapshot(tmp_path)
    config = llm_chunker_config("context-v1", MODEL_NAME)
    states = []
    for context in ("Pierwszy kontekst.", "Drugi kontekst."):
        model = FakeChunkingModel(responder=_fixed_context(context))
        states.append(
            import_snapshot(
                conn,
                data_dir,
                manifest,
                config,
                build_chunks=_builder(model, tmp_path / context),
            ).state_sha256
        )

    assert states[0] != states[1]
    assert conn.execute(
        "SELECT count(*) FROM chunks WHERE search_sha256 = text_sha256"
        " OR search_sha256 <>"
        " encode(sha256(convert_to(search_text, 'UTF8')), 'hex')"
    ).fetchone() == (0,)


@pytest.mark.db
@pytest.mark.anyio
async def test_context_is_searchable_but_not_quotable(
    conn: psycopg.Connection, temp_database: str, tmp_path: Path
) -> None:
    data_dir, manifest = build_snapshot(tmp_path)
    sections = import_snapshot(conn, data_dir, manifest, ChunkerConfig())
    config = llm_chunker_config("context-v1", MODEL_NAME)
    context = f"Guide about {MARKER} handling."

    def respond(schema: type[BaseModel], message: str) -> object:
        # Kontekst ze znacznikiem dostaje tylko dokument bez nagłówków.
        marked = f"Title: {_fixture_title('no_headings')}\n" in message
        return ContextOutput(context=context if marked else "General note.")

    # `build_chunks` biegnie we własnej pętli zdarzeń, więc poza pętlą testu.
    report = await asyncio.to_thread(
        import_snapshot,
        conn,
        data_dir,
        manifest,
        config,
        None,
        _builder(FakeChunkingModel(responder=respond), tmp_path / "cache"),
    )
    assert report.chunks == sections.chunks

    methods: list[Method] = ["bm25", "fts"]
    for method in methods:
        hits = search_chunks(
            conn, MARKER, method=method, chunk_set_id=report.chunk_set_id, k=50
        )
        assert hits and {hit.doc_id for hit in hits} == {"no_headings"}, method
        assert all(MARKER not in hit.snippet for hit in hits)
        assert not search_chunks(conn, MARKER, method=method, chunk_set_id=CHUNK_SET_ID)

    embedder = FakeEmbedder()
    build_fake_embeddings(conn, [report.chunk_set_id], embedder)
    assert embedder.texts and all("\n\n" in text for text in embedder.texts)
    target_text = next(text for text in embedder.texts if text.startswith(context))

    async def embed(_query: str) -> list[float]:
        return fake_vector(target_text)

    async with await AsyncConnection.connect(temp_database, autocommit=True) as aconn:
        retrieved = await search_bm25(
            aconn, MARKER, chunk_set_id=report.chunk_set_id, k=5
        )
        nearest = await retrieve(
            aconn,
            "dowolne",
            method="vector",
            chunk_set_id=report.chunk_set_id,
            k=1,
            embed_query_fn=embed,
        )

    assert retrieved and nearest
    assert target_text == f"{context}\n\n{nearest[0].text}"
    chunk = retrieved[0]
    assert MARKER not in chunk.text
    claims = [
        DraftClaim(text="z kontekstu", code=None, chunk_id=chunk.chunk_id, quote=q)
        for q in (context, MARKER, chunk.text[:40])
    ]
    quoted, rejected = quote_check(claims, retrieved)
    assert [(r.draft_index, r.reason) for r in rejected] == [
        (0, "quote_not_found"),
        (1, "quote_not_found"),
    ]
    assert [q.draft_index for q in quoted] == [2]


def _fixture_title(name: str) -> str:
    path = next(path for path in fixture_paths() if path.stem == name)
    return parse_document(path.read_text(encoding="utf-8")).title
