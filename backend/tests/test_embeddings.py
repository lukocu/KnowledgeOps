"""Klient embeddingów. Test `live` wymaga działającej Ollamy; uruchomienie z `backend/`:

    uv run --env-file ../.env pytest -m live tests/test_embeddings.py

Bez zmiennej `EMBEDDING_BASE_URL` test na żywo jest pomijany.
"""

import os
from typing import Any

import httpx2
import openai
import pytest
from langchain_core.embeddings import Embeddings
from langchain_openai import OpenAIEmbeddings
from pydantic import SecretStr, ValidationError

from app.embeddings import (
    EmbeddingConfig,
    EmbeddingUnavailableError,
    embed_query,
    make_embeddings,
)
from app.settings import Settings

HOST_URL = "http://127.0.0.1:11434/v1"
DOCKER_URL = "http://ollama:11434/v1"


def settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql://unused",
        "embedding_model": "bge-m3",
        "embedding_base_url": HOST_URL,
        "embedding_api_key": None,
        "embedding_dimensions": 1024,
        "embedding_batch_size": 64,
        "embedding_timeout_s": 5,
    }
    return Settings(**(values | overrides))


class StubEmbeddings(Embeddings):
    """Zwraca wektor o zadanej długości albo zgłasza podany błąd."""

    def __init__(self, size: int = 1024, error: Exception | None = None) -> None:
        self.size = size
        self.error = error

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        if self.error is not None:
            raise self.error
        return [0.0] * self.size


def test_make_embeddings_sends_raw_text_to_configured_server() -> None:
    client = make_embeddings(settings(embedding_batch_size=16, embedding_timeout_s=3.5))

    assert isinstance(client, OpenAIEmbeddings)
    assert client.model == "bge-m3"
    assert client.openai_api_base == HOST_URL
    assert client.check_embedding_ctx_length is False
    assert client.chunk_size == 16
    assert client.request_timeout == 3.5
    assert client.max_retries == 0


def test_make_embeddings_never_uses_chat_key() -> None:
    client = make_embeddings(settings(openai_api_key=SecretStr("klucz-czatu")))

    assert isinstance(client, OpenAIEmbeddings)
    assert isinstance(client.openai_api_key, SecretStr)
    assert client.openai_api_key.get_secret_value() == "ollama"


def test_make_embeddings_requires_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", "https://chat.example.test/v1")

    with pytest.raises(EmbeddingUnavailableError):
        make_embeddings(settings(embedding_base_url=None))


def test_config_hash_is_stable_and_ignores_host_address() -> None:
    host = EmbeddingConfig.from_settings(settings(embedding_base_url=HOST_URL))
    docker = EmbeddingConfig.from_settings(
        settings(embedding_base_url=DOCKER_URL, embedding_timeout_s=30)
    )

    assert host.config_sha256() == docker.config_sha256()
    assert "11434" not in host.model_dump_json()
    assert len(host.config_sha256()) == 64


@pytest.mark.parametrize(
    "overrides",
    [
        {"embedding_model": "inny-model"},
        {"embedding_dimensions": 768},
        {"embedding_base_url": "https://api.openai.com/v1"},
    ],
)
def test_config_hash_changes_with_vector_parameters(
    overrides: dict[str, Any],
) -> None:
    base = EmbeddingConfig.from_settings(settings())
    changed = EmbeddingConfig.from_settings(settings(**overrides))

    assert changed.config_sha256() != base.config_sha256()


@pytest.mark.anyio
async def test_embed_query_returns_vector_of_expected_size() -> None:
    vector = await embed_query(StubEmbeddings(), "test", dimensions=1024)

    assert len(vector) == 1024


@pytest.mark.anyio
async def test_embed_query_rejects_wrong_dimension_count() -> None:
    with pytest.raises(EmbeddingUnavailableError, match="768"):
        await embed_query(StubEmbeddings(size=768), "test", dimensions=1024)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "error_type", [openai.APIConnectionError, openai.APITimeoutError]
)
async def test_embed_query_wraps_connection_errors(
    error_type: type[openai.APIConnectionError],
) -> None:
    error = error_type(request=httpx2.Request("POST", HOST_URL))

    with pytest.raises(EmbeddingUnavailableError) as caught:
        await embed_query(StubEmbeddings(error=error), "test", dimensions=1024)

    assert caught.value.__cause__ is error


def test_empty_environment_values_keep_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Compose przekazuje nieustawione zmienne jako puste.
    for name in (
        "EMBEDDING_MODEL",
        "EMBEDDING_BASE_URL",
        "EMBEDDING_API_KEY",
        "EMBEDDING_TIMEOUT_S",
        "RETRIEVAL_METHOD",
    ):
        monkeypatch.setenv(name, "")

    configured = Settings(database_url="postgresql://unused")

    assert configured.embedding_model == "bge-m3"
    assert configured.embedding_base_url is None
    assert configured.embedding_api_key is None
    assert configured.embedding_timeout_s == 20
    assert configured.retrieval_method == "hybrid"


def test_unknown_retrieval_method_is_rejected() -> None:
    with pytest.raises(ValidationError):
        settings(retrieval_method="fts")


@pytest.mark.live
@pytest.mark.anyio
async def test_live_embed_query_returns_1024_dimensions() -> None:
    if not os.environ.get("EMBEDDING_BASE_URL"):
        pytest.skip("brak EMBEDDING_BASE_URL")
    # Pierwsze wywołanie ładuje model do pamięci GPU, więc limit jest dłuższy.
    configured = Settings(
        database_url=os.environ.get("DATABASE_URL") or "postgresql://unused",
        embedding_timeout_s=60,
    )

    vector = await embed_query(
        make_embeddings(configured),
        "test",
        dimensions=configured.embedding_dimensions,
    )

    assert len(vector) == 1024
