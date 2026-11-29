"""Raport ewaluacji audytu z wymyślonych zapisów przebiegów."""

from pathlib import Path

import pytest

from app import cli
from app.evals.audit_dataset import load_audit_dataset
from app.evals.audit_decision import AuditDecision
from app.evals.audit_report import LIMITATIONS, render_audit_report
from app.evals.audit_runner import AuditRunArtifact, write_audit_run
from app.evals.dataset import DatasetError
from tests.evals.audit_artifacts import artifact


def _decision(
    official: AuditRunArtifact | None = None,
    *,
    claim_threshold: float = 0.75,
) -> AuditDecision:
    return AuditDecision(
        claim_threshold=claim_threshold,
        note_threshold=0.5,
        config_sha256=artifact("any").config_sha256,
        dev_run="audit-dev-assigned-docs-1",
        dev_dataset_sha256="d" * 64,
        frozen_at="2026-11-29T10:00:00+00:00",
        official_test_run=None if official is None else official.run_name,
        test_dataset_sha256=None if official is None else official.dataset_sha256,
    )


def _section(report: str, title: str, end: str) -> str:
    return report.split(f"\n## {title}\n")[1].split(f"\n## {end}\n")[0]


def test_report_lists_metrics_and_wrong_ids_without_document_text() -> None:
    runs = [
        artifact("audit-dev-assigned-docs-1", wrong=("C1",), failed=("C2",)),
        artifact("audit-dev-assigned-docs-2"),
        artifact("audit-dev-full-corpus-1", scope="full-corpus"),
    ]

    report = render_audit_report(runs, notes=["Uwaga testowa."])

    assert "secretive" not in report
    assert "Pochodzenie etykiet: z opisów pilotażu, zatwierdzone przez" in report
    assert "ręcznie utworzone" not in report
    assert "Progi nie są jeszcze zamrożone" in report
    assert "| `C1` | `C1-2` | `insufficient` | `contradicted` | 1 |" in report
    assert "| `C2` | `C2-1` | `supported` | `błąd` | — |" in report
    assert "| `C1` | `partial` | `contradiction` |" in report
    assert "- Nieudane audyty: `C2`" in report
    assert "| Przypadki (n) | 2 z 2 |" in report
    assert "| Tezy wzorcowe (n) | 4 |" in report
    # Rozrzut ważnych przebiegów i zestawienie obu zakresów.
    assert "| Miara | `assigned-docs` | `full-corpus` |" in report
    assert "| Ważne przebiegi | 2 | 1 |" in report
    assert "| Zgodność tez | 1/4 (25.0%) – 4/4 (100.0%) | 4/4 (100.0%) |" in report
    for run in runs:
        assert f"#### `{run.run_name}`" in report
        assert run.dataset_sha256 in report
        assert run.config_sha256 in report
    assert "Brak przebiegów w raporcie." in _section(report, "Test", "Ograniczenia")
    for limitation in LIMITATIONS:
        assert limitation in report
    assert report.rstrip().endswith("## Uwagi użytkownika\n\n- Uwaga testowa.")


def test_invalid_run_is_listed_but_left_out_of_spread() -> None:
    report = render_audit_report(
        [
            artifact("dev-valid"),
            artifact("dev-invalid", wrong=("C1",), invalid_reasons=("bm25_fallback",)),
        ]
    )

    assert "NIEWAŻNY (bm25_fallback)" in report
    assert "| Zgodność tez | 4/4 (100.0%) | n/d |" in report


@pytest.mark.parametrize(
    ("claim_threshold", "outcome"), [(0.75, "spełnione"), (0.76, "niespełnione")]
)
def test_verdict_comes_from_official_run(claim_threshold: float, outcome: str) -> None:
    official = artifact(
        "audit-test-assigned-docs-1",
        split="test",
        wrong=("C1",),
        started_at="2026-12-01T10:00:00+00:00",
    )
    later = artifact(
        "audit-test-assigned-docs-2",
        split="test",
        started_at="2026-12-01T11:00:00+00:00",
    )

    report = render_audit_report(
        [artifact("dev-run"), official, later],
        decision=_decision(official, claim_threshold=claim_threshold),
    )

    assert f"**Wynik reguły progowej: {outcome}.**" in report
    assert "## Dev" in report
    # Nieznany zestaw nie dostaje cudzego opisu ani deklaracji o ręcznych etykietach.
    assert "raport ich nie opisuje; zobacz pole `label_origin` zestawu." in report
    assert "asystent AI" not in report
    assert "sporne" not in report
    assert "ręczne" not in report


def test_frozen_test_dataset_label_authorship_is_reported_as_disputed() -> None:
    frozen = load_audit_dataset(Path("evals/audit-test-dataset.json"), split="test")
    run = artifact("audit-test-assigned-docs-1", split="test").model_copy(
        update={"dataset_sha256": frozen.dataset_sha256}
    )

    report = render_audit_report([run])
    section = _section(report, "Test", "Ograniczenia")
    limitations = report.split("\n## Ograniczenia\n")[1]

    assert "authored by an AI assistant" in frozen.dataset.label_origin
    assert "źródła są sprzeczne" in section
    assert "napisał asystent AI na prośbę użytkownika" in section
    assert "napisał je człowiek bez AI" in section
    assert "oświadczenia nie zweryfikowano" in section
    assert "- Autorstwo etykiet testowych jest sporne" in limitations


def test_report_rejects_official_run_that_was_not_first() -> None:
    first = artifact("first", split="test", started_at="2026-12-01T10:00:00+00:00")
    second = artifact("second", split="test", started_at="2026-12-01T11:00:00+00:00")

    with pytest.raises(DatasetError, match="pierwszy ważny"):
        render_audit_report([first, second], decision=_decision(second))
    with pytest.raises(DatasetError, match="Brak zapisu"):
        render_audit_report([second], decision=_decision(first))


def test_unrecorded_test_run_gives_no_verdict() -> None:
    report = render_audit_report(
        [artifact("pending", split="test")], decision=_decision()
    )

    assert "`pending` nie jest zapisany w decyzji" in report
    assert "Wynik reguły progowej" not in report


def test_cli_report_adds_every_test_run_from_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        cli, "DEFAULT_AUDIT_DECISION_PATH", tmp_path / "audit-decision.json"
    )
    invalid = artifact(
        "audit-test-assigned-docs-1", split="test", invalid_reasons=("incomplete",)
    )
    for run in (artifact("audit-dev-assigned-docs-1"), invalid):
        write_audit_run(tmp_path, run)
    (tmp_path / "audit-test-template.json").write_text("not a run", encoding="utf-8")
    out = tmp_path / "report.md"

    code = cli.main(
        [
            "eval-report-audit",
            "--run",
            "audit-dev-assigned-docs-1",
            "--runs-dir",
            str(tmp_path),
            "--out",
            str(out),
            "--note",
            "Uwaga.",
        ]
    )

    assert code == 0
    report = out.read_text(encoding="utf-8")
    test_section = _section(report, "Test", "Ograniczenia")
    assert "#### `audit-test-assigned-docs-1`" in test_section
    assert "NIEWAŻNY (incomplete)" in test_section
    assert "- Uwaga." in report
