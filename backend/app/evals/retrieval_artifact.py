"""Surowy zapis przebiegu ewaluacji wyszukiwania i hash jego konfiguracji.

Plik ma dwie części. `result` zależy tylko od konfiguracji i danych: dwa przebiegi
z tym samym hashem muszą mieć ją identyczną. `run` to to, co z natury się różni
(nazwa, czasy, opóźnienia, identyfikatory Langfuse), i nie wchodzi do porównania.
Plik nie zawiera treści TechQA, tylko identyfikatory.
"""

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from app.evals.dataset import DatasetError, Split
from app.evals.report import write_raw_run
from app.evals.retrieval_dataset import (
    PRIMARY_K,
    DevRunEvidence,
    RetrievalDatasetMetadata,
)
from app.evals.retrieval_metrics import (
    MethodMetrics,
    QuestionRanking,
    first_rank,
    hit_at,
)
from app.retrieval import RetrievalMethod, RetrievalParams


class RetrievalRunConfig(BaseModel):
    """Wszystko, co wpływa na wyniki. Split celowo nie wchodzi do konfiguracji:
    przebiegi dev i test muszą mieć ten sam hash, bo na nim stoi blokada testu."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str
    train_json_sha256: str
    dataset_sha256: str  # bez pola `decision`
    chunk_set_id: str
    chunker_config_sha256: str
    chunk_set_state_sha256: str | None
    embedding_config_id: str
    embedding_config_sha256: str
    retrieval_params: RetrievalParams  # w tym `vector_search`
    methods: list[RetrievalMethod]
    ks: list[int]

    def config_sha256(self) -> str:
        canonical = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class MethodResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    method: RetrievalMethod
    metrics: MethodMetrics
    items: list[QuestionRanking]


class RetrievalRunResult(BaseModel):
    """Deterministyczna część przebiegu."""

    model_config = ConfigDict(frozen=True)

    split: Split
    config_sha256: str
    config: RetrievalRunConfig
    dataset: RetrievalDatasetMetadata
    methods: list[MethodResult]

    def method_result(self, method: str) -> MethodResult:
        for result in self.methods:
            if result.method == method:
                return result
        raise DatasetError(f"Przebieg nie ma metody {method}")


class LatencyStats(BaseModel):
    model_config = ConfigDict(frozen=True)

    n: int
    p50_ms: float
    p95_ms: float


class LangfuseRunRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    experiment_name: str
    experiment_id: str | None
    url: str | None


class RetrievalRunInfo(BaseModel):
    """Zmienna część przebiegu, pomijana przy porównaniu."""

    model_config = ConfigDict(frozen=True)

    run_name: str
    started_at: str
    finished_at: str
    use_langfuse: bool
    langfuse: dict[str, LangfuseRunRef]  # metoda -> eksperyment
    embedding_latency: LatencyStats | None  # jedno zapytanie na pytanie
    retrieval_latency: dict[str, LatencyStats]  # SQL i fuzja, bez embeddingu
    # SHA-256 wektora zapytania: pomaga ustalić, czy różnica wyników pochodzi
    # z embeddingów.
    query_vector_sha256: dict[str, str]


class RetrievalRunArtifact(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: Literal[1] = 1
    result: RetrievalRunResult
    run: RetrievalRunInfo


class RunComparison(BaseModel):
    model_config = ConfigDict(frozen=True)

    identical: bool
    differences: list[str]
    # Pytania o różnym wektorze zapytania (informacja, nie wpływa na `identical`).
    differing_query_vectors: int


def write_retrieval_raw_run(out_dir: Path, artifact: RetrievalRunArtifact) -> Path:
    """Zapisuje `<out_dir>/<run_name>.json`; istniejącego pliku nie nadpisuje."""
    path = out_dir / f"{artifact.run.run_name}.json"
    if path.exists():
        raise FileExistsError(f"Surowy zapis przebiegu już istnieje: {path}")
    write_raw_run(path, artifact)
    return path


def load_retrieval_run(path: Path) -> RetrievalRunArtifact:
    """Wczytuje surowy zapis i sprawdza, że hash odpowiada zapisanej konfiguracji."""
    if not path.is_file():
        raise DatasetError(f"Brak surowego zapisu przebiegu {path}")
    try:
        artifact = RetrievalRunArtifact.model_validate_json(
            path.read_text(encoding="utf-8")
        )
    except (ValidationError, UnicodeDecodeError) as exc:
        raise DatasetError(
            f"Nieprawidłowy surowy zapis przebiegu {path}: {exc}"
        ) from exc
    if artifact.result.config_sha256 != artifact.result.config.config_sha256():
        raise DatasetError(f"config_sha256 w {path} nie odpowiada konfiguracji")
    return artifact


def dev_run_evidence(artifact: RetrievalRunArtifact) -> DevRunEvidence:
    """Trafienia w miarę główną przeliczone z rankingów, nie z zapisanych średnich."""
    result = artifact.result
    return DevRunEvidence(
        run_name=artifact.run.run_name,
        split=result.split,
        config_sha256=result.config_sha256,
        dataset_sha256=result.config.dataset_sha256,
        hits={
            method.method: {
                item.question_id: (
                    item.gold_doc_id,
                    hit_at(first_rank(item.doc_ids, item.gold_doc_id), PRIMARY_K),
                )
                for item in method.items
            }
            for method in result.methods
        },
    )


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _method_differences(
    first: RetrievalRunResult, second: RetrievalRunResult
) -> list[str]:
    differences: list[str] = []
    others = {result.method: result for result in second.methods}
    for result in first.methods:
        other = others.get(result.method)
        if other is None:
            continue
        other_items = {item.question_id: item for item in other.items}
        changed = sorted(
            item.question_id
            for item in result.items
            if other_items.get(item.question_id) != item
        )
        if changed:
            differences.append(
                f"{result.method}: różne wyniki {len(changed)} pytań, np."
                f" {', '.join(changed[:5])}"
            )
        if result.metrics != other.metrics:
            differences.append(f"{result.method}: różne miary")
    return differences


def compare_raw_runs(first_path: Path, second_path: Path) -> RunComparison:
    """Porównuje części `result` dwóch surowych zapisów (dokładnie, całe)."""
    if first_path.resolve() == second_path.resolve():
        raise DatasetError("Porównanie wymaga dwóch różnych plików")
    first = load_retrieval_run(first_path)
    second = load_retrieval_run(second_path)
    # Porównanie surowego JSON-a: model mógłby pominąć nieznane pola.
    raw_first, raw_second = (
        json.loads(path.read_text(encoding="utf-8"))["result"]
        for path in (first_path, second_path)
    )
    identical = _canonical(raw_first) == _canonical(raw_second)

    differences: list[str] = []
    if not identical:
        for key in ("split", "config_sha256", "config", "dataset"):
            if raw_first.get(key) != raw_second.get(key):
                differences.append(f"różne pole result.{key}")
        differences.extend(_method_differences(first.result, second.result))
        if not differences:
            differences.append("sekcje result się różnią")

    vectors = first.run.query_vector_sha256
    other_vectors = second.run.query_vector_sha256
    return RunComparison(
        identical=identical,
        differences=differences,
        differing_query_vectors=sum(
            vectors.get(key) != other_vectors.get(key)
            for key in vectors.keys() | other_vectors.keys()
        ),
    )
