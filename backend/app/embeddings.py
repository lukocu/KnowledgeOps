"""Klient embeddingów i opis ich konfiguracji do hasha przebiegu."""

import hashlib
import json
from typing import Literal, Self
from urllib.parse import urlsplit

import openai
from langchain_core.embeddings import Embeddings
from langchain_openai import OpenAIEmbeddings
from pydantic import BaseModel, ConfigDict, SecretStr

from app.settings import Settings

# Ollama nie sprawdza klucza, ale klient OpenAI wymaga niepustej wartości.
_PLACEHOLDER_API_KEY = "ollama"


class EmbeddingUnavailableError(RuntimeError):
    """Embeddingu nie da się uzyskać: konfiguracja, połączenie, czas lub wymiar."""


class EmbeddingConfig(BaseModel):
    """Parametry wpływające na wektory. Adres hosta nie należy do konfiguracji."""

    model_config = ConfigDict(frozen=True)

    provider_base_url_kind: Literal["openai", "openai_compatible"]
    model: str
    dimensions: int
    normalization: Literal["none"] = "none"

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        host = urlsplit(settings.embedding_base_url or "").hostname
        return cls(
            provider_base_url_kind=(
                "openai" if host == "api.openai.com" else "openai_compatible"
            ),
            model=settings.embedding_model,
            dimensions=settings.embedding_dimensions,
        )

    def config_sha256(self) -> str:
        canonical = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def make_embeddings(settings: Settings) -> Embeddings:
    """Tworzy klienta API embeddingów zgodnego z OpenAI.

    Brak `EMBEDDING_BASE_URL` to błąd konfiguracji: klient `openai` wziąłby wtedy
    `OPENAI_BASE_URL`, czyli adres dostawcy czatu. Klucz czatu też nie jest używany.

    `check_embedding_ctx_length=False` wysyła surowy tekst zamiast tokenów tiktoken,
    których Ollama nie przyjmuje. Bez ponowień (`max_retries=0`): limit
    `embedding_timeout_s` obejmuje całe wywołanie.
    """
    if not settings.embedding_base_url:
        raise EmbeddingUnavailableError("brak EMBEDDING_BASE_URL")
    return OpenAIEmbeddings(
        model=settings.embedding_model,
        openai_api_base=settings.embedding_base_url,
        openai_api_key=settings.embedding_api_key or SecretStr(_PLACEHOLDER_API_KEY),
        check_embedding_ctx_length=False,
        chunk_size=settings.embedding_batch_size,
        request_timeout=settings.embedding_timeout_s,
        max_retries=0,
    )


async def embed_query(
    embeddings: Embeddings, text: str, *, dimensions: int
) -> list[float]:
    """Zwraca wektor zapytania i sprawdza jego liczbę wymiarów."""
    try:
        vector = await embeddings.aembed_query(text)
    except openai.OpenAIError as error:
        raise EmbeddingUnavailableError(
            f"błąd wywołania API embeddingów: {type(error).__name__}"
        ) from error
    if len(vector) != dimensions:
        raise EmbeddingUnavailableError(
            f"wektor ma {len(vector)} wymiarów zamiast {dimensions}"
        )
    return vector
