"""Prompty budowy fragmentów; wersją promptu jest skrót SHA-256 bajtów pliku.

Mechanizm jak w `app.answering.prompts`: pliki są czytane raz na proces (cache), więc
zapisana wersja zawsze odpowiada treści faktycznie wysłanej do modelu.
"""

import hashlib
from functools import cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent
PROMPT_NAMES = ("chunk_context", "topic_boundaries")


def _path(name: str) -> Path:
    if name not in PROMPT_NAMES:
        raise ValueError(f"nieznany prompt: {name}")
    return PROMPTS_DIR / f"{name}.md"


@cache
def _read(name: str) -> bytes:
    return _path(name).read_bytes()


@cache
def load_prompt(name: str) -> str:
    return _path(name).read_text(encoding="utf-8")


def prompt_version(name: str) -> str:
    """Pierwsze 12 znaków hex SHA-256 bajtów pliku promptu."""
    return hashlib.sha256(_read(name)).hexdigest()[:12]
