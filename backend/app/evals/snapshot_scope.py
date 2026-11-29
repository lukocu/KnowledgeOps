"""Przyjęcie zestawu fragmentów z podkorpusu przez ewaluacje (S-12).

Zestawy pytań wskazują pełną migawkę. Zestaw fragmentów z innej migawki jest
przyjmowany tylko wtedy, gdy to podkorpus tej migawki ze wszystkimi złotymi
dokumentami pytań.
"""

from collections.abc import Collection
from dataclasses import dataclass

from psycopg import AsyncConnection

from app.evals.dataset import DatasetError


@dataclass(frozen=True)
class SubsetScope:
    """Co baza mówi o migawce zestawu fragmentów."""

    parent_snapshot_id: str | None
    present_doc_ids: frozenset[str]  # te z szukanych dokumentów, które migawka ma


async def read_subset_scope(
    conn: AsyncConnection, snapshot_id: str, doc_ids: Collection[str]
) -> SubsetScope:
    cursor = await conn.execute(
        "SELECT parent_snapshot_id FROM snapshots WHERE id = %s", (snapshot_id,)
    )
    row = await cursor.fetchone()
    cursor = await conn.execute(
        "SELECT doc_id FROM documents WHERE snapshot_id = %s AND doc_id = ANY(%s)",
        (snapshot_id, sorted(set(doc_ids))),
    )
    return SubsetScope(
        parent_snapshot_id=None if row is None else row[0],
        present_doc_ids=frozenset(str(found[0]) for found in await cursor.fetchall()),
    )


def check_snapshot_scope(
    *,
    dataset_snapshot_id: str,
    chunk_set_snapshot_id: str,
    scope: SubsetScope | None,
    gold_doc_ids: Collection[str],
) -> None:
    """`DatasetError`, gdy zestawu fragmentów nie wolno użyć z zestawem pytań."""
    if chunk_set_snapshot_id == dataset_snapshot_id:
        return
    if scope is None or scope.parent_snapshot_id != dataset_snapshot_id:
        raise DatasetError(
            f"Zestaw pytań dotyczy migawki {dataset_snapshot_id}, a zestaw"
            f" fragmentów migawki {chunk_set_snapshot_id}"
        )
    missing = sorted(set(gold_doc_ids) - scope.present_doc_ids)
    if missing:
        raise DatasetError(
            f"W podkorpusie {chunk_set_snapshot_id} brakuje złotych dokumentów"
            f" ({len(missing)}), np. {', '.join(missing[:5])}"
        )
