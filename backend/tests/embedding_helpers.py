"""Sztuczne deterministyczne wektory dla testów (w CI nie ma modelu embeddingów)."""

import hashlib
import random

import psycopg

from app.embeddings_index import VECTOR_DIMENSIONS, BuildReport, build_embeddings
from app.settings import Settings

EMBEDDING_CONFIG_ID = "bge-m3@1024"


def fake_settings() -> Settings:
    return Settings(
        database_url="postgresql://unused",
        embedding_model="bge-m3",
        embedding_base_url="http://127.0.0.1:11434/v1",
        embedding_dimensions=VECTOR_DIMENSIONS,
    )


def fake_vector(text: str) -> list[float]:
    """Wektor zależny tylko od tekstu."""
    generator = random.Random(hashlib.sha256(text.encode("utf-8")).digest())
    return [generator.uniform(-1, 1) for _ in range(VECTOR_DIMENSIONS)]


class FakeEmbedder:
    """`embed_fn` zapamiętujące paczki; po `fail_after` paczkach zgłasza błąd."""

    def __init__(self, fail_after: int | None = None) -> None:
        self.batches: list[list[str]] = []
        self.fail_after = fail_after

    @property
    def texts(self) -> list[str]:
        return [text for batch in self.batches for text in batch]

    def __call__(self, texts: list[str]) -> list[list[float]]:
        if self.fail_after is not None and len(self.batches) >= self.fail_after:
            raise RuntimeError("przerwana budowa")
        self.batches.append(texts)
        return [fake_vector(text) for text in texts]


def build_fake_embeddings(
    conn: psycopg.Connection,
    chunk_set_ids: list[str],
    embedder: FakeEmbedder | None = None,
    *,
    batch_size: int = 7,
) -> BuildReport:
    return build_embeddings(
        conn,
        settings=fake_settings(),
        chunk_set_ids=chunk_set_ids,
        batch_size=batch_size,
        embed_fn=embedder or FakeEmbedder(),
    )
