"""Raport Markdown ewaluacji audytu, liczony tylko z surowych zapisów.

Raport jest commitowany, więc nie zawiera treści TechQA: tylko identyfikatory,
hashe i liczby. Z zapisu nie wolno przenosić tez, notatek, cytatów, uzasadnień,
zapytań ani komunikatów błędów.
"""

from collections.abc import Callable, Sequence
from typing import get_args

from app.evals.audit_decision import (
    AuditDecision,
    AuditScope,
    official_test_candidates,
    thresholds_met,
)
from app.evals.audit_metrics import (
    CLAIM_CATEGORIES,
    CLAIM_OUTCOMES,
    NOTE_CATEGORIES,
    NOTE_OUTCOMES,
    Agreement,
    AuditRunMetrics,
)
from app.evals.audit_runner import AuditRunArtifact, audit_run_evidence
from app.evals.dataset import DatasetError, Split
from app.evals.report import _fmt_ms, _fmt_pct

SCOPES: tuple[AuditScope, ...] = get_args(AuditScope)

# Stałe opisy: `label_origin` z zapisu to wolny tekst, więc nie trafia do raportu.
_DEV_LABEL_ORIGIN = "z opisów pilotażu, zatwierdzone przez właściciela projektu"
# Opis testu jest przypisany do hasha zestawu, żeby nie przeszedł na inny zestaw.
_TEST_LABEL_ORIGINS: dict[str, str] = {
    "5a0a66e94b157a73241778c766503b2d309fe26505111237be404e21c122f8d3": (
        "źródła są sprzeczne. Według `label_origin` zestawu sprawy, tezy i etykiety"
        " napisał asystent AI na prośbę użytkownika i człowiek nie oznaczył ich"
        " niezależnie. Według oświadczenia użytkownika z 2026-11-29, złożonego po"
        " testach, napisał je człowiek bez AI. Pochodzenia zdania w `label_origin`"
        " nie wyjaśniono, a oświadczenia nie zweryfikowano"
    ),
}
_DISPUTED_LABELS_LIMITATION = (
    "Autorstwo etykiet testowych jest sporne, więc wyniku testu nie należy"
    " traktować jako potwierdzonej zgodności z niezależnymi ludzkimi etykietami."
)
_UNKNOWN_TEST_LABEL_ORIGIN = (
    "raport ich nie opisuje; zobacz pole `label_origin` zestawu"
)
_SPLIT_TITLES: dict[Split, str] = {"dev": "Dev", "test": "Test"}
_OUTCOME_LABELS = {"missing": "brak", "error": "błąd"}

LIMITATIONS = (
    "Pilotaż (dev) to tylko 3 sprawy źródłowe w skorelowanych wariantach, więc"
    " przypadki dev nie są niezależne.",
    "Próba jest mała, więc p95 czasu jest bliskie maksimum.",
    "Zakres `assigned-docs` nie mierzy błędów wyszukiwania w korpusie.",
    "W zakresie `full-corpus` etykiety mogą nie obowiązywać, bo przygotowano je"
    " względem przypisanych dokumentów. Ten tryb jest tylko informacyjny.",
    "Czas obejmuje wykonanie grafu audytu, bez API i bez zapisu postępu.",
)


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    def line(cells: Sequence[str]) -> str:
        return "| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |"

    return [line(header), line(["---"] * len(header)), *(line(row) for row in rows)]


def _label(value: str) -> str:
    return f"`{_OUTCOME_LABELS.get(value, value)}`"


def _agreement(value: Agreement) -> str:
    return f"{value.correct}/{value.total} ({_fmt_pct(value.value)})"


def _validity(run: AuditRunArtifact) -> str:
    if run.valid:
        return "ważny"
    return f"NIEWAŻNY ({', '.join(run.invalid_reasons)})"


def _check_official_run(
    decision: AuditDecision, runs: Sequence[AuditRunArtifact]
) -> AuditRunArtifact:
    """Rozstrzygający przebieg musi być w raporcie i zgadzać się z decyzją."""
    name = decision.official_test_run
    official = next((run for run in runs if run.run_name == name), None)
    if official is None:
        raise DatasetError(
            f"Brak zapisu rozstrzygającego przebiegu testowego {name} z decyzji"
        )
    candidates = official_test_candidates(
        decision, [audit_run_evidence(run) for run in runs]
    )
    if name not in {candidate.run_name for candidate in candidates}:
        raise DatasetError(
            f"Przebieg {name} nie może rozstrzygać: wymagany jest ważny przebieg"
            " testowy assigned-docs z konfiguracją z decyzji"
        )
    if candidates[0].run_name != name:
        raise DatasetError(
            f"Rozstrzyga pierwszy ważny przebieg testowy, a {candidates[0].run_name}"
            f" jest wcześniejszy niż zapisany w decyzji {name}"
        )
    if official.dataset_sha256 != decision.test_dataset_sha256:
        raise DatasetError(
            f"Hash zestawu przebiegu {name} różni się od zapisanego w decyzji"
        )
    return official


def _decision_section(
    decision: AuditDecision | None, runs: Sequence[AuditRunArtifact]
) -> list[str]:
    lines = ["## Progi i wynik", ""]
    if decision is None:
        return [*lines, "Progi nie są jeszcze zamrożone, więc nie ma wyniku.", ""]
    lines.extend(
        [
            *_table(
                ["Pole", "Wartość"],
                [
                    ["Próg zgodności tez", f"{decision.claim_threshold}"],
                    ["Próg zgodności notatek", f"{decision.note_threshold}"],
                    ["Przebieg dev decyzji", f"`{decision.dev_run}`"],
                    ["Hash zestawu dev", f"`{decision.dev_dataset_sha256}`"],
                    ["Hash konfiguracji", f"`{decision.config_sha256}`"],
                    ["Zamrożono (UTC)", f"`{decision.frozen_at}`"],
                    [
                        "Rozstrzygający przebieg testowy",
                        f"`{decision.official_test_run or 'brak'}`",
                    ],
                    [
                        "Hash zestawu testowego",
                        f"`{decision.test_dataset_sha256 or 'brak'}`",
                    ],
                ],
            ),
            "",
            "Progi są spełnione, gdy w rozstrzygającym przebiegu testowym zgodność"
            " tez jest co najmniej równa progowi tez **i** zgodność notatek co"
            " najmniej równa progowi notatek.",
            "",
        ]
    )
    if decision.official_test_run is None:
        pending = official_test_candidates(
            decision, [audit_run_evidence(run) for run in runs]
        )
        if pending:
            return [
                *lines,
                f"**Uwaga:** ważny przebieg testowy `{pending[0].run_name}` nie jest"
                " zapisany w decyzji, więc raport nie podaje wyniku. Zapisze go"
                " następne uruchomienie `eval-audit --split test`.",
                "",
            ]
        return [*lines, "Brak rozstrzygającego przebiegu testowego.", ""]

    metrics = _check_official_run(decision, runs).evaluation.metrics
    outcome = "spełnione" if thresholds_met(decision, metrics) else "niespełnione"
    return [
        *lines,
        f"Zgodność tez: {_agreement(metrics.claim_agreement)}, zgodność notatek:"
        f" {_agreement(metrics.note_agreement)}.",
        "",
        f"**Wynik reguły progowej: {outcome}.**",
        "",
    ]


def _range(values: Sequence[float], render: Callable[[float], str]) -> str:
    low, high = render(min(values)), render(max(values))
    return low if low == high else f"{low} – {high}"


def _agreement_range(values: Sequence[Agreement]) -> str:
    ordered = sorted(values, key=lambda value: value.value or 0.0)
    low, high = _agreement(ordered[0]), _agreement(ordered[-1])
    return low if low == high else f"{low} – {high}"


def _count_range(values: Sequence[int]) -> str:
    return _range([float(value) for value in values], lambda value: f"{value:.0f}")


def _latency_range(values: Sequence[float | None]) -> str:
    known = [value for value in values if value is not None]
    return _range(known, _fmt_ms) if known else "n/d"


def _measures(runs: Sequence[AuditRunMetrics]) -> dict[str, str]:
    """Rozrzut każdej miary w niepustej grupie przebiegów."""
    values = {
        "Zgodność tez": _agreement_range([m.claim_agreement for m in runs]),
        "Zgodność notatek": _agreement_range([m.note_agreement for m in runs]),
    }
    for claim in CLAIM_CATEGORIES:
        values[f"Tezy `{claim}`"] = _agreement_range(
            [m.claim_categories[claim].agreement for m in runs]
        )
    for note in NOTE_CATEGORIES:
        values[f"Notatki `{note}`"] = _agreement_range(
            [m.note_categories[note].agreement for m in runs]
        )
    for level, confusions in (
        ("Tezy", [m.claim_confusion for m in runs]),
        ("Notatki", [m.note_confusion for m in runs]),
    ):
        values[f"{level}: brak dowodu → sprzeczność"] = _count_range(
            [c.insufficient_as_contradiction for c in confusions]
        )
        values[f"{level}: sprzeczność → brak dowodu"] = _count_range(
            [c.contradiction_as_insufficient for c in confusions]
        )
    values["Niedopasowane tezy wzorcowe"] = _count_range(
        [m.missing_expected_claims for m in runs]
    )
    values["Nadmiarowe tezy"] = _count_range([m.extra_claims for m in runs])
    values["Nieudane audyty"] = _count_range([m.errors.failed_audits for m in runs])
    values["Notatki jako `błąd`"] = _count_range(
        [m.errors.notes_as_error for m in runs]
    )
    values["Czas: mediana"] = _latency_range([m.latency_median_ms for m in runs])
    values["Czas: p95"] = _latency_range([m.latency_p95_ms for m in runs])
    return values


def _spread_section(runs: Sequence[AuditRunArtifact]) -> list[str]:
    rows = [
        [
            f"`{run.run_name}`",
            f"`{run.scope}`",
            _validity(run),
            _agreement(run.evaluation.metrics.claim_agreement),
            _agreement(run.evaluation.metrics.note_agreement),
            _fmt_ms(run.evaluation.metrics.latency_median_ms),
            _fmt_ms(run.evaluation.metrics.latency_p95_ms),
        ]
        for scope in SCOPES
        for run in runs
        if run.scope == scope
    ]
    valid = {
        scope: [
            run.evaluation.metrics for run in runs if run.scope == scope and run.valid
        ]
        for scope in SCOPES
    }
    measured = {scope: _measures(group) for scope, group in valid.items() if group}
    names = next(iter(measured.values()), {})
    comparison = [
        ["Ważne przebiegi", *(str(len(valid[scope])) for scope in SCOPES)],
        *(
            [name, *(measured.get(scope, {}).get(name, "n/d") for scope in SCOPES)]
            for name in names
        ),
    ]
    warnings: list[str] = []
    for label, hashes in (
        ("konfiguracji", {run.config_sha256 for run in runs if run.valid}),
        ("zestawu", {run.dataset_sha256 for run in runs if run.valid}),
    ):
        if len(hashes) > 1:
            warnings.extend(
                [
                    f"**Uwaga:** ważne przebiegi mają różne hashe {label}, więc"
                    " rozrzut i zestawienie zakresów nie porównują tego samego.",
                    "",
                ]
            )
    return [
        "### Rozrzut między przebiegami",
        "",
        *_table(
            [
                "Przebieg",
                "Zakres",
                "Ważność",
                "Zgodność tez",
                "Zgodność notatek",
                "Mediana",
                "p95",
            ],
            rows,
        ),
        "",
        "### Zestawienie zakresów",
        "",
        "Najmniejsza i największa wartość z ważnych przebiegów.",
        "",
        *warnings,
        *_table(["Miara", *(f"`{scope}`" for scope in SCOPES)], comparison),
        "",
    ]


def _summary_table(run: AuditRunArtifact) -> list[str]:
    metrics = run.evaluation.metrics
    errors = metrics.errors
    reference = run.langfuse
    langfuse = (
        "brak odnośnika"
        if reference is None
        else f"`{reference.experiment_name}`, ID"
        f" `{reference.experiment_id or 'brak'}`, {reference.url or 'brak URL'}"
    )
    return _table(
        ["Pole", "Wartość"],
        [
            ["Ważność", _validity(run)],
            ["Zakres", f"`{run.scope}`"],
            ["Start (UTC)", f"`{run.started_at}`"],
            ["Przypadki (n)", f"{metrics.n_cases} z {run.dataset_items_total}"],
            ["Tezy wzorcowe (n)", str(metrics.n_expected_claims)],
            ["Zgodność tez", _agreement(metrics.claim_agreement)],
            ["Zgodność notatek", _agreement(metrics.note_agreement)],
            [
                "Niedopasowane tezy wzorcowe (`brak`)",
                str(metrics.missing_expected_claims),
            ],
            ["Nadmiarowe tezy systemu", str(metrics.extra_claims)],
            ["Audyty bez tez", str(metrics.audits_without_claims)],
            ["Nieudane audyty", str(errors.failed_audits)],
            ["Audyty z błędem tezy", str(errors.audits_with_claim_errors)],
            [
                "Tezy systemu z błędem (także nadmiarowe)",
                str(errors.system_claims_with_error),
            ],
            ["Tezy wzorcowe jako `błąd`", str(errors.expected_claims_as_error)],
            ["Notatki jako `błąd`", str(errors.notes_as_error)],
            ["Spadki do BM25", str(run.fallback_count)],
            [
                "Brakujące wektory",
                "brak danych"
                if run.missing_vectors is None
                else str(run.missing_vectors),
            ],
            ["Commit git", f"`{run.git_commit or 'brak danych'}`"],
            [
                "Niezatwierdzone zmiany",
                {True: "tak", False: "nie", None: "brak danych"}[run.git_dirty],
            ],
            ["Czas: mediana", _fmt_ms(metrics.latency_median_ms)],
            ["Czas: p95", _fmt_ms(metrics.latency_p95_ms)],
            ["Hash zestawu", f"`{run.dataset_sha256}`"],
            ["Hash konfiguracji", f"`{run.config_sha256}`"],
            ["Reguły oceny", f"`{metrics.rules_version}`"],
            ["Langfuse", langfuse],
        ],
    )


def _metric_tables(metrics: AuditRunMetrics) -> list[str]:
    categories = [
        *(
            ("tezy", f"`{claim}`", metrics.claim_categories[claim])
            for claim in CLAIM_CATEGORIES
        ),
        *(
            ("notatki", f"`{note}`", metrics.note_categories[note])
            for note in NOTE_CATEGORIES
        ),
    ]
    category_rows = [
        [level, name, _agreement(value.agreement), _agreement(value.precision)]
        for level, name, value in categories
    ]
    claim_rows = [
        [
            f"`{expected}`",
            *(str(metrics.claim_matrix[expected][out]) for out in CLAIM_OUTCOMES),
        ]
        for expected in CLAIM_CATEGORIES
    ]
    note_rows = [
        [
            f"`{expected}`",
            *(str(metrics.note_matrix[expected][out]) for out in NOTE_OUTCOMES),
        ]
        for expected in NOTE_CATEGORIES
    ]
    return [
        "##### Kategorie",
        "",
        *_table(
            [
                "Poziom",
                "Kategoria",
                "Zgodność (trafne / wzorcowe)",
                "Precyzja (trafne / przewidziane)",
            ],
            category_rows,
        ),
        "",
        "Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).",
        "",
        "##### Macierz tez (wiersze: wzorzec)",
        "",
        *_table(["Wzorzec", *(_label(out) for out in CLAIM_OUTCOMES)], claim_rows),
        "",
        "##### Macierz notatek (wiersze: wzorzec)",
        "",
        *_table(["Wzorzec", *(_label(out) for out in NOTE_OUTCOMES)], note_rows),
        "",
        "##### Pomylenie braku dowodu ze sprzecznością",
        "",
        *_table(
            ["Poziom", "brak dowodu → sprzeczność", "sprzeczność → brak dowodu"],
            [
                [
                    level,
                    str(confusion.insufficient_as_contradiction),
                    str(confusion.contradiction_as_insufficient),
                ]
                for level, confusion in (
                    ("tezy", metrics.claim_confusion),
                    ("notatki", metrics.note_confusion),
                )
            ],
        ),
        "",
    ]


def _review_section(run: AuditRunArtifact) -> list[str]:
    """Identyfikatory błędnych wyników, bez treści tez, notatek i błędów."""
    cases = run.evaluation.cases
    wrong_notes = [
        [f"`{case.item_id}`", _label(case.expected_note), _label(case.note_outcome)]
        for case in cases
        if case.note_outcome != case.expected_note
    ]
    wrong_claims = [
        [
            f"`{case.item_id}`",
            f"`{claim.claim_id}`",
            _label(claim.expected),
            _label(claim.outcome),
            "—"
            if claim.matched_claim_index is None
            else str(claim.matched_claim_index),
        ]
        for case in cases
        for claim in case.claims
        if claim.outcome != claim.expected
    ]

    def indexed(pairs: Sequence[tuple[str, list[int]]]) -> str:
        listed = [
            f"`{item_id}` (claim_index {', '.join(str(i) for i in indexes)})"
            for item_id, indexes in pairs
            if indexes
        ]
        return "; ".join(listed) or "brak"

    def named(ids: Sequence[str]) -> str:
        return ", ".join(f"`{item_id}`" for item_id in ids) or "brak"

    return [
        "##### Błędne wyniki: notatki",
        "",
        *(
            _table(["Przypadek", "Wzorzec", "Wynik"], wrong_notes)
            if wrong_notes
            else ["Brak."]
        ),
        "",
        "##### Błędne wyniki: tezy",
        "",
        *(
            _table(
                ["Przypadek", "Teza", "Wzorzec", "Wynik", "claim_index systemu"],
                wrong_claims,
            )
            if wrong_claims
            else ["Brak."]
        ),
        "",
        "- Nieudane audyty: "
        + named([case.item_id for case in cases if case.audit_failed]),
        "- Audyty bez tez: "
        + named([case.item_id for case in cases if case.no_claims]),
        "- Nadmiarowe tezy: "
        + indexed([(case.item_id, case.extra_claim_indexes) for case in cases]),
        "- Tezy z błędem: "
        + indexed([(case.item_id, case.error_claim_indexes) for case in cases]),
        "",
    ]


def _label_origins(split: Split, runs: Sequence[AuditRunArtifact]) -> list[str]:
    if split == "dev":
        return [f"Pochodzenie etykiet: {_DEV_LABEL_ORIGIN}.", ""]
    lines: list[str] = []
    for sha256 in sorted({run.dataset_sha256 for run in runs}):
        origin = _TEST_LABEL_ORIGINS.get(sha256, _UNKNOWN_TEST_LABEL_ORIGIN)
        lines.extend([f"Pochodzenie etykiet (zestaw `{sha256[:12]}`): {origin}.", ""])
    return lines


def _split_section(split: Split, runs: Sequence[AuditRunArtifact]) -> list[str]:
    title = _SPLIT_TITLES[split]
    selected = sorted(
        (run for run in runs if run.split == split),
        key=lambda run: (run.scope, run.started_at, run.run_name),
    )
    if not selected:
        return [f"## {title}", "", "Brak przebiegów w raporcie.", ""]
    lines = [
        f"## {title}",
        "",
        *_label_origins(split, selected),
        *_spread_section(selected),
        "### Przebiegi",
        "",
    ]
    for run in selected:
        lines.extend(
            [
                f"#### `{run.run_name}`",
                "",
                *_summary_table(run),
                "",
                *_metric_tables(run.evaluation.metrics),
                *_review_section(run),
            ]
        )
    return lines


def render_audit_report(
    runs: Sequence[AuditRunArtifact],
    *,
    decision: AuditDecision | None = None,
    notes: Sequence[str] = (),
) -> str:
    """Raport z podanych przebiegów; `notes` to dosłowne uwagi użytkownika.

    Wywołujący przekazuje wszystkie przebiegi testowe z katalogu, także nieważne.
    """
    if not runs:
        raise DatasetError("Raport wymaga co najmniej jednego przebiegu")
    if len({run.run_name for run in runs}) != len(runs):
        raise DatasetError("Przebieg występuje w raporcie więcej niż raz")
    lines = [
        "# Raport ewaluacji audytu (S-11)",
        "",
        "Treść tez, notatek i cytatów oraz komunikaty błędów są tylko w lokalnych"
        " zapisach `data/evals/<nazwa przebiegu>.json` (`cases[].execution`; tezy"
        " systemu wskazuje `claim_index`). Treść tez wzorcowych jest w zestawie, pod"
        " identyfikatorem przypadku i tezy.",
        "",
    ]
    if any(run.langfuse is None for run in runs):
        lines.extend(
            [
                "> [!WARNING]",
                "> Co najmniej jeden przebieg nie ma odnośnika do eksperymentu w"
                " Langfuse.",
                "",
            ]
        )
    lines.extend(_decision_section(decision, runs))
    lines.extend(_split_section("dev", runs))
    lines.extend(_split_section("test", runs))
    limitations = list(LIMITATIONS)
    # Każdy zestaw opisany w `_TEST_LABEL_ORIGINS` ma sporne autorstwo etykiet.
    if any(r.split == "test" and r.dataset_sha256 in _TEST_LABEL_ORIGINS for r in runs):
        limitations.insert(0, _DISPUTED_LABELS_LIMITATION)
    lines.extend(["## Ograniczenia", "", *(f"- {text}" for text in limitations), ""])
    if notes:
        lines.extend(["## Uwagi użytkownika", "", *(f"- {note}" for note in notes), ""])
    return "\n".join(lines)
