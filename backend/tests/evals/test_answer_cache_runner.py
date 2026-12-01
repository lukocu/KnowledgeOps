"""Tryby cache i CLI na stubach: bez bazy, sieci i płatnych wywołań."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

import pytest
from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langchain_core.runnables import Runnable, RunnableLambda

from app.answering.graph import build_answer_graph
from app.answering.schemas import ConflictCheckOutput, DraftClaim, DraftOutput
from app.db import AsyncPool
from app.evals import answer_cache_protocol as protocol
from app.evals import answer_cache_runner as runner
from app.evals.answer_cache import (
    ARMS,
    ActiveChunk,
    Arm,
    CacheArm,
    CacheRequest,
    CorpusState,
    SourceVersion,
    _PerCallUsage,
    build_context_version,
    constraints_match,
    text_sha256,
)
from app.evals.answer_cache_dataset import (
    AnswerCacheDataset,
    Passage,
    Scenario,
    load_dataset,
)
from app.retrieval import EmbedQueryFn
from app.settings import Settings
from tests.evals.test_answer_cache_protocol import backends, limits

DATASET = load_dataset()
SOURCE_CHANGE = "dev-odm-source-change"
INDEX_CHANGE = "dev-qradar-index-change"
QUESTION = "How do I set the pool?"
SIMILAR = "How should I set the pool?"


def find_scenario(scenario_id: str) -> Scenario:
    return next(s for s in DATASET.scenarios if s.scenario_id == scenario_id)


class Corpus(runner.FixtureCorpus):
    """Fixture z przełącznikami awarii stanu i odczytu cytatów."""

    state_available = True
    tamper_reads = False

    async def read_state(self) -> CorpusState:
        if not self.state_available:
            raise RuntimeError("brak stanu")
        return await super().read_state()

    async def read_chunk(self, chunk_id: str) -> ActiveChunk | None:
        chunk = await super().read_chunk(chunk_id)
        if chunk is None or not self.tamper_reads:
            return chunk
        # Ten sam stan źródeł w kluczu, ale cytatu nie da się już potwierdzić.
        return ActiveChunk(
            chunk.chunk_id,
            chunk.chunk_set_id,
            chunk.snapshot_id,
            chunk.doc_id,
            "X" + chunk.text,
        )


class Model(runner.StubChatModel):
    """Stub z haczykiem na zdarzenia podczas wykonania grafu."""

    mode: str = "answer"
    claim_text: str = "Teza"

    def _draft(self, human: str) -> DraftOutput:
        corpus = cast(Corpus, self.corpus)
        chunk_id, passage = corpus.active_chunks()[0]
        claim = DraftClaim(
            text=self.claim_text, code=None, chunk_id=chunk_id, quote=passage.text[:20]
        )
        if self.mode == "abstain":
            return DraftOutput(claims=[])
        if self.mode == "fail":
            raise RuntimeError("awaria modelu")
        if self.mode == "incomplete":
            missing = claim.model_copy(update={"quote": "nie ma takiego cytatu"})
            return DraftOutput(claims=[claim, missing])
        if self.mode == "change_during_request":
            corpus.apply_revision("r2")
        if self.mode == "conflict":
            return DraftOutput(
                claims=[
                    DraftClaim(
                        text=f"Teza {number}",
                        code=None,
                        chunk_id=found,
                        quote=other.text[:20],
                    )
                    for number, (found, other) in enumerate(corpus.active_chunks())
                ]
            )
        return DraftOutput(claims=[claim])

    def with_structured_output(
        self, schema: Any, *, strict: bool | None = None, **kwargs: Any
    ) -> Runnable[LanguageModelInput, Any]:
        if schema is ConflictCheckOutput and self.mode == "conflict":
            return RunnableLambda(
                lambda _: ConflictCheckOutput(
                    reasoning="stub",
                    has_conflict=True,
                    scope_relation="same_scope",
                    side_a_claim_indices=[0],
                    side_b_claim_indices=[1],
                    conflicting_doc_ids=[],
                    summary=None,
                    comparison=None,
                    refine_hint=None,
                )
            )
        return super().with_structured_output(schema, strict=strict, **kwargs)


def make_arm(
    arm: Arm,
    *,
    dataset: AnswerCacheDataset = DATASET,
    scenario: Scenario | None = None,
    embed_fn: EmbedQueryFn | None = None,
    threshold: float = 0.6,
    settings: Settings | None = None,
    clock: Any = None,
) -> tuple[CacheArm, Corpus, Model]:
    found = scenario or find_scenario(SOURCE_CHANGE)
    corpus = Corpus(dataset, found)
    model = Model(corpus=corpus, facts={})
    active = settings or runner.stub_settings(dataset)
    options: dict[str, Any] = {} if clock is None else {"clock": clock}
    cache = CacheArm(
        arm=arm,
        graph=build_answer_graph(
            chat_model=model, pool=cast(AsyncPool, corpus), settings=active
        ),
        view=corpus,
        settings=active,
        embed_fn=embed_fn or runner.stub_embed,
        threshold=threshold,
        **options,
    )
    return cache, corpus, model


def request(
    question: str = QUESTION,
    *,
    request_id: str = "q1",
    session: str = "session-a",
    language: str = "en",
    response_context: dict[str, str] | None = None,
) -> CacheRequest:
    return CacheRequest(request_id, question, session, language, response_context or {})


def constant_embed(vector: Sequence[float] = (1.0, 0.0)) -> EmbedQueryFn:
    async def embed(_: str) -> list[float]:
        return list(vector)

    return embed


@pytest.mark.anyio
@pytest.mark.parametrize("arm", ["exact", "semantic"])
async def test_repeat_hits_and_returns_original_source(arm: Arm) -> None:
    cache, _, _ = make_arm(arm)
    first = await cache.serve(request(request_id="q1"))
    second = await cache.serve(request(request_id="q2"))
    assert (first.decision, first.store_status) == ("miss", "stored")
    assert (second.decision, second.answer_source) == ("hit_exact", "cache")
    assert second.source_request_id == "q1"
    assert second.answer == first.answer
    assert second.context_key == first.context_key
    assert second.usage.chat_calls == 0
    assert first.usage.chat_calls == 2


@pytest.mark.anyio
async def test_baseline_never_reuses_nor_computes_context() -> None:
    cache, _, _ = make_arm("no_cache")
    for number in range(2):
        served = await cache.serve(request(request_id=f"q{number}"))
        assert (served.decision, served.answer_source) == ("bypass", "fresh")
        assert served.context_version is None
        assert served.usage.cache_embedding_calls == 0
    assert cache.size == 0


@pytest.mark.anyio
async def test_exact_arm_ignores_similar_text() -> None:
    cache, _, _ = make_arm("exact", embed_fn=constant_embed())
    await cache.serve(request(QUESTION))
    served = await cache.serve(request(QUESTION + " ", request_id="q2"))
    assert (served.decision, served.reason) == ("miss", "no_exact_match")
    assert served.usage.cache_embedding_calls == 0


@pytest.mark.anyio
async def test_each_arm_has_a_private_empty_cache() -> None:
    first, corpus, _ = make_arm("exact")
    await first.serve(request())
    second, _, _ = make_arm("exact")
    assert second.size == 0
    assert (await second.serve(request())).decision == "miss"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "changed",
    [
        {"session": "session-b"},
        {"language": "pl"},
        {"response_context": {"audience": "admin"}},
    ],
)
async def test_request_context_isolates_entries(changed: dict[str, Any]) -> None:
    cache, _, _ = make_arm("semantic", embed_fn=constant_embed())
    first = await cache.serve(request())
    served = await cache.serve(request(request_id="q2", **changed))
    assert (served.decision, served.reason) == ("miss", "no_candidates")
    assert served.context_key != first.context_key


def test_context_key_covers_sources_index_and_configuration() -> None:
    base_settings = runner.stub_settings(DATASET)
    state = CorpusState(
        sources=(SourceVersion(chunk_set_id=DATASET.chunk_set_id, content_sha256="a"),),
        index_version="v1",
        chunk_set_state_sha256="s",
    )

    def key(found: CorpusState = state, **settings: Any) -> str:
        version = build_context_version(
            request(), found, base_settings.model_copy(update=settings)
        )
        assert version is not None
        return version.key

    changed_content = CorpusState(
        (SourceVersion(chunk_set_id=DATASET.chunk_set_id, content_sha256="b"),),
        "v1",
        "s",
    )
    keys = [
        key(),
        key(changed_content),
        key(CorpusState(state.sources, "v2", "s")),
        key(CorpusState(state.sources, "v1", "t")),
        key(answer_k=4),
        key(retrieval_method="hybrid"),
        key(chat_model="other"),
        key(chat_reasoning_effort="high"),
    ]
    assert len(set(keys)) == len(keys)


@pytest.mark.parametrize(
    "state",
    [
        None,
        CorpusState((), "v1", "s"),
        CorpusState((SourceVersion(chunk_set_id="x", content_sha256="a"),), "v1", "s"),
        CorpusState(
            (SourceVersion(chunk_set_id=DATASET.chunk_set_id, content_sha256="a"),),
            None,
            "s",
        ),
        CorpusState(
            (SourceVersion(chunk_set_id=DATASET.chunk_set_id, content_sha256="a"),),
            "v1",
            "",
        ),
    ],
)
def test_incomplete_or_inconsistent_version_has_no_key(
    state: CorpusState | None,
) -> None:
    assert (
        build_context_version(request(), state, runner.stub_settings(DATASET)) is None
    )


@pytest.mark.anyio
async def test_unavailable_version_forces_fresh_execution() -> None:
    cache, corpus, _ = make_arm("exact")
    await cache.serve(request())
    corpus.state_available = False
    served = await cache.serve(request(request_id="q2"))
    assert (served.decision, served.reason) == ("miss", "context_unavailable")
    assert served.store_status == "not_stored:context_unavailable"
    assert (served.status, served.answer_source) == ("answered", "fresh")


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("scenario_id", "store_status"),
    [
        # Inny tekst niż ten, który dostał retrieval.
        (SOURCE_CHANGE, "not_stored:retrieval_state_mismatch"),
        # Ten sam tekst, nowa wersja indeksu.
        (INDEX_CHANGE, "not_stored:context_changed"),
    ],
)
async def test_state_change_during_request_is_not_stored(
    scenario_id: str, store_status: str
) -> None:
    cache, _, model = make_arm("exact", scenario=find_scenario(scenario_id))
    model.mode = "change_during_request"
    served = await cache.serve(request())
    assert served.status == "answered"
    assert served.store_status == store_status
    assert cache.size == 0


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("mode", "status", "store_status"),
    [
        ("abstain", "abstained", "not_stored:abstained"),
        ("incomplete", "answered", "not_stored:incomplete_answer"),
        ("fail", "failed", "not_stored:execution_failed"),
    ],
)
async def test_refusal_incomplete_and_error_are_never_reused(
    mode: str, status: str, store_status: str
) -> None:
    cache, _, model = make_arm("semantic", embed_fn=constant_embed())
    model.mode = mode
    for number in range(2):
        served = await cache.serve(request(request_id=f"q{number}"))
        assert (served.status, served.store_status) == (status, store_status)
        assert served.answer_source == "fresh"
    assert cache.size == 0


@pytest.mark.anyio
async def test_conflict_is_never_reused() -> None:
    other = Passage(
        passage_id="second",
        doc_id="second-doc",
        ordinal=0,
        title="Second",
        text="Another document gives a different recommendation here.",
        source=None,
        controlled_change=None,
    )
    found = find_scenario(SOURCE_CHANGE)
    first_revision = found.revisions[0].model_copy(
        update={"passage_ids": ["odm-stale", "second"]}
    )
    scenario = found.model_copy(update={"revisions": [first_revision]})
    dataset = DATASET.model_copy(update={"passages": [*DATASET.passages, other]})
    cache, _, model = make_arm("exact", dataset=dataset, scenario=scenario)
    model.mode = "conflict"
    served = await cache.serve(request())
    assert served.status == "conflicting"
    assert served.store_status == "not_stored:conflicting"
    assert cache.size == 0


@pytest.mark.anyio
async def test_retrieval_fallback_is_not_stored() -> None:
    settings = runner.stub_settings(DATASET).model_copy(
        update={"retrieval_method": "hybrid", "embedding_base_url": None}
    )
    cache, _, _ = make_arm("exact", settings=settings)
    served = await cache.serve(request())
    assert served.status == "answered"
    assert served.retrieval is not None and served.retrieval.method_used == "bm25"
    assert served.store_status == "not_stored:retrieval_fallback"
    assert served.usage.retrieval_embedding_calls == 1
    assert served.usage.metadata_complete is False


@pytest.mark.anyio
async def test_context_version_stores_only_a_hash_of_the_api_address() -> None:
    address = "https://user:secret@example.test/v1?key=secret"
    settings = runner.stub_settings(DATASET).model_copy(
        update={"openai_base_url": address}
    )
    cache, _, _ = make_arm("exact", settings=settings)
    served = await cache.serve(request())
    assert served.context_version is not None
    assert served.context_version.model["chat_base_url_sha256"] == text_sha256(address)
    assert "secret" not in served.model_dump_json()


@pytest.mark.parametrize(
    ("usages", "complete"),
    [([True, True], True), ([True, False], False)],
)
def test_partial_token_metadata_is_not_reported_as_complete(
    usages: list[bool], complete: bool
) -> None:
    handler = _PerCallUsage()
    for reported in usages:
        message = AIMessage(
            content="ok",
            usage_metadata=(
                {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}
                if reported
                else None
            ),
            response_metadata={"model_name": "stub"},
        )
        handler.on_llm_end(LLMResult(generations=[[ChatGeneration(message=message)]]))
    assert handler.incomplete is not complete


def test_failed_model_call_makes_token_metadata_incomplete() -> None:
    handler = _PerCallUsage()
    handler.on_llm_error(RuntimeError("awaria"))
    assert handler.incomplete


@pytest.mark.anyio
async def test_repeated_failures_stop_the_run_without_finishing_it(
    tmp_path: Path,
) -> None:
    settings = runner.stub_settings(DATASET)

    def failing(corpus: Any) -> Model:
        return Model(corpus=corpus, facts={}, mode="fail")

    path = tmp_path / "pilot.json"
    options: dict[str, Any] = {
        "stage": "pilot",
        "dataset": DATASET,
        "settings": settings,
        "config": protocol.effective_config(settings, {"corpus": "fixture"}),
        "provider": runner.FixtureProvider(DATASET),
        "limits": limits(),
        "output": path,
        "run_id": "pilot-test",
        "threshold": protocol.PILOT_PROVISIONAL_THRESHOLD,
        "approximate_hits": True,
    }
    working = backends(DATASET)
    broken = runner.MeasuredBackends(
        chat_model=failing,
        embed_fn=working.embed_fn,
        judge_model=working.judge_model,
    )
    with pytest.raises(protocol.ProtocolError, match="z rzędu: 3"):
        await runner.run_measured(backends=broken, **options)
    stopped = runner.load_measured(path)
    assert stopped.finished_at is None and stopped.rows == []
    assert len(stopped.discarded_rows) == 3 and stopped.pending is None

    resumed = await runner.run_measured(backends=working, resume=True, **options)
    assert resumed.finished_at is not None and resumed.problems == []
    assert all(r.request.status != "failed" for r in resumed.rows)


@pytest.mark.anyio
@pytest.mark.parametrize("arm", ["exact", "semantic"])
async def test_unverifiable_citation_forces_fresh_execution(arm: Arm) -> None:
    cache, corpus, _ = make_arm(arm)
    await cache.serve(request())
    corpus.tamper_reads = True
    served = await cache.serve(request(request_id="q2"))
    assert (served.decision, served.reason) == ("miss", "unverifiable_citation")
    assert served.answer_source == "fresh"
    assert served.usage.chat_calls > 0


@pytest.mark.anyio
async def test_semantic_hit_and_below_threshold() -> None:
    cache, _, _ = make_arm("semantic", embed_fn=constant_embed())
    await cache.serve(request(QUESTION))
    served = await cache.serve(request(SIMILAR, request_id="q2"))
    assert (served.decision, served.similarity) == ("hit_semantic", 1.0)
    assert served.source_request_id == "q1"
    assert served.usage.cache_embedding_calls == 1

    async def orthogonal(text: str) -> list[float]:
        return [1.0, 0.0] if text == QUESTION else [0.0, 1.0]

    cache, _, _ = make_arm("semantic", embed_fn=orthogonal)
    await cache.serve(request(QUESTION))
    served = await cache.serve(request(SIMILAR, request_id="q2"))
    assert (served.decision, served.reason) == ("miss", "below_threshold")
    assert served.candidate_request_id == "q1"


@pytest.mark.anyio
async def test_constraint_mismatch_overrides_high_similarity() -> None:
    cache, _, _ = make_arm("semantic", embed_fn=constant_embed())
    await cache.serve(request("How do I configure version 6.1?"))
    served = await cache.serve(
        request("How do I configure version 6.0?", request_id="q2")
    )
    assert (served.decision, served.reason) == ("miss", "constraint_mismatch")


@pytest.mark.anyio
async def test_tie_between_different_answers_forces_fresh_execution() -> None:
    cache, _, model = make_arm("semantic", embed_fn=constant_embed())
    # Różne wersje wymuszają świeży RAG, więc powstają dwa wpisy o tym samym
    # wektorze i różnych odpowiedziach.
    for number in (1, 2):
        model.claim_text = f"Teza {number}"
        stored = await cache.serve(
            request(
                f"Which setting applies to version {number}?", request_id=f"{number}"
            )
        )
        assert stored.store_status == "stored"
    served = await cache.serve(
        request("Which setting applies to version 3?", request_id="3")
    )
    assert (served.decision, served.reason) == ("miss", "ambiguous_tie")


@pytest.mark.anyio
async def test_embedding_error_falls_back_and_is_called_once() -> None:
    failing = False

    async def embed(_: str) -> list[float]:
        if failing:
            raise RuntimeError("embedder niedostępny")
        return [1.0, 0.0]

    cache, _, _ = make_arm("semantic", embed_fn=embed)
    await cache.serve(request(QUESTION))
    failing = True
    served = await cache.serve(request(SIMILAR, request_id="q2"))
    assert (served.decision, served.reason) == ("miss", "embedding_error")
    assert served.embedding_error == "RuntimeError"
    assert served.store_status == "stored_exact_only"
    assert served.usage.cache_embedding_calls == 1
    assert (await cache.serve(request(SIMILAR, request_id="q3"))).decision == (
        "hit_exact"
    )


@pytest.mark.anyio
async def test_clock_covers_cache_work() -> None:
    now = 0.0

    def clock() -> float:
        return now

    async def slow_embed(_: str) -> list[float]:
        nonlocal now
        now += 2.0
        return [1.0, 0.0]

    cache, _, _ = make_arm("semantic", embed_fn=slow_embed, clock=clock)
    stored = await cache.serve(request(QUESTION))  # embedding przy zapisie
    hit = await cache.serve(request(SIMILAR, request_id="q2"))
    assert (stored.latency_ms, hit.latency_ms) == (2000.0, 2000.0)


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        ("Why does 10.5FP7 change it?", "Why is it changed by 10.5FP7?", True),
        ("Which bound until 10.5FP6?", "Which bound until 10.5FP7?", False),
        ("Which pack shows AUTOMATIC(12)?", "Which pack shows AUTOMATIC(16)?", False),
        ("How do I log GC on Solaris?", "How do I log GC on HP-UX?", False),
        ("Which can I install?", "Which can I not install?", False),
        ("Why can't it connect?", "Why can it connect?", False),
        ("Can an HSM box export keys?", "Can a non-HSM box export keys?", False),
    ],
)
def test_explicit_constraints(first: str, second: str, expected: bool) -> None:
    assert constraints_match(first, second) is expected


async def smoke(tmp_path: Path) -> runner.RunArtifact:
    return await runner.run_smoke(
        dataset=DATASET, output=tmp_path / "smoke.json", run_id="smoke-test"
    )


@pytest.mark.anyio
async def test_smoke_runs_the_same_requests_in_all_arms(tmp_path: Path) -> None:
    artifact = await smoke(tmp_path)
    assert artifact.problems == []
    planned = [step.step_id for s in DATASET.scenarios for step in s.steps]
    for arm in ARMS:
        assert [r.request.request_id for r in artifact.rows if r.arm == arm] == planned
    saved = json.loads((tmp_path / "smoke.json").read_text(encoding="utf-8"))
    assert runner.RunArtifact.model_validate(saved) == artifact
    assert saved["manifest_sha256"] == DATASET.sha256()
    assert saved["finished_at"] and "nie są wynikami ewaluacji" in saved["notice"]
    for row in artifact.rows:
        assert row.observation.context_version is not None
        assert row.request.latency_ms >= 0
        assert row.request.source_request_id
        assert row.request.answer is not None
    decisions = {(row.arm, row.request.decision) for row in artifact.rows}
    assert {("exact", "hit_exact"), ("semantic", "hit_semantic")} <= decisions
    # Każde ramię zajmuje każdą pozycję w kolejności.
    for arm in ARMS:
        assert {p.arm_order.index(arm) for p in artifact.plan} == {0, 1, 2}


@pytest.mark.anyio
@pytest.mark.parametrize("arm", ARMS)
async def test_source_and_index_changes_reach_the_graph(
    tmp_path: Path, arm: Arm
) -> None:
    artifact = await smoke(tmp_path)
    rows = {r.request.request_id: r for r in artifact.rows if r.arm == arm}
    for scenario_id, content_changes in ((SOURCE_CHANGE, True), (INDEX_CHANGE, False)):
        before = rows[f"{scenario_id}-01"].observation
        after_row = rows[f"{scenario_id}-02"]
        after = after_row.observation
        assert after_row.request.answer_source == "fresh"
        assert before.retrieval_state is not None
        assert after.retrieval_state is not None
        assert after.fresh_evidence_reachable is True
        assert before.context_key != after.context_key
        changed = (
            before.retrieval_state.chunk_sha256 != after.retrieval_state.chunk_sha256
        )
        assert changed is content_changes
        assert before.retrieval_state.chunk_sha256.keys() == (
            after.retrieval_state.chunk_sha256.keys()
        )
        assert (
            before.retrieval_state.index_version != after.retrieval_state.index_version
        ) is not content_changes


@pytest.mark.anyio
async def test_artifact_check_reports_missing_rows_and_forbidden_hits(
    tmp_path: Path,
) -> None:
    artifact = await smoke(tmp_path)
    forged = []
    for row in artifact.rows:
        if row.arm == "exact" and row.request.request_id == f"{SOURCE_CHANGE}-02":
            served = row.request.model_copy(
                update={"answer_source": "cache", "decision": "hit_exact"}
            )
            row = row.model_copy(update={"request": served})
        forged.append(row)
    problems = runner.check_artifact(
        artifact.model_copy(update={"rows": forged[1:]}), DATASET
    )
    assert any("różnią się od planu" in p for p in problems)
    assert any("trafienie w kategorii source_change" in p for p in problems)


def test_cli_smoke_and_validate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ["smoke", "--output-dir", str(tmp_path), "--run-id", "cli"]
    assert runner.main(arguments) == 0
    assert (tmp_path / "cli.json").is_file()
    # Istniejącego artefaktu nie wolno nadpisać.
    assert runner.main(arguments) == 1
    assert runner.main(["validate", "--review"]) == 0
    assert "Manifest poprawny" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("arguments", "code", "message"),
    [
        (["pilot"], 2, "Nie wykonano żadnego wywołania"),
        (["plan", "--stage", "run"], 0, "Nie wykonano żadnego wywołania"),
        (["run", "--protocol", "missing.json"], 1, "brak zamrożonego protokołu"),
    ],
)
def test_cli_paid_modes_stop_before_any_call(
    arguments: list[str],
    code: int,
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("bez zgody nie wolno tworzyć klientów ani baz")

    monkeypatch.setattr(runner, "database_provider", forbidden)
    monkeypatch.setattr(runner, "real_backends", forbidden)
    assert runner.main(arguments) == code
    captured = capsys.readouterr()
    assert message in captured.out + captured.err
