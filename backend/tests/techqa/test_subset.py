"""Podkorpus eksperymentu (S-12): przygotowanie, import jako migawka i ewaluacje."""

import dataclasses
import json
from collections.abc import Collection
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg import AsyncConnection

from app.db import create_pool
from app.evals.dataset import (
    DEFAULT_SPLIT_SEED,
    DatasetError,
    DatasetMetadata,
    EvalItem,
    LoadedDataset,
    TechQARecord,
    assign_splits,
)
from app.evals.retrieval_dataset import (
    RetrievalDatasetFile,
    RetrievalEntry,
    load_retrieval_dataset_with_metadata,
)
from app.evals.retrieval_runner import (
    make_retrieve_fn,
    read_vector_index_state,
    run_retrieval_eval,
)
from app.evals.runner import run_abstention_eval
from app.evals.snapshot_scope import (
    SubsetScope,
    check_snapshot_scope,
    read_subset_scope,
)
from app.retrieval import DEFAULT_RETRIEVAL_PARAMS, get_chunk_set_repro_info
from app.settings import Settings
from app.techqa.chunking import ChunkerConfig
from app.techqa.importer import (
    ImportFailure,
    Manifest,
    SnapshotSubset,
    import_snapshot,
)
from app.techqa.subset import SubsetFile, load_subset, prepare_chunking_subset
from tests.answering.fakes import Script, ScriptedChatModel
from tests.embedding_helpers import (
    EMBEDDING_CONFIG_ID,
    build_fake_embeddings,
    fake_settings,
    fake_vector,
)
from tests.evals.fakes import FakeJudgeChatModel
from tests.techqa.helpers import CHUNK_SET_ID, SNAPSHOT_ID, build_snapshot

pytestmark = pytest.mark.db

# Złote dokumenty pytań mini-zestawu; `dup_b` to kopia kanonicznego `dup_a`.
GOLD_SOURCES = ("code_block", "dup_b", "long_section", "no_headings")
GOLD = {"code_block", "dup_a", "long_section", "no_headings"}
CANONICAL_DOCUMENTS = 10
SIZE = 7


def _train() -> list[dict[str, Any]]:
    return [
        {
            "id": f"TRAIN_Q{index:03d}",
            "question": f"error server {source} {index}",
            "answer": "a",
            "is_impossible": False,
            "contexts": [{"filename": f"{source}.txt", "text": "x"}],
        }
        for index, source in enumerate(GOLD_SOURCES)
    ]


class _Mini:
    """Pełna mini-migawka w bazie oraz zamrożone zestawy pytań do niej."""

    def __init__(self, conn: psycopg.Connection, tmp_path: Path) -> None:
        self.conn = conn
        self.tmp_path = tmp_path
        self.data_dir, self.manifest = build_snapshot(tmp_path, train=_train())
        self.full = import_snapshot(conn, self.data_dir, self.manifest, ChunkerConfig())

        records = [TechQARecord.model_validate(entry) for entry in _train()]
        canonical = {"dup_b": "dup_a"}
        splits = assign_splits(
            records, canonical_doc_map=canonical, seed=DEFAULT_SPLIT_SEED
        )
        dataset = RetrievalDatasetFile(
            snapshot_id=self.manifest.snapshot_id,
            train_json_sha256=self.manifest.files["train.json"],
            items=[
                RetrievalEntry(
                    question_id=record.id,
                    split=splits[record.id],
                    gold_doc_id=canonical.get(source, source),
                )
                for record, source in zip(records, GOLD_SOURCES, strict=True)
            ],
        )
        self.retrieval_path = tmp_path / "retrieval.json"
        self.retrieval_path.write_text(dataset.model_dump_json(), encoding="utf-8")
        self.abstention_path = tmp_path / "abstention.json"
        self.abstention_path.write_text(
            json.dumps(
                {
                    "snapshot_id": self.manifest.snapshot_id,
                    "train_json_sha256": self.manifest.files["train.json"],
                    "items": [
                        {
                            "question_id": record.id,
                            "split": splits[record.id],
                            "original_is_impossible": False,
                            # Bez złotego dokumentu: dostaje tylko sąsiadów.
                            "canonical_doc_id": None,
                            "verified_label": "answerable_in_corpus",
                        }
                        for record in records[:1]
                    ],
                }
            ),
            encoding="utf-8",
        )

    def prepare(
        self, name: str = "subset.json", *, overwrite: bool = False
    ) -> SubsetFile:
        return prepare_chunking_subset(
            self.conn,
            techqa_dir=self.data_dir,
            out_path=self.tmp_path / name,
            chunk_set_id=CHUNK_SET_ID,
            retrieval_dataset_path=self.retrieval_path,
            abstention_dataset_path=self.abstention_path,
            size=SIZE,
            neighbors=1,
            manifest=self.manifest,
            overwrite=overwrite,
        )


@pytest.fixture
def mini(conn: psycopg.Connection, tmp_path: Path) -> _Mini:
    return _Mini(conn, tmp_path)


def _subset(doc_ids: Collection[str], parent: str = SNAPSHOT_ID) -> SnapshotSubset:
    return SnapshotSubset(
        parent_snapshot_id=parent,
        subset_sha256="ab" * 32,
        doc_ids=frozenset(doc_ids),
    )


def test_prepare_is_deterministic_and_keeps_gold(mini: _Mini) -> None:
    first = mini.prepare("first.json")
    second = mini.prepare("second.json")

    assert first == second
    assert (mini.tmp_path / "first.json").read_bytes() == (
        mini.tmp_path / "second.json"
    ).read_bytes()
    assert load_subset(mini.tmp_path / "first.json") == first
    assert first.parent_snapshot_id == SNAPSHOT_ID
    assert first.parameters.neighbors_chunk_set_id == CHUNK_SET_ID
    assert first.parameters.neighbors_chunk_set_state_sha256 == mini.full.state_sha256
    assert GOLD <= set(first.doc_ids)
    assert "dup_b" not in first.doc_ids
    assert len(first.doc_ids) == SIZE <= CANONICAL_DOCUMENTS
    counts = first.counts
    assert (counts.questions, counts.gold) == (4, 4)
    assert counts.gold + counts.neighbors + counts.random == SIZE
    # Losowanie wybiera mało z małej puli, więc dwa przebiegi bez ziarna mogłyby
    # zgodzić się przypadkiem; kilkanaście powtórzeń to wyklucza.
    assert 0 < counts.random < CANONICAL_DOCUMENTS - counts.gold - counts.neighbors
    for index in range(10):
        assert mini.prepare(f"repeat-{index}.json") == first


def test_existing_subset_needs_force_and_tampering_is_detected(mini: _Mini) -> None:
    mini.prepare()
    path = mini.tmp_path / "subset.json"
    with pytest.raises(FileExistsError, match="--force"):
        mini.prepare()
    mini.prepare(overwrite=True)

    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["parameters"]["seed"] += 1
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(DatasetError, match="subset_sha256"):
        load_subset(path)


def test_subset_import_creates_separate_snapshot(mini: _Mini) -> None:
    conn = mini.conn
    prepared = mini.prepare()
    subset = prepared.to_snapshot_subset()

    first = import_snapshot(conn, mini.data_dir, mini.manifest, ChunkerConfig(), subset)
    chars = import_snapshot(
        conn, mini.data_dir, mini.manifest, ChunkerConfig(variant="chars-v1"), subset
    )
    again = import_snapshot(conn, mini.data_dir, mini.manifest, ChunkerConfig(), subset)

    snapshot_id = f"{SNAPSHOT_ID}~sub-{prepared.subset_sha256[:12]}"
    assert first.snapshot_id == snapshot_id
    assert first.chunk_set_id == f"{snapshot_id}/sections-v1"
    assert chars.chunk_set_id == f"{snapshot_id}/chars-v1"
    assert first.files == mini.manifest.expected_documents
    assert first.documents == first.canonical_documents == len(prepared.doc_ids)
    assert again.comparison == "identyczny"
    assert again.state_sha256 == first.state_sha256 != mini.full.state_sha256
    assert conn.execute(
        "SELECT parent_snapshot_id, subset_sha256 FROM snapshots WHERE id = %s",
        (snapshot_id,),
    ).fetchone() == (SNAPSHOT_ID, prepared.subset_sha256)
    assert [
        row[0]
        for row in conn.execute(
            "SELECT doc_id FROM documents WHERE snapshot_id = %s"
            ' ORDER BY doc_id COLLATE "C"',
            (snapshot_id,),
        ).fetchall()
    ] == prepared.doc_ids

    # Pełna migawka obok zostaje bez zmian.
    full_again = import_snapshot(conn, mini.data_dir, mini.manifest, ChunkerConfig())
    assert full_again.state_sha256 == mini.full.state_sha256
    assert conn.execute(
        "SELECT parent_snapshot_id, subset_sha256 FROM snapshots WHERE id = %s",
        (SNAPSHOT_ID,),
    ).fetchone() == (None, None)


@pytest.mark.parametrize(
    ("doc_ids", "parent", "message"),
    [
        (["code_block", "nie_ma_takiego"], SNAPSHOT_ID, "nie_ma_takiego"),
        (["code_block", "dup_b"], SNAPSHOT_ID, "bez dokumentu kanonicznego"),
        (["code_block"], "techqa@inna", "Podkorpus dotyczy migawki"),
    ],
    ids=["brak-dokumentu", "kopia-bez-oryginału", "inna-migawka"],
)
def test_inconsistent_subset_import_writes_nothing(
    conn: psycopg.Connection,
    tmp_path: Path,
    doc_ids: list[str],
    parent: str,
    message: str,
) -> None:
    data_dir, manifest = build_snapshot(tmp_path)
    with pytest.raises(ImportFailure, match=message):
        import_snapshot(
            conn, data_dir, manifest, ChunkerConfig(), _subset(doc_ids, parent)
        )
    assert conn.execute("SELECT count(*) FROM snapshots").fetchone() == (0,)


def _import_only_subset(
    conn: psycopg.Connection, tmp_path: Path, doc_ids: Collection[str]
) -> tuple[Path, Manifest, str]:
    """Jak w bazie eksperymentu: tylko podkorpus, bez pełnej migawki."""
    data_dir, manifest = build_snapshot(tmp_path, train=_train())
    report = import_snapshot(
        conn, data_dir, manifest, ChunkerConfig(), _subset(doc_ids)
    )
    return data_dir, manifest, report.chunk_set_id


@pytest.mark.anyio
async def test_retrieval_eval_runs_on_subset_chunk_set(
    mini: _Mini, temp_database: str
) -> None:
    subset = mini.prepare().to_snapshot_subset()
    chunk_set_id = import_snapshot(
        mini.conn, mini.data_dir, mini.manifest, ChunkerConfig(), subset
    ).chunk_set_id
    build_fake_embeddings(mini.conn, [chunk_set_id])
    loaded = load_retrieval_dataset_with_metadata(
        mini.retrieval_path, mini.data_dir, split="dev", manifest=mini.manifest
    )

    async def embed(query: str) -> list[float]:
        return fake_vector(query)

    async with await AsyncConnection.connect(temp_database, autocommit=True) as aconn:
        repro = await get_chunk_set_repro_info(aconn, chunk_set_id)
        scope = await read_subset_scope(
            aconn, repro.snapshot_id, [item.gold_doc_id for item in loaded.items]
        )
        artifact = await run_retrieval_eval(
            dataset=loaded,
            settings=fake_settings(),
            repro_info=repro,
            subset_scope=scope,
            retrieve_fn=make_retrieve_fn(
                aconn,
                chunk_set_id=chunk_set_id,
                params=DEFAULT_RETRIEVAL_PARAMS,
                embedding_config_id=EMBEDDING_CONFIG_ID,
            ),
            embed_query_fn=embed,
            vector_state_fn=lambda: read_vector_index_state(
                mini.conn,
                embedding_config_id=EMBEDDING_CONFIG_ID,
                chunk_set_id=chunk_set_id,
            ),
            use_langfuse=False,
        )

    assert artifact.result.config.snapshot_id == subset.snapshot_id
    assert artifact.result.config.chunk_set_id == chunk_set_id
    assert artifact.result.dataset.snapshot_id == SNAPSHOT_ID
    for method in artifact.result.methods:
        for item in method.items:
            assert all(c.startswith(f"{chunk_set_id}/") for c in item.chunk_ids)
    assert any(item.chunk_ids for item in artifact.result.method_result("bm25").items)


def _abstention_dataset(gold_doc_id: str) -> LoadedDataset:
    item = EvalItem(
        question_id="TRAIN_Q000",
        split="dev",
        original_is_impossible=False,
        canonical_doc_id=gold_doc_id,
        verified_label="answerable_in_corpus",
        # Brak trafień BM25, więc graf wstrzymuje odpowiedź bez wywołania modelu.
        question="zzzzzz_nonexistent_token_99999",
        answer="",
        doc_ids=[gold_doc_id],
    )
    return LoadedDataset(
        metadata=DatasetMetadata(
            schema_version=1,
            snapshot_id=SNAPSHOT_ID,
            train_json_sha256="d" * 64,
            split_seed=DEFAULT_SPLIT_SEED,
            dev_ratio=0.3,
            excluded_conflict_ids=[],
            total_labeled=1,
            ambiguous_count=0,
            active_count=1,
        ),
        items=[item],
    )


@pytest.mark.anyio
@pytest.mark.parametrize("gold_present", [True, False], ids=["komplet", "brak-złotego"])
async def test_abstention_eval_checks_gold_documents_of_subset(
    conn: psycopg.Connection,
    temp_database: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    gold_present: bool,
) -> None:
    for var in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    _, _, chunk_set_id = _import_only_subset(conn, tmp_path, ["code_block"])
    settings = Settings(
        database_url=temp_database,
        chunk_set_id=chunk_set_id,
        chat_model="gpt-5-mini",
        retrieval_method="bm25",
    )
    pool = create_pool(temp_database)
    async with pool:
        run = run_abstention_eval(
            dataset=_abstention_dataset("code_block" if gold_present else "dup_a"),
            settings=settings,
            pool=pool,
            split="dev",
            concurrency=1,
            use_langfuse=False,
            chat_model=ScriptedChatModel(script=Script()),
            judge_model=FakeJudgeChatModel(responses=[]),
        )
        if not gold_present:
            with pytest.raises(DatasetError, match="brakuje złotych dokumentów"):
                await run
            return
        artifact = await run

    assert artifact.config.repro_info.chunk_set_id == chunk_set_id
    assert artifact.summary.n_failed == 0
    assert artifact.items[0].abstention_reason == "no_hits"


@pytest.mark.anyio
async def test_scope_rejects_missing_gold_and_foreign_snapshot(
    conn: psycopg.Connection, temp_database: str, tmp_path: Path
) -> None:
    _, _, chunk_set_id = _import_only_subset(conn, tmp_path, ["code_block"])
    snapshot_id = chunk_set_id.rsplit("/", 1)[0]
    async with await AsyncConnection.connect(temp_database, autocommit=True) as aconn:
        scope = await read_subset_scope(aconn, snapshot_id, ["code_block", "dup_a"])

    assert scope == SubsetScope(SNAPSHOT_ID, frozenset({"code_block"}))
    check_snapshot_scope(
        dataset_snapshot_id=SNAPSHOT_ID,
        chunk_set_snapshot_id=snapshot_id,
        scope=scope,
        gold_doc_ids=["code_block"],
    )
    with pytest.raises(DatasetError, match="brakuje złotych dokumentów.*dup_a"):
        check_snapshot_scope(
            dataset_snapshot_id=SNAPSHOT_ID,
            chunk_set_snapshot_id=snapshot_id,
            scope=scope,
            gold_doc_ids=["code_block", "dup_a"],
        )
    for foreign in (None, dataclasses.replace(scope, parent_snapshot_id="techqa@x")):
        with pytest.raises(DatasetError, match="a zestaw fragmentów migawki"):
            check_snapshot_scope(
                dataset_snapshot_id=SNAPSHOT_ID,
                chunk_set_snapshot_id=snapshot_id,
                scope=foreign,
                gold_doc_ids=["code_block"],
            )
