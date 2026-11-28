"""Raport Markdown porównania wyszukiwania, liczony tylko z surowych zapisów.

Raport jest commitowany, więc nie zawiera treści TechQA: tylko identyfikatory,
hashe i liczby.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.evals.dataset import DatasetError
from app.evals.report import _fmt_ms, _fmt_pct
from app.evals.retrieval_artifact import (
    RetrievalRunArtifact,
    RunComparison,
    dev_run_evidence,
)
from app.evals.retrieval_dataset import (
    BASELINE_METHOD,
    CANDIDATE_METHODS,
    PRIMARY_K,
    PRIMARY_METRIC,
    DecisionOutcome,
    RetrievalDecision,
    apply_decision_rule,
    parse_decision,
    select_candidate_method,
)

# Liczba grup identycznych pytań z profilu danych (`docs/raport-techqa.md`).
PROFILE_DUPLICATE_QUESTION_GROUPS = 19


@dataclass(frozen=True)
class EmbeddingBuildFacts:
    """Fakty o budowie wektorów, podane przez operatora (nie ma ich w przebiegu)."""

    chunks: int | None = None
    seconds: float | None = None
    batch_size: int | None = None
    hardware: str | None = None


@dataclass(frozen=True)
class RepeatRun:
    """Drugi przebieg testowy i wynik porównania z pierwszym."""

    run_name: str
    comparison: RunComparison


def check_report_inputs(
    dev: RetrievalRunArtifact, test: RetrievalRunArtifact
) -> RetrievalDecision:
    """Przebiegi muszą pasować do siebie i do zamrożonej decyzji."""
    if dev.result.split != "dev" or test.result.split != "test":
        raise DatasetError("Raport wymaga przebiegu dev i przebiegu test")
    decision = parse_decision(test.result.dataset.decision)
    if decision is None:
        raise DatasetError("Przebieg testowy nie ma zamrożonej decyzji")
    if not (
        dev.result.config_sha256 == test.result.config_sha256 == decision.config_sha256
    ):
        raise DatasetError("Przebiegi i decyzja mają różne hashe konfiguracji")
    if decision.dev_run != dev.run.run_name:
        raise DatasetError(
            f"Decyzja wskazuje przebieg dev {decision.dev_run}, a podano"
            f" {dev.run.run_name}"
        )
    candidate = select_candidate_method(
        {
            method: sum(hit for _, hit in hits.values())
            for method, hits in dev_run_evidence(dev).hits.items()
        }
    )
    if candidate != decision.candidate_method:
        raise DatasetError(
            f"Kandydat z przebiegu dev ({candidate}) różni się od zapisanego w"
            f" decyzji ({decision.candidate_method})"
        )
    return decision


def decision_outcome(
    decision: RetrievalDecision, test: RetrievalRunArtifact
) -> DecisionOutcome:
    return apply_decision_rule(
        decision,
        {
            result.method: result.metrics.recall_chunks[PRIMARY_K]
            for result in test.result.methods
        },
    )


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    return [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
        *("| " + " | ".join(row) + " |" for row in rows),
    ]


def _measure_table(
    run: RetrievalRunArtifact, measure: str, ks: Sequence[int]
) -> list[str]:
    rows = []
    for result in run.result.methods:
        values: Mapping[int, float] = (
            result.metrics.recall_chunks
            if measure == "recall_chunks"
            else result.metrics.recall_docs
        )
        rows.append(
            [
                f"`{result.method}`",
                str(result.metrics.n),
                *(_fmt_pct(values[k]) for k in ks),
            ]
        )
    return _table(["Metoda", "n", *(f"@{k}" for k in ks)], rows)


def _results_section(title: str, run: RetrievalRunArtifact) -> list[str]:
    ks = run.result.config.ks
    dataset = run.result.dataset
    failed = [
        f"`{result.method}`: {result.metrics.query_errors} z {result.metrics.n}"
        for result in run.result.methods
        if result.metrics.query_errors
    ]
    error_note = (
        [
            "Zapytania niewykonane (`tsquery is too complex`), liczone jako brak"
            f" trafienia: {'; '.join(failed)}.",
            "",
        ]
        if failed
        else []
    )
    return [
        f"## {title}",
        "",
        f"Pytania splitu: {dataset.total_items}, wykluczone `invalid`:"
        f" {dataset.invalid_count}, w metrykach n = {dataset.active_count}"
        f" (w tym `unclear`: {dataset.unclear_count}).",
        "",
        *error_note,
        "### `recall_chunks@k` (miara główna)",
        "",
        *_measure_table(run, "recall_chunks", ks),
        "",
        "### `recall_docs@k` (miara dodatkowa)",
        "",
        *_measure_table(run, "recall_docs", ks),
        "",
        "### `mrr_docs`",
        "",
        *_table(
            ["Metoda", "n", "`mrr_docs`"],
            [
                [
                    f"`{result.method}`",
                    str(result.metrics.n),
                    f"{result.metrics.mrr_docs:.3f}",
                ]
                for result in run.result.methods
            ],
        ),
        "",
    ]


def _decision_section(
    decision: RetrievalDecision,
    outcome: DecisionOutcome,
    test: RetrievalRunArtifact,
) -> list[str]:
    def primary(method: str) -> str:
        metrics = test.result.method_result(method).metrics
        return f"{_fmt_pct(metrics.recall_chunks[PRIMARY_K])} (n = {metrics.n})"

    candidate = decision.candidate_method
    return [
        "## Decyzja i wynik reguły z testu",
        "",
        f"Kandydat to metoda z najwyższym `{PRIMARY_METRIC}` na dev spośród"
        f" {', '.join(f'`{method}`' for method in CANDIDATE_METHODS)} (remis w tej"
        " kolejności). Metody FTS to tylko punkt odniesienia. Reguła na teście:"
        " domyślna metoda zmienia się na kandydata tylko wtedy, gdy kandydat to nie"
        f" `{BASELINE_METHOD}`, jego `{PRIMARY_METRIC}` jest wyższe niż"
        f" `{BASELINE_METHOD}` i co najmniej równe progowi.",
        "",
        *_table(
            ["Pole", "Wartość"],
            [
                ["Kandydat (`candidate_method`)", f"`{candidate}`"],
                ["Próg (`threshold`)", f"{decision.threshold}"],
                ["Przebieg dev decyzji", f"`{decision.dev_run}`"],
                ["Zamrożono (UTC)", f"`{decision.frozen_at}`"],
                [f"Test `{PRIMARY_METRIC}`: kandydat", primary(candidate)],
                [
                    f"Test `{PRIMARY_METRIC}`: `{BASELINE_METHOD}`",
                    primary(BASELINE_METHOD),
                ],
                [
                    "Kandydat potwierdzony",
                    "tak" if outcome.candidate_confirmed else "nie",
                ],
                ["Domyślna metoda według reguły", f"`{outcome.default_method}`"],
            ],
        ),
        "",
        outcome.reason,
        "",
    ]


def _latency_section(test: RetrievalRunArtifact) -> list[str]:
    depth = test.result.config.retrieval_params.candidate_depth
    rows = [
        [f"`{method}`", str(stats.n), _fmt_ms(stats.p50_ms), _fmt_ms(stats.p95_ms)]
        for method, stats in test.run.retrieval_latency.items()
    ]
    embedding = test.run.embedding_latency
    if embedding is not None:
        rows.append(
            [
                "embedding pytania",
                str(embedding.n),
                _fmt_ms(embedding.p50_ms),
                _fmt_ms(embedding.p95_ms),
            ]
        )
    return [
        "## Czas wyszukiwania (przebieg testowy)",
        "",
        f"Zapytania po kolei, po {depth} fragmentów. Czas metody obejmuje SQL"
        " (w `hybrid` dwa zapytania i fuzję), bez embeddingu pytania, który jest"
        " mierzony osobno i liczony raz dla `vector` i `hybrid`. To nie jest czas"
        " odpowiedzi aplikacji (tam k jest mniejsze).",
        "",
        *_table(["Etap", "n", "p50", "p95"], rows),
        "",
    ]


def _reproducibility_section(
    dev: RetrievalRunArtifact,
    test: RetrievalRunArtifact,
    build: EmbeddingBuildFacts,
    repeat: RepeatRun | None,
) -> list[str]:
    config = test.result.config
    params = config.retrieval_params

    def known(value: object, suffix: str = "") -> str:
        return "nie podano" if value is None else f"{value}{suffix}"

    experiments = [
        [
            run.result.split,
            f"`{method}`",
            f"`{reference.experiment_name}`",
            f"`{reference.experiment_id or 'brak'}`",
            reference.url or "brak",
        ]
        for run in (dev, test)
        for method, reference in run.run.langfuse.items()
    ]
    if repeat is None:
        repeat_line = (
            "Nie dołączono drugiego przebiegu testowego, więc raport nie potwierdza"
            " odtwarzalności."
        )
    elif repeat.comparison.identical:
        repeat_line = (
            f"Drugi przebieg testowy `{repeat.run_name}`: sekcje `result` obu"
            " surowych zapisów są identyczne."
        )
    else:
        repeat_line = (
            f"**Drugi przebieg testowy `{repeat.run_name}` dał inny wynik:** "
            + "; ".join(repeat.comparison.differences)
        )
    if repeat is not None:
        repeat_line += (
            " Pytania o różnym wektorze zapytania między przebiegami:"
            f" {repeat.comparison.differing_query_vectors}."
        )

    return [
        "## Odtwarzalność",
        "",
        *_table(
            ["Parametr", "Wartość"],
            [
                ["Hash konfiguracji przebiegu", f"`{test.result.config_sha256}`"],
                ["Migawka", f"`{config.snapshot_id}`"],
                ["Hash `train.json`", f"`{config.train_json_sha256}`"],
                ["Hash zestawu pytań (bez `decision`)", f"`{config.dataset_sha256}`"],
                ["Zestaw fragmentów", f"`{config.chunk_set_id}`"],
                ["Hash konfiguracji chunkera", f"`{config.chunker_config_sha256}`"],
                [
                    "Hash stanu fragmentów",
                    f"`{config.chunk_set_state_sha256 or 'brak'}`",
                ],
                ["Konfiguracja embeddingów", f"`{config.embedding_config_id}`"],
                [
                    "Hash konfiguracji embeddingów",
                    f"`{config.embedding_config_sha256}`",
                ],
                ["Wyszukiwanie wektorowe", f"`{params.vector_search}`"],
                [
                    "`candidate_depth` / `rrf_k`",
                    f"{params.candidate_depth} / {params.rrf_k}",
                ],
                ["Metody", ", ".join(f"`{method}`" for method in config.methods)],
                ["`ks`", ", ".join(str(k) for k in config.ks)],
                [
                    "Przebieg dev",
                    f"`{dev.run.run_name}` ({dev.run.started_at})",
                ],
                [
                    "Przebieg testowy",
                    f"`{test.run.run_name}` ({test.run.started_at})",
                ],
                ["Budowa wektorów: fragmenty", known(build.chunks)],
                ["Budowa wektorów: czas", known(build.seconds, " s")],
                ["Budowa wektorów: paczka", known(build.batch_size)],
                ["Sprzęt", known(build.hardware)],
            ],
        ),
        "",
        "### Eksperymenty Langfuse",
        "",
        *(
            _table(["Split", "Metoda", "Nazwa", "ID", "URL"], experiments)
            if experiments
            else ["Brak: przebiegi uruchomiono z `--no-langfuse`."]
        ),
        "",
        "### Powtórzenie przebiegu testowego",
        "",
        repeat_line,
        "",
    ]


def _limitations_section(
    test: RetrievalRunArtifact, dev: RetrievalRunArtifact
) -> list[str]:
    dataset = dev.result.dataset
    sample = dataset.review_sample

    def share(count: int) -> str:
        rate = count / sample.n if sample.n else None
        return f"{count}/{sample.n} ({_fmt_pct(rate)})"

    groups = dataset.duplicate_question_groups
    duplicates = (
        f"Deduplikacja w kodzie znajduje {groups} grup identycznych pytań, a profil"
        f" danych (`docs/raport-techqa.md`) podaje {PROFILE_DUPLICATE_QUESTION_GROUPS}."
    )
    if groups != PROFILE_DUPLICATE_QUESTION_GROUPS:
        duplicates += " Rozbieżność nie została wyjaśniona."
    return [
        "## Ograniczenia",
        "",
        "- Złoty dokument pochodzi z pola `contexts` TechQA. Poza próbką przeglądu"
        " nikt nie sprawdzał, czy ten dokument odpowiada na pytanie.",
        "- Etykiety próbki dodano automatycznie.",
        f"- Przegląd próbki dev (n = {sample.n}): `valid` {share(sample.valid)},"
        f" `invalid` {share(sample.invalid)}, `unclear` {share(sample.unclear)}."
        " Pozycje `invalid` wypadają z metryk, a `unclear` w nich zostają.",
        "- Fragment pokazany przy przeglądzie wybrano z użyciem odpowiedzi"
        " referencyjnej, co może zawyżać udział etykiet `valid`.",
        f"- Część testowa (n = {test.result.dataset.active_count}) nie przeszła"
        " żadnej weryfikacji powiązań: przegląd obejmował tylko dev.",
        "- Każde pytanie ma jeden złoty dokument, więc „co najmniej jedno źródło”"
        " i „wszystkie źródła” dają ten sam wynik. Inny dokument z poprawną"
        " odpowiedzią liczy się jako chybienie.",
        f"- {duplicates} Wykluczono {len(dataset.excluded_conflict_ids)} rekordów"
        " ze sprzecznymi flagami `is_impossible`.",
        f"- `recall_docs@k` i `mrr_docs` liczą się z listy"
        f" {test.result.config.retrieval_params.candidate_depth} fragmentów;"
        " dokument spoza niej liczy się jako nieznaleziony.",
        f"- Przeszukiwany jest tylko zestaw `{test.result.config.chunk_set_id}`,"
        " bez dokumentów syntetycznych.",
        "- `vector` i `hybrid` używają dokładnego wyszukiwania wektorowego. Indeks"
        " HNSW z migracji `0007` zostaje w bazie, ale zapytania go nie używają.",
        "- Hash konfiguracji nie obejmuje wag modelu w Ollamie ani zawartości"
        " tabeli wektorów. Zmianę jednego z nich widać dopiero w wynikach.",
        "",
    ]


def render_retrieval_report(
    *,
    dev: RetrievalRunArtifact,
    test: RetrievalRunArtifact,
    build: EmbeddingBuildFacts | None = None,
    repeat: RepeatRun | None = None,
    notes: Sequence[str] = (),
) -> str:
    """Raport z przebiegu dev i testowego; `notes` to dosłowne uwagi operatora."""
    decision = check_report_inputs(dev, test)
    outcome = decision_outcome(decision, test)

    lines = ["# Raport porównania metod wyszukiwania (S-04)", ""]
    if not (dev.run.use_langfuse and test.run.use_langfuse):
        lines.extend(
            [
                "> [!WARNING]",
                "> **Tryb `--no-langfuse`**: co najmniej jeden z przebiegów nie ma"
                " eksperymentu w Langfuse.",
                "",
            ]
        )
    lines.extend(_decision_section(decision, outcome, test))
    lines.extend(_results_section("Wyniki: test", test))
    lines.extend(_results_section("Wyniki: dev (wybór kandydata)", dev))
    lines.extend(_latency_section(test))
    lines.extend(
        _reproducibility_section(dev, test, build or EmbeddingBuildFacts(), repeat)
    )
    lines.extend(_limitations_section(test, dev))
    if notes:
        lines.extend(["## Uwagi operatora", "", *(f"- {note}" for note in notes), ""])
    return "\n".join(lines)
