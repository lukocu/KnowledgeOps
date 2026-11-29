"""Zamrożona decyzja eksperymentu S-12 i wybór wariantu na dev."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_CHUNKING_DECISION_PATH = Path("evals/chunking/decision.json")

RULE = (
    "Hybrid na dev: wariant musi mieć więcej trafień recall_docs@8 niż "
    "sections-v1 i nie niższe wsparcie cytatów. Remis rozstrzyga recall "
    "przy 12000 znaków, następnie mniej tokenów na pytanie. Jeśli żaden "
    "wariant się nie kwalifikuje, wygrywa sections-v1."
)


class DevEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    chunk_set_id: str
    config_sha256: str
    retrieval_run: str
    answer_run: str
    hits: int = Field(ge=0)
    n: int = Field(gt=0)
    citation_support: float = Field(ge=0, le=1)
    budget_hits: int = Field(ge=0)
    mean_tokens: float = Field(ge=0)  # tokeny odpowiedzi na pytanie, bez sędziego


class ChunkingDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    primary_metric: Literal["recall_docs@8"] = "recall_docs@8"
    method: Literal["hybrid"] = "hybrid"
    rule: str = RULE
    winner_chunk_set_id: str
    baseline_chunk_set_id: str
    allowed_config_sha256: list[str]
    dev_runs: list[DevEvidence]
    dataset_sha256: str
    subset_sha256: str
    frozen_at: str

    def allows(self, config_sha256: str, dataset_sha256: str) -> bool:
        return (
            dataset_sha256 == self.dataset_sha256
            and config_sha256 in self.allowed_config_sha256
        )

    @model_validator(mode="after")
    def validate_allowed(self) -> Self:
        if self.rule != RULE:
            raise ValueError("Nieprawidłowa reguła decyzji S-12")
        by_id = {run.chunk_set_id: run for run in self.dev_runs}
        if len(by_id) != len(self.dev_runs):
            raise ValueError("Powtórzony wariant w decyzji")
        expected_ids = {self.winner_chunk_set_id, self.baseline_chunk_set_id}
        if not expected_ids <= by_id.keys():
            raise ValueError("Brak wyników zwycięzcy lub punktu odniesienia")
        expected = {by_id[key].config_sha256 for key in expected_ids}
        if (
            len(self.allowed_config_sha256) != len(expected)
            or set(self.allowed_config_sha256) != expected
        ):
            raise ValueError("Dozwolone hashe nie odpowiadają zwycięzcy i bazie")
        # Ręcznie podmieniony zwycięzca nie może otworzyć testu.
        if (
            select_winner(self.dev_runs).chunk_set_id != self.winner_chunk_set_id
            or _baseline(self.dev_runs).chunk_set_id != self.baseline_chunk_set_id
        ):
            raise ValueError("Zwycięzca nie wynika z reguły i wyników dev")
        return self


def _baseline(runs: list[DevEvidence]) -> DevEvidence:
    baselines = [run for run in runs if run.chunk_set_id.endswith("/sections-v1")]
    if len(baselines) != 1:
        raise ValueError("Wymagany jest dokładnie jeden sections-v1")
    return baselines[0]


def select_winner(runs: list[DevEvidence]) -> DevEvidence:
    baseline = _baseline(runs)
    if any(run.n != baseline.n for run in runs):
        raise ValueError("Przebiegi mają różną liczebność")
    eligible = [
        run
        for run in runs
        if run.hits > baseline.hits
        and run.citation_support >= baseline.citation_support
    ]
    if not eligible:
        return baseline
    return sorted(
        eligible,
        key=lambda run: (
            -run.hits,
            -run.budget_hits,
            run.mean_tokens,
            run.chunk_set_id,
        ),
    )[0]


def freeze_decision(
    path: Path, runs: list[DevEvidence], *, dataset_sha256: str, subset_sha256: str
) -> ChunkingDecision:
    winner = select_winner(runs)
    baseline = _baseline(runs)
    decision = ChunkingDecision(
        winner_chunk_set_id=winner.chunk_set_id,
        baseline_chunk_set_id=baseline.chunk_set_id,
        allowed_config_sha256=sorted({winner.config_sha256, baseline.config_sha256}),
        dev_runs=runs,
        dataset_sha256=dataset_sha256,
        subset_sha256=subset_sha256,
        frozen_at=datetime.now(UTC).isoformat(),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(decision.model_dump_json(indent=2) + "\n")
    return decision


def load_decision(path: Path) -> ChunkingDecision:
    return ChunkingDecision.model_validate_json(path.read_text(encoding="utf-8"))
