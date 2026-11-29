"""Zamrożone progi zgodności audytu i blokada przebiegów testowych.

Progi podaje człowiek; ten moduł ich nie wybiera ani nie proponuje. Po zamrożeniu
zmieniają się tylko `official_test_run` i `test_dataset_sha256`, i to jeden raz:
po pierwszym ważnym przebiegu testowym w zakresie `assigned-docs`.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.evals.audit_dataset import LoadedAuditDataset
from app.evals.audit_metrics import AuditRunMetrics
from app.evals.dataset import DatasetError, Split

AuditScope = Literal["assigned-docs", "full-corpus"]

DEFAULT_AUDIT_DECISION_PATH = Path("evals/audit-decision.json")


class AuditGateError(RuntimeError):
    """Przebieg testowy niezgodny z zamrożonymi progami (albo bez nich)."""


class AuditDecision(BaseModel):
    """Kontrakt pliku `backend/evals/audit-decision.json`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    claim_threshold: float = Field(ge=0, le=1, allow_inf_nan=False)
    note_threshold: float = Field(ge=0, le=1, allow_inf_nan=False)
    config_sha256: str = Field(min_length=1)
    dev_run: str = Field(min_length=1)
    dev_dataset_sha256: str = Field(min_length=1)
    frozen_at: str = Field(min_length=1)
    official_test_run: str | None = None
    test_dataset_sha256: str | None = None

    @model_validator(mode="after")
    def _validate_test_fields(self) -> Self:
        if (self.official_test_run is None) != (self.test_dataset_sha256 is None):
            raise ValueError(
                "official_test_run i test_dataset_sha256 muszą być oba puste albo oba"
                " ustawione"
            )
        return self


@dataclass(frozen=True)
class AuditRunEvidence:
    """Dane zapisu przebiegu, od których zależą decyzja i blokada testu."""

    run_name: str
    split: Split
    scope: AuditScope
    valid: bool
    config_sha256: str
    dataset_sha256: str
    started_at: str


def load_audit_decision(path: Path) -> AuditDecision | None:
    """`None`, gdy progów jeszcze nie zamrożono (brak pliku)."""
    if not path.exists():
        return None
    try:
        return AuditDecision.model_validate_json(path.read_text(encoding="utf-8-sig"))
    except (ValidationError, UnicodeDecodeError) as exc:
        raise DatasetError(f"Nieprawidłowy plik decyzji {path}: {exc}") from exc


def _content(decision: AuditDecision) -> str:
    return decision.model_dump_json(indent=2) + "\n"


def _check_threshold(label: str, value: float) -> None:
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise DatasetError(f"Próg {label} musi być ułamkiem z przedziału [0, 1]")


def freeze_audit_thresholds(
    path: Path,
    *,
    claim_threshold: float,
    note_threshold: float,
    evidence: AuditRunEvidence,
    dev_dataset: LoadedAuditDataset,
    test_runs: Sequence[str],
    now: datetime | None = None,
) -> AuditDecision:
    """Zapisuje progi podane przez użytkownika; nigdy nie nadpisuje pliku.

    `test_runs` to nazwy istniejących przebiegów testowych, także nieważnych."""
    if test_runs:
        raise DatasetError(
            "Progów nie można zamrozić, bo istnieją już przebiegi testowe:"
            f" {', '.join(test_runs)}"
        )
    _check_threshold("zgodności tez", claim_threshold)
    _check_threshold("zgodności notatek", note_threshold)
    if evidence.split != "dev":
        raise DatasetError(
            f"Progi można zamrozić tylko na przebiegu dev, a {evidence.run_name}"
            f" dotyczy splitu {evidence.split}"
        )
    if evidence.scope != "assigned-docs":
        raise DatasetError(
            f"Progi można zamrozić tylko na przebiegu assigned-docs, a"
            f" {evidence.run_name} ma zakres {evidence.scope}"
        )
    if not evidence.valid:
        raise DatasetError(f"Przebieg {evidence.run_name} jest nieważny")
    if evidence.dataset_sha256 != dev_dataset.dataset_sha256:
        raise DatasetError(
            f"Przebieg {evidence.run_name} użył innej wersji zestawu dev niż aktualna"
        )

    moment = now if now is not None else datetime.now(UTC)
    decision = AuditDecision(
        claim_threshold=claim_threshold,
        note_threshold=note_threshold,
        config_sha256=evidence.config_sha256,
        dev_run=evidence.run_name,
        dev_dataset_sha256=evidence.dataset_sha256,
        frozen_at=moment.isoformat(),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(_content(decision))
    except FileExistsError as exc:
        raise DatasetError(
            f"Plik decyzji {path} już istnieje; zamrożonych progów nie wolno zmieniać"
        ) from exc
    return decision


def require_audit_decision(path: Path) -> AuditDecision:
    decision = load_audit_decision(path)
    if decision is None:
        raise AuditGateError(
            f"Przebieg testowy wymaga zamrożonych progów, a pliku {path} nie ma."
            " Najpierw uruchom eval-freeze-audit-thresholds."
        )
    return decision


def check_audit_test_dataset(
    decision: AuditDecision, *, scope: AuditScope, dataset_sha256: str
) -> None:
    """Kontrola zestawu i kolejności zakresów; nie wymaga konfiguracji."""
    if decision.official_test_run is None:
        if scope == "full-corpus":
            raise AuditGateError(
                "Test w zakresie full-corpus wymaga wcześniej rozstrzygającego"
                " przebiegu assigned-docs, a progów jeszcze nim nie sprawdzono"
            )
        return
    if dataset_sha256 != decision.test_dataset_sha256:
        raise AuditGateError(
            "Zestaw testowy zmienił się po rozstrzygającym przebiegu"
            f" {decision.official_test_run}: hash {dataset_sha256}, a zapisany"
            f" {decision.test_dataset_sha256}"
        )


def check_audit_test_history(
    runs: Sequence[AuditRunEvidence], *, dataset_sha256: str
) -> None:
    """Każdy wcześniejszy przebieg testowy, także nieważny, mógł już pokazać
    wyniki, więc zestawu nie wolno po nim zmienić."""
    different = sorted(
        run.run_name
        for run in runs
        if run.split == "test" and run.dataset_sha256 != dataset_sha256
    )
    if different:
        raise AuditGateError(
            "Zestaw testowy zmienił się po wcześniejszych przebiegach testowych:"
            f" {', '.join(different)}"
        )


def check_audit_test_config(decision: AuditDecision, config_sha256: str) -> None:
    if config_sha256 != decision.config_sha256:
        raise AuditGateError(
            f"Hash konfiguracji ({config_sha256}) różni się od zapisanego przy"
            f" zamrożeniu progów ({decision.config_sha256})"
        )


def record_official_test_run(path: Path, evidence: AuditRunEvidence) -> AuditDecision:
    """Zapisuje rozstrzygający przebieg; gdy już jest, niczego nie zmienia."""
    decision = require_audit_decision(path)
    if decision.official_test_run is not None:
        return decision
    if (
        evidence.split != "test"
        or evidence.scope != "assigned-docs"
        or not evidence.valid
    ):
        raise AuditGateError(
            "Rozstrzygający może być tylko ważny przebieg testowy assigned-docs, a"
            f" {evidence.run_name} nim nie jest"
        )
    check_audit_test_config(decision, evidence.config_sha256)
    updated = AuditDecision.model_validate(
        decision.model_dump()
        | {
            "official_test_run": evidence.run_name,
            "test_dataset_sha256": evidence.dataset_sha256,
        }
    )
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(_content(updated), encoding="utf-8", newline="\n")
    temporary.replace(path)
    return updated


def official_test_candidates(
    decision: AuditDecision, runs: Sequence[AuditRunEvidence]
) -> list[AuditRunEvidence]:
    """Ważne przebiegi testowe `assigned-docs` z zamrożoną konfiguracją, od
    najwcześniejszego. Rozstrzyga pierwszy z nich."""
    return sorted(
        (
            run
            for run in runs
            if run.split == "test"
            and run.scope == "assigned-docs"
            and run.valid
            and run.config_sha256 == decision.config_sha256
        ),
        key=lambda run: (run.started_at, run.run_name),
    )


def adopt_unrecorded_test_run(
    path: Path, runs: Sequence[AuditRunEvidence]
) -> AuditDecision:
    """Uzupełnia decyzję, gdy wcześniejszy ważny przebieg testowy nie został w niej
    zapisany (np. przerwany proces); nowszy przebieg nie może zająć jego miejsca."""
    decision = require_audit_decision(path)
    if decision.official_test_run is None:
        if candidates := official_test_candidates(decision, runs):
            return record_official_test_run(path, candidates[0])
    return decision


def thresholds_met(decision: AuditDecision, metrics: AuditRunMetrics) -> bool:
    """Oba progi naraz; wartość równa progowi go spełnia."""
    claims = metrics.claim_agreement.value
    notes = metrics.note_agreement.value
    return (
        claims is not None
        and notes is not None
        and claims >= decision.claim_threshold
        and notes >= decision.note_threshold
    )
