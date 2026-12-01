"""Izolowane bazy S-14 z prawdziwym wyszukiwaniem SQL; modele to stuby.

`temp_database` gra tu rolę bazy aplikacji: obok niej powstają bazy
eksperymentu, a w niej samej nie może pojawić się żadna tabela.
"""

import math
from pathlib import Path

import psycopg
import pytest

from app.answering import nodes
from app.evals import answer_cache_protocol as protocol
from app.evals import answer_cache_runner as runner
from app.evals.answer_cache_corpus import DATABASE_PREFIX, DatabaseCorpusProvider
from app.evals.answer_cache_dataset import load_dataset
from app.settings import Settings
from tests.evals.test_answer_cache_protocol import StubJudge, limits

pytestmark = [pytest.mark.db, pytest.mark.anyio]

DATASET = load_dataset()
SOURCE_CHANGE = "dev-odm-source-change"
INDEX_CHANGE = "dev-qradar-index-change"


async def embed(text: str) -> list[float]:
    """Stubowy wektor dopełniony do wymiaru kolumny."""
    vector = await runner.stub_embed(text)
    if not math.hypot(*vector):
        vector[0] = 1.0
    return [*vector, *([0.0] * (1024 - len(vector)))]


def embed_documents(texts: list[str]) -> list[list[float]]:
    return [
        [*([0.0] * 256), *([1.0 / math.sqrt(768)] * 768)] for _ in range(len(texts))
    ]


def isolated_names(url: str) -> set[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT datname FROM pg_database WHERE starts_with(datname, %s)",
            (DATABASE_PREFIX,),
        ).fetchall()
    return {str(row[0]) for row in rows}


def database_settings(method: str, url: str) -> Settings:
    return runner.stub_settings(DATASET).model_copy(
        update={"retrieval_method": method, "database_url": url}
    )


@pytest.mark.parametrize("method", ["bm25", "hybrid"])
async def test_pilot_on_isolated_databases(
    method: str,
    temp_database: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(nodes, "make_query_embedder", lambda _: embed)
    settings = database_settings(method, temp_database)
    provider = DatabaseCorpusProvider(
        dataset=DATASET,
        settings=settings,
        base_url=temp_database,
        embed_documents_fn=embed_documents,
    )
    before = isolated_names(temp_database)
    environment = await provider.environment()
    assert environment["corpus"] == "isolated_database"
    assert set(environment["extensions"]) == {"pg_search", "vector"}
    facts = runner.stub_facts(DATASET)
    artifact = await runner.run_measured(
        stage="pilot",
        dataset=DATASET,
        settings=settings,
        config=protocol.effective_config(settings, environment),
        provider=provider,
        backends=runner.MeasuredBackends(
            chat_model=lambda corpus: runner.StubChatModel(corpus=corpus, facts=facts),
            embed_fn=embed,
            judge_model=StubJudge(calls=[]),
        ),
        limits=limits(),
        output=tmp_path / "pilot.json",
        run_id="pilot-db",
        threshold=protocol.PILOT_PROVISIONAL_THRESHOLD,
        approximate_hits=True,
    )
    assert artifact.problems == []
    assert artifact.status_mismatches == []
    assert len(artifact.rows) == 66
    assert "niższe niż na pełnym korpusie" in artifact.corpus_notice
    if method == "hybrid":
        # Każdy fragment kodowany raz na przebieg, wspólnie dla ramion.
        assert artifact.corpus_embedding_calls == 6
    else:
        assert artifact.corpus_embedding_calls == 0

    rows = {(r.arm, r.request.request_id): r for r in artifact.rows}
    for arm in ("no_cache", "exact", "semantic"):
        for scenario_id, content_changes in (
            (SOURCE_CHANGE, True),
            (INDEX_CHANGE, False),
        ):
            first = rows[arm, f"{scenario_id}-01"]
            second = rows[arm, f"{scenario_id}-02"]
            assert second.request.answer_source == "fresh"
            old = first.observation.context_version
            new = second.observation.context_version
            assert old is not None and new is not None
            used = first.observation.retrieval_state
            used_after = second.observation.retrieval_state
            assert used is not None and used_after is not None
            assert used.chunk_sha256.keys() == used_after.chunk_sha256.keys()
            assert (used.chunk_sha256 != used_after.chunk_sha256) is content_changes
            assert (old.sources != new.sources) is content_changes
            assert (old.index_version != new.index_version) is not content_changes
        repeat = rows[arm, f"{SOURCE_CHANGE}-03"].request
        assert repeat.decision == ("bypass" if arm == "no_cache" else "hit_exact")
    assert isolated_names(temp_database) == before
    with psycopg.connect(temp_database) as conn:
        tables = conn.execute(
            "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"
        ).fetchone()
    assert tables == (0,)


async def test_collect_reaches_all_calibration_evidence(
    temp_database: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nowe fragmenty ładują się do bazy, a retrieval podaje wszystkie dowody."""
    monkeypatch.setattr(nodes, "make_query_embedder", lambda _: embed)
    settings = database_settings("hybrid", temp_database)
    provider = DatabaseCorpusProvider(
        dataset=DATASET,
        settings=settings,
        base_url=temp_database,
        embed_documents_fn=embed_documents,
    )
    facts = runner.stub_facts(DATASET)
    before = isolated_names(temp_database)
    path = tmp_path / "collect.json"
    artifact = await runner.run_measured(
        stage="collect",
        dataset=DATASET,
        settings=settings,
        config=protocol.effective_config(settings, await provider.environment()),
        provider=provider,
        backends=runner.MeasuredBackends(
            chat_model=lambda corpus: runner.StubChatModel(corpus=corpus, facts=facts),
            embed_fn=embed,
            judge_model=StubJudge(calls=[]),
        ),
        limits=limits(),
        output=path,
        run_id="collect-db",
        threshold=None,
        approximate_hits=False,
    )
    assert artifact.problems == []
    assert artifact.status_mismatches == []
    assert len(artifact.rows) == 50
    assert all(r.observation.fresh_evidence_reachable for r in artifact.rows)
    assert artifact.spend.judge_calls == 0
    assert len(runner.calibration_from_artifact(path, DATASET).table) == 30
    assert isolated_names(temp_database) == before


async def test_state_hashes_actual_content_and_database_is_dropped_on_error(
    temp_database: str,
) -> None:
    settings = database_settings("bm25", temp_database)
    provider = DatabaseCorpusProvider(
        dataset=DATASET,
        settings=settings,
        base_url=temp_database,
        embed_documents_fn=None,
    )
    scenario = next(s for s in DATASET.scenarios if s.scenario_id == SOURCE_CHANGE)
    before = isolated_names(temp_database)

    def no_embeddings(calls: int, chars: int) -> None:
        raise AssertionError("BM25 nie liczy embeddingów korpusu")

    with pytest.raises(RuntimeError, match="przerwanie"):
        async with provider.open(scenario, no_embeddings) as corpus:
            first = await corpus.read_state()
            assert first is not None
            assert await corpus.read_state() == first
            # Zmiana samego tekstu, bez aktualizacji zapisanych hashy.
            with psycopg.connect(corpus.url, autocommit=True) as conn:
                conn.execute("UPDATE chunks SET text = text || ' changed'")
            changed = await corpus.read_state()
            assert changed is not None
            assert changed.sources != first.sources
            assert changed.chunk_set_state_sha256 != first.chunk_set_state_sha256
            with psycopg.connect(corpus.url, autocommit=True) as conn:
                conn.execute("DELETE FROM chunks")
            assert await corpus.read_state() is None
            raise RuntimeError("przerwanie")
    assert isolated_names(temp_database) == before
