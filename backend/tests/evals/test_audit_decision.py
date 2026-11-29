"""Zamrażanie progów audytu i rozstrzygający przebieg (wartości wymyślone)."""

from pathlib import Path
from typing import Any

import pytest

from app import cli
from app.evals.audit_decision import (
    AuditDecision,
    AuditGateError,
    AuditScope,
    adopt_unrecorded_test_run,
    check_audit_test_config,
    check_audit_test_dataset,
    check_audit_test_history,
    freeze_audit_thresholds,
    load_audit_decision,
    record_official_test_run,
    thresholds_met,
)
from app.evals.audit_runner import (
    AuditRunArtifact,
    audit_run_evidence,
    write_audit_run,
)
from app.evals.dataset import DatasetError
from tests.evals.audit_artifacts import artifact, dataset


def _freeze(
    path: Path, run: AuditRunArtifact | None = None, **overrides: Any
) -> AuditDecision:
    values: dict[str, Any] = {
        "claim_threshold": 0.75,
        "note_threshold": 0.5,
        "evidence": audit_run_evidence(run or artifact("dev-run")),
        "dev_dataset": dataset("dev"),
        "test_runs": (),
    }
    return freeze_audit_thresholds(path, **(values | overrides))


def _test_run(name: str, **kwargs: Any) -> AuditRunArtifact:
    return artifact(name, split="test", **kwargs)


def test_freeze_writes_thresholds_with_empty_test_fields(tmp_path: Path) -> None:
    path = tmp_path / "audit-decision.json"
    run = artifact("dev-run")

    decision = _freeze(path, run)

    assert load_audit_decision(path) == decision
    assert (decision.claim_threshold, decision.note_threshold) == (0.75, 0.5)
    assert decision.config_sha256 == run.config_sha256
    assert decision.dev_run == "dev-run"
    assert decision.dev_dataset_sha256 == dataset("dev").dataset_sha256
    assert decision.frozen_at
    assert decision.official_test_run is None
    assert decision.test_dataset_sha256 is None


def test_freeze_never_overwrites(tmp_path: Path) -> None:
    path = tmp_path / "audit-decision.json"
    _freeze(path)
    frozen = path.read_bytes()

    with pytest.raises(DatasetError, match="już istnieje"):
        _freeze(path, claim_threshold=0.25)

    assert path.read_bytes() == frozen


@pytest.mark.parametrize(
    ("run", "message"),
    [
        (artifact("run", invalid_reasons=("bm25_fallback",)), "nieważny"),
        (artifact("run", split="test"), "przebiegu dev"),
        (artifact("run", scope="full-corpus"), "assigned-docs"),
        (artifact("run", loaded=dataset("dev", "C1")), "zestawu dev"),
    ],
)
def test_freeze_rejects_unsuitable_run(
    tmp_path: Path, run: AuditRunArtifact, message: str
) -> None:
    path = tmp_path / "audit-decision.json"

    with pytest.raises(DatasetError, match=message):
        _freeze(path, run)

    assert not path.exists()


@pytest.mark.parametrize("name", ["claim_threshold", "note_threshold"])
@pytest.mark.parametrize("value", [-0.01, 1.01, float("nan"), float("inf")])
def test_freeze_rejects_threshold_outside_range(
    tmp_path: Path, name: str, value: float
) -> None:
    path = tmp_path / "audit-decision.json"
    threshold: dict[str, Any] = {name: value}

    with pytest.raises(DatasetError, match=r"\[0, 1\]"):
        _freeze(path, **threshold)

    assert not path.exists()


def test_gate_checks_config_hash_and_dataset(tmp_path: Path) -> None:
    path = tmp_path / "audit-decision.json"
    decision = _freeze(path)

    check_audit_test_config(decision, decision.config_sha256)
    with pytest.raises(AuditGateError, match="Hash konfiguracji"):
        check_audit_test_config(decision, "0" * 64)
    check_audit_test_dataset(decision, scope="assigned-docs", dataset_sha256="a")
    with pytest.raises(AuditGateError, match="full-corpus"):
        check_audit_test_dataset(decision, scope="full-corpus", dataset_sha256="a")

    run = _test_run("first")
    recorded = record_official_test_run(path, audit_run_evidence(run))

    scopes: tuple[AuditScope, ...] = ("assigned-docs", "full-corpus")
    for scope in scopes:
        check_audit_test_dataset(
            recorded,
            scope=scope,
            dataset_sha256=run.dataset_sha256,
        )
        with pytest.raises(AuditGateError, match="zmienił się"):
            check_audit_test_dataset(recorded, scope=scope, dataset_sha256="changed")


def test_official_run_is_recorded_only_once(tmp_path: Path) -> None:
    path = tmp_path / "audit-decision.json"
    frozen = _freeze(path)
    first = _test_run("first")

    recorded = record_official_test_run(path, audit_run_evidence(first))
    content = path.read_bytes()
    again = record_official_test_run(
        path,
        audit_run_evidence(_test_run("second", loaded=dataset("test", "C9"))),
    )

    assert again == recorded == load_audit_decision(path)
    assert path.read_bytes() == content
    assert recorded == frozen.model_copy(
        update={
            "official_test_run": "first",
            "test_dataset_sha256": first.dataset_sha256,
        }
    )
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "run",
    [
        artifact("run"),
        _test_run("run", scope="full-corpus"),
        _test_run("run", invalid_reasons=("incomplete",)),
    ],
)
def test_unsuitable_run_cannot_become_official(
    tmp_path: Path, run: AuditRunArtifact
) -> None:
    path = tmp_path / "audit-decision.json"
    _freeze(path)
    content = path.read_bytes()

    with pytest.raises(AuditGateError):
        record_official_test_run(path, audit_run_evidence(run))

    assert path.read_bytes() == content


def test_earliest_unrecorded_valid_run_is_adopted(tmp_path: Path) -> None:
    path = tmp_path / "audit-decision.json"
    _freeze(path)
    runs = [
        _test_run("later", started_at="2026-12-02T10:00:00+00:00"),
        _test_run(
            "invalid",
            invalid_reasons=("bm25_fallback",),
            started_at="2026-12-01T08:00:00+00:00",
        ),
        _test_run("earliest", started_at="2026-12-01T10:00:00+00:00"),
    ]

    decision = adopt_unrecorded_test_run(
        path, [audit_run_evidence(run) for run in runs]
    )

    assert decision.official_test_run == "earliest"
    assert load_audit_decision(path) == decision


@pytest.mark.parametrize(
    ("claims", "notes", "met"),
    [
        (0.75, 0.5, True),
        (0.7, 0.4, True),
        (0.76, 0.5, False),
        (0.75, 0.51, False),
    ],
)
def test_threshold_equal_to_agreement_is_met(
    tmp_path: Path, claims: float, notes: float, met: bool
) -> None:
    decision = _freeze(
        tmp_path / "audit-decision.json",
        claim_threshold=claims,
        note_threshold=notes,
    )
    metrics = artifact("run", wrong=("C1",)).evaluation.metrics
    assert (metrics.claim_agreement.value, metrics.note_agreement.value) == (0.75, 0.5)

    assert thresholds_met(decision, metrics) is met


def test_cli_freezes_thresholds_from_saved_dev_run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    path = tmp_path / "audit-decision.json"
    monkeypatch.setattr(cli, "DEFAULT_AUDIT_DECISION_PATH", path)
    monkeypatch.setattr(cli, "load_audit_dataset", lambda *_, **__: dataset("dev"))
    monkeypatch.setattr(cli, "_DEFAULT_EVAL_DIR", tmp_path)
    write_audit_run(tmp_path, artifact("dev-run"))
    arguments = [
        "eval-freeze-audit-thresholds",
        "--claim-threshold",
        "0.75",
        "--note-threshold",
        "0.5",
        "--dev-run",
        "dev-run",
        "--runs-dir",
        str(tmp_path),
    ]

    assert cli.main(arguments) == 0
    content = path.read_bytes()
    assert cli.main(arguments) == 1

    assert path.read_bytes() == content
    assert "już istnieje" in capsys.readouterr().err


def test_history_rejects_other_dataset_also_after_invalid_run() -> None:
    earlier = audit_run_evidence(
        _test_run("interrupted", invalid_reasons=("incomplete",))
    )

    check_audit_test_history([earlier], dataset_sha256=earlier.dataset_sha256)
    with pytest.raises(AuditGateError, match="interrupted"):
        check_audit_test_history([earlier], dataset_sha256="0" * 64)


def test_freeze_rejects_thresholds_after_any_test_run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    path = tmp_path / "audit-decision.json"
    monkeypatch.setattr(cli, "DEFAULT_AUDIT_DECISION_PATH", path)
    monkeypatch.setattr(cli, "load_audit_dataset", lambda *_, **__: dataset("dev"))
    monkeypatch.setattr(cli, "_DEFAULT_EVAL_DIR", tmp_path / "default")
    name = "audit-test-assigned-docs-20260101T000000Z"
    write_audit_run(tmp_path / "default", _test_run(name))
    write_audit_run(tmp_path, artifact("dev-run"))

    code = cli.main(
        [
            "eval-freeze-audit-thresholds",
            "--claim-threshold",
            "0.75",
            "--note-threshold",
            "0.5",
            "--dev-run",
            "dev-run",
            "--runs-dir",
            str(tmp_path),
        ]
    )

    assert code == 1
    assert not path.exists()
    assert name in capsys.readouterr().err
