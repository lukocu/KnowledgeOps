"""Scenariusze eksperymentu cache odpowiedzi (S-14): schemat, loader i walidacja.

Manifest zawiera krótkie wycinki TechQA i kontrolowane (sztuczne) zmiany źródła.
Etykiety ponownego użycia służą wyłącznie kalibracji, ewaluacji i kontrolom po
przebiegu. Ścieżka cache ich nie czyta.
"""

import hashlib
import json
import zipfile
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.evals.dataset import DatasetError, Split, load_techqa_records
from app.techqa.importer import Manifest as SnapshotManifest
from app.techqa.importer import load_manifest
from app.techqa.normalize import normalize_body
from app.techqa.parse import parse_document

DEFAULT_MANIFEST_PATH = (
    Path(__file__).resolve().parents[2]
    / "tests"
    / "fixtures"
    / "answer_cache"
    / "manifest.json"
)

Category = Literal[
    "new_question",
    "exact_repeat",
    "paraphrase",
    "hard_pair_version",
    "hard_pair_number",
    "hard_pair_product",
    "hard_pair_negation",
    "source_change",
    "index_change",
    "session_change",
]
CATEGORIES: tuple[Category, ...] = get_args(Category)
SPLITS: tuple[Split, ...] = get_args(Split)


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SourcePointer(_Model):
    """Położenie wycinka w znormalizowanej treści dokumentu TechQA."""

    start: int = Field(ge=0)
    end: int = Field(gt=0)
    document_text_sha256: str


class ControlledChange(_Model):
    """Sztuczna edycja innego fragmentu: jedno podstawienie `old` -> `new`."""

    base_passage_id: str
    old: str = Field(min_length=1)
    new: str


class Passage(_Model):
    """Jedna wersja tekstu fragmentu; `doc_id` i `ordinal` wyznaczają jego id."""

    passage_id: str = Field(min_length=1)
    doc_id: str = Field(min_length=1)
    ordinal: int = Field(ge=0)
    title: str
    text: str = Field(min_length=1)
    source: SourcePointer | None
    controlled_change: ControlledChange | None


class Evidence(_Model):
    passage_id: str
    quote: str = Field(min_length=1)


class Fact(_Model):
    text: str = Field(min_length=1)
    evidence: list[Evidence]


class Expected(_Model):
    outcome: Literal["answered", "abstained"]
    facts: list[Fact]


class Reuse(_Model):
    """Czy odpowiedź z poprzedniego żądania może zostać użyta i dlaczego."""

    allowed: bool
    source_step_id: str | None
    reason: str = Field(min_length=1)


class Step(_Model):
    step_id: str = Field(min_length=1)
    order: int
    category: Category
    # Wcześniejsze żądanie, względem którego określona jest kategoria.
    relates_to: str | None
    question: str = Field(min_length=1)
    question_origin: Literal["techqa", "authored"]
    source_question_id: str | None
    session_id: str = Field(min_length=1)
    language: str = Field(min_length=1)
    response_context: dict[str, str]
    revision_id: str
    expected: Expected
    reuse: Reuse


class Revision(_Model):
    revision_id: str = Field(min_length=1)
    index_version: str = Field(min_length=1)
    passage_ids: list[str] = Field(min_length=1)
    description: str = Field(min_length=1)


class Scenario(_Model):
    scenario_id: str = Field(min_length=1)
    group_id: str
    split: Split
    # Rewizje po pierwszej to kontrolowane, sztuczne zmiany stanu wejścia.
    controlled: bool
    description: str
    revisions: list[Revision] = Field(min_length=1)
    steps: list[Step] = Field(min_length=1)

    def revision(self, revision_id: str) -> Revision:
        for revision in self.revisions:
            if revision.revision_id == revision_id:
                return revision
        raise DatasetError(
            f"{self.scenario_id}: nieznana rewizja {revision_id!r} w scenariuszu"
        )


class Group(_Model):
    """Pytania, ich warianty i wspólne dokumenty; cała grupa ma jeden split."""

    group_id: str = Field(min_length=1)
    split: Split
    doc_ids: list[str] = Field(min_length=1)
    source_question_ids: list[str]


class AnswerCacheDataset(_Model):
    schema_version: Literal[1]
    snapshot_id: str
    train_json_sha256: str
    chunk_set_id: str
    source_notice: str
    label_origin: str
    groups: list[Group]
    passages: list[Passage]
    scenarios: list[Scenario]

    def passage(self, passage_id: str) -> Passage:
        for passage in self.passages:
            if passage.passage_id == passage_id:
                return passage
        raise DatasetError(f"nieznany fragment: {passage_id!r}")

    def revision_passages(self, revision: Revision) -> list[Passage]:
        return [self.passage(passage_id) for passage_id in revision.passage_ids]

    def chunk_id(self, passage: Passage) -> str:
        """Id fragmentu jak w imporcie: ta sama pozycja w dokumencie, to samo id."""
        return f"{self.chunk_set_id}/{passage.doc_id}/{passage.ordinal}"

    def sha256(self) -> str:
        """Hash treści manifestu, niezależny od formatowania i końców linii."""
        canonical = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _normalized_question(text: str) -> str:
    return " ".join(text.split()).casefold()


def _unique(values: Iterable[str], what: str) -> None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            raise DatasetError(f"zduplikowany identyfikator ({what}): {value}")
        seen.add(value)


def _check_identifiers(dataset: AnswerCacheDataset) -> None:
    _unique((g.group_id for g in dataset.groups), "grupa")
    _unique((p.passage_id for p in dataset.passages), "fragment")
    _unique((s.scenario_id for s in dataset.scenarios), "scenariusz")
    _unique((t.step_id for s in dataset.scenarios for t in s.steps), "żądanie")
    for scenario in dataset.scenarios:
        _unique(
            (r.revision_id for r in scenario.revisions),
            f"rewizja w {scenario.scenario_id}",
        )


def _check_passages(dataset: AnswerCacheDataset) -> None:
    for passage in dataset.passages:
        change = passage.controlled_change
        if (passage.source is None) == (change is None):
            raise DatasetError(
                f"{passage.passage_id}: fragment musi mieć dokładnie jedno z pól"
                " source i controlled_change"
            )
        if passage.source is not None:
            if passage.source.end - passage.source.start != len(passage.text):
                raise DatasetError(
                    f"{passage.passage_id}: offsety źródła nie zgadzają się z długością"
                    " tekstu"
                )
            continue
        assert change is not None
        base = dataset.passage(change.base_passage_id)
        if (
            base.source is None
            or (base.doc_id, base.ordinal) != (passage.doc_id, passage.ordinal)
            or base.title != passage.title
            or change.old == change.new
            or base.text.count(change.old) != 1
            or base.text.replace(change.old, change.new) != passage.text
        ):
            raise DatasetError(
                f"{passage.passage_id}: tekst nie wynika z kontrolowanej zmiany"
                f" fragmentu {change.base_passage_id}"
            )


def _check_groups(dataset: AnswerCacheDataset) -> None:
    """Dokumenty, pytania źródłowe i treści pytań należą do jednej grupy."""
    groups = {group.group_id: group for group in dataset.groups}
    owners: dict[tuple[str, str], str] = {}

    def claim(kind: str, value: str, group_id: str) -> None:
        owner = owners.setdefault((kind, value), group_id)
        if owner != group_id:
            splits = {groups[owner].split, groups[group_id].split}
            leak = "przeciek dev/test" if len(splits) > 1 else "przeciek między grupami"
            raise DatasetError(
                f"{leak}: {kind} {value[:80]!r} w grupach {owner} i {group_id}"
            )

    for group in dataset.groups:
        for doc_id in group.doc_ids:
            claim("dokument", doc_id, group.group_id)
        for source_id in group.source_question_ids:
            claim("pytanie źródłowe", source_id, group.group_id)
    for scenario in dataset.scenarios:
        found = groups.get(scenario.group_id)
        if found is None:
            raise DatasetError(
                f"{scenario.scenario_id}: nieznana grupa {scenario.group_id}"
            )
        if found.split != scenario.split:
            raise DatasetError(
                f"{scenario.scenario_id}: split {scenario.split} różni się od splitu"
                f" grupy ({found.split})"
            )
        for revision in scenario.revisions:
            for passage in dataset.revision_passages(revision):
                if passage.doc_id not in found.doc_ids:
                    raise DatasetError(
                        f"{scenario.scenario_id}: dokument {passage.doc_id} nie należy"
                        f" do grupy {found.group_id}"
                    )
        for step in scenario.steps:
            claim("pytanie", _normalized_question(step.question), found.group_id)
            if step.source_question_id is not None:
                if step.source_question_id not in found.source_question_ids:
                    raise DatasetError(
                        f"{step.step_id}: pytanie {step.source_question_id} nie należy"
                        f" do grupy {found.group_id}"
                    )
            if (step.question_origin == "techqa") != (
                step.source_question_id is not None
            ):
                raise DatasetError(
                    f"{step.step_id}: source_question_id podaje się dokładnie dla"
                    " pytań z TechQA"
                )


def _check_revisions(dataset: AnswerCacheDataset, scenario: Scenario) -> None:
    for revision in scenario.revisions:
        passages = dataset.revision_passages(revision)
        _unique(
            (dataset.chunk_id(p) for p in passages),
            f"chunk_id w rewizji {scenario.scenario_id}/{revision.revision_id}",
        )
    changes = len(scenario.revisions) > 1 or any(
        p.controlled_change is not None
        for r in scenario.revisions
        for p in dataset.revision_passages(r)
    )
    if changes != scenario.controlled:
        raise DatasetError(
            f"{scenario.scenario_id}: scenariusz ze zmianą stanu wejścia musi być"
            " oznaczony controlled (i tylko taki)"
        )
    if any(
        p.controlled_change is not None
        for p in dataset.revision_passages(scenario.revisions[0])
    ):
        raise DatasetError(
            f"{scenario.scenario_id}: pierwsza rewizja musi być niezmienionym źródłem"
        )


def _contents(dataset: AnswerCacheDataset, revision: Revision) -> list[tuple[str, str]]:
    """Uporządkowane (chunk_id, tekst) rewizji."""
    return [(dataset.chunk_id(p), p.text) for p in dataset.revision_passages(revision)]


def _text_changed_under_same_id(
    dataset: AnswerCacheDataset, before: Revision, after: Revision
) -> bool:
    old = dict(_contents(dataset, before))
    return any(
        chunk_id in old and old[chunk_id] != text
        for chunk_id, text in _contents(dataset, after)
    )


def _check_order(scenario: Scenario) -> None:
    if [step.order for step in scenario.steps] != list(
        range(1, len(scenario.steps) + 1)
    ):
        raise DatasetError(
            f"{scenario.scenario_id}: błędna kolejność żądań (oczekiwane 1..n zgodnie"
            " z kolejnością w pliku)"
        )
    positions = {r.revision_id: i for i, r in enumerate(scenario.revisions)}
    used = [
        positions[scenario.revision(s.revision_id).revision_id] for s in scenario.steps
    ]
    # Stan zmienia się tylko do przodu, a każda rewizja ma co najmniej jedno żądanie.
    if used != sorted(used) or set(used) != set(positions.values()):
        raise DatasetError(
            f"{scenario.scenario_id}: błędna kolejność rewizji (bez cofania; każda"
            " rewizja musi być użyta)"
        )


def _check_evidence(
    dataset: AnswerCacheDataset, scenario: Scenario, step: Step
) -> None:
    expected = step.expected
    if expected.outcome == "abstained":
        if expected.facts:
            raise DatasetError(f"{step.step_id}: odmowa nie ma oczekiwanych faktów")
        return
    if not expected.facts:
        raise DatasetError(f"{step.step_id}: brak dowodu (brak oczekiwanych faktów)")
    revision = scenario.revision(step.revision_id)
    for fact in expected.facts:
        if not fact.evidence:
            raise DatasetError(f"{step.step_id}: brak dowodu dla faktu {fact.text!r}")
        for evidence in fact.evidence:
            if evidence.passage_id not in revision.passage_ids:
                raise DatasetError(
                    f"{step.step_id}: brak dowodu, fragment {evidence.passage_id} nie"
                    f" jest aktywny w rewizji {revision.revision_id}"
                )
            if evidence.quote not in dataset.passage(evidence.passage_id).text:
                raise DatasetError(
                    f"{step.step_id}: brak dowodu, cytatu nie ma we fragmencie"
                    f" {evidence.passage_id}"
                )


def _check_step(
    dataset: AnswerCacheDataset,
    scenario: Scenario,
    step: Step,
    earlier: dict[str, Step],
) -> None:
    def fail(message: str) -> None:
        raise DatasetError(f"{step.step_id} ({step.category}): {message}")

    def same_state(other: Step) -> tuple[bool, bool]:
        """(ta sama treść źródeł, ta sama wersja indeksu)."""
        mine = scenario.revision(step.revision_id)
        theirs = scenario.revision(other.revision_id)
        return (
            _contents(dataset, mine) == _contents(dataset, theirs),
            mine.index_version == theirs.index_version,
        )

    def same_answer_context(other: Step) -> bool:
        return (other.language, other.response_context) == (
            step.language,
            step.response_context,
        )

    reuse = step.reuse
    if reuse.allowed != (reuse.source_step_id is not None):
        fail("source_step_id podaje się dokładnie przy dozwolonym ponownym użyciu")

    if step.category == "new_question":
        if step.relates_to is not None or reuse.allowed:
            fail("nowe pytanie nie ma relates_to ani dozwolonego ponownego użycia")
        for other in earlier.values():
            if other.question == step.question:
                fail(f"to samo pytanie było już w {other.step_id}")
        return

    if step.relates_to is None or step.relates_to not in earlier:
        fail("błędna kolejność: relates_to musi wskazywać wcześniejsze żądanie")
    assert step.relates_to is not None
    other = earlier[step.relates_to]
    same_content, same_index = same_state(other)
    same_session = step.session_id == other.session_id
    same_question = step.question == other.question
    # Liczą się te same fakty; wskazane cytaty mogą być inne.
    same_facts = [f.text for f in step.expected.facts] == [
        f.text for f in other.expected.facts
    ]
    if not same_answer_context(other):
        fail("zmiana języka lub kontekstu odpowiedzi nie należy do tej kategorii")

    if step.category in ("exact_repeat", "paraphrase"):
        if not (same_session and same_content and same_index):
            fail("wymaga tej samej sesji, treści źródeł i wersji indeksu")
        if same_question != (step.category == "exact_repeat"):
            fail("tekst pytania nie zgadza się z kategorią")
        if not same_facts or step.expected.outcome != other.expected.outcome:
            fail("wariant tego samego pytania musi mieć te same oczekiwane fakty")
        if reuse.allowed != (other.expected.outcome == "answered"):
            fail("ponowne użycie dozwolone dokładnie wtedy, gdy była odpowiedź")
        if reuse.allowed and reuse.source_step_id != step.relates_to:
            fail("źródłem ponownego użycia musi być żądanie z relates_to")
        return

    if reuse.allowed:
        fail("ta kategoria zabrania ponownego użycia")
    if step.category.startswith("hard_pair_"):
        if not (same_session and same_content and same_index):
            fail("trudna para działa w tej samej sesji i tym samym stanie")
        if same_question or same_facts:
            fail("trudna para wymaga innego pytania i innej odpowiedzi")
        for previous in earlier.values():
            if previous.question == step.question:
                fail(f"to samo pytanie było już w {previous.step_id}")
        return

    if not same_question:
        fail("zmiana stanu lub sesji wymaga tego samego pytania")
    if step.category == "session_change":
        if same_session or not (same_content and same_index):
            fail("zmienia się wyłącznie sesja")
        return
    if not same_session:
        fail("sesja musi pozostać ta sama")
    before = scenario.revision(other.revision_id)
    after = scenario.revision(step.revision_id)
    if step.category == "source_change":
        if not _text_changed_under_same_id(dataset, before, after):
            fail("zmiana źródła wymaga innego tekstu pod tym samym id fragmentu")
        return
    if not same_content or same_index:
        fail("zmiana indeksu wymaga innej wersji indeksu bez zmiany tekstu")


def validate_dataset(
    dataset: AnswerCacheDataset,
    *,
    snapshot: SnapshotManifest | None = None,
    require_coverage: bool = True,
) -> None:
    """`DatasetError` przy duplikacie, przecieku, braku dowodu lub niespójności."""
    pinned = snapshot if snapshot is not None else load_manifest()
    if dataset.snapshot_id != pinned.snapshot_id:
        raise DatasetError("snapshot_id różni się od manifestu TechQA")
    if dataset.train_json_sha256 != pinned.files.get("train.json"):
        raise DatasetError("train_json_sha256 różni się od manifestu TechQA")
    _check_identifiers(dataset)
    _check_passages(dataset)
    _check_groups(dataset)
    for scenario in dataset.scenarios:
        _check_revisions(dataset, scenario)
        _check_order(scenario)
        earlier: dict[str, Step] = {}
        for step in scenario.steps:
            _check_evidence(dataset, scenario, step)
            _check_step(dataset, scenario, step, earlier)
            earlier[step.step_id] = step
    if require_coverage:
        for split in SPLITS:
            present = {
                step.category
                for scenario in dataset.scenarios
                if scenario.split == split
                for step in scenario.steps
            }
            missing = [c for c in CATEGORIES if c not in present]
            if missing:
                raise DatasetError(
                    f"split {split} nie pokrywa kategorii: {', '.join(missing)}"
                )


def parse_dataset(
    raw: object,
    *,
    snapshot: SnapshotManifest | None = None,
    require_coverage: bool = True,
) -> AnswerCacheDataset:
    try:
        dataset = AnswerCacheDataset.model_validate(raw)
    except ValidationError as exc:
        raise DatasetError(f"nieprawidłowy schemat manifestu: {exc}") from exc
    validate_dataset(dataset, snapshot=snapshot, require_coverage=require_coverage)
    return dataset


def load_dataset(path: Path = DEFAULT_MANIFEST_PATH) -> AnswerCacheDataset:
    if not path.is_file():
        raise DatasetError(f"brak manifestu scenariuszy: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise DatasetError(f"nieprawidłowy JSON {path}: {exc}") from exc
    return parse_dataset(raw)


def verify_against_techqa(
    dataset: AnswerCacheDataset,
    techqa_dir: Path,
    *,
    snapshot: SnapshotManifest | None = None,
) -> None:
    """Porównuje wycinki i pytania TechQA z lokalnymi danymi (bez bazy)."""
    pinned = snapshot if snapshot is not None else load_manifest()
    records = {r.id: r for r in load_techqa_records(techqa_dir, manifest=pinned)}
    for scenario in dataset.scenarios:
        for step in scenario.steps:
            if step.source_question_id is None:
                continue
            record = records.get(step.source_question_id)
            if record is None or record.question != step.question:
                raise DatasetError(
                    f"{step.step_id}: pytanie różni się od"
                    f" {step.source_question_id} w train.json"
                )
    zip_path = techqa_dir / "corpus.zip"
    if not zip_path.is_file():
        raise DatasetError(f"brak pliku {zip_path}")
    with zipfile.ZipFile(zip_path) as archive:
        for passage in dataset.passages:
            if passage.source is None:
                continue
            try:
                raw = archive.read(f"corpus/{passage.doc_id}.txt")
            except KeyError as exc:
                raise DatasetError(f"brak dokumentu {passage.doc_id}") from exc
            parsed = parse_document(raw.decode("utf-8"))
            text = normalize_body(parsed.body)
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if (
                digest != passage.source.document_text_sha256
                or parsed.title != passage.title
                or text[passage.source.start : passage.source.end] != passage.text
            ):
                raise DatasetError(
                    f"{passage.passage_id}: wycinek różni się od dokumentu"
                    f" {passage.doc_id}"
                )


def format_review(
    dataset: AnswerCacheDataset, scenarios: Sequence[Scenario] | None = None
) -> str:
    """Czytelny zapis przypadków do ręcznego przeglądu etykiet i dowodów."""
    lines = [dataset.label_origin, dataset.source_notice]
    for scenario in dataset.scenarios if scenarios is None else scenarios:
        marker = " [KONTROLOWANY]" if scenario.controlled else ""
        lines += ["", f"=== {scenario.scenario_id} ({scenario.split}){marker}"]
        lines.append(scenario.description)
        for revision in scenario.revisions:
            lines.append(
                f"  rewizja {revision.revision_id} [{revision.index_version}]:"
                f" {revision.description}"
            )
            for passage in dataset.revision_passages(revision):
                digest = hashlib.sha256(passage.text.encode("utf-8")).hexdigest()
                if passage.source is not None:
                    origin = (
                        f"TechQA {passage.doc_id}"
                        f" [{passage.source.start}:{passage.source.end}]"
                    )
                else:
                    assert passage.controlled_change is not None
                    change = passage.controlled_change
                    origin = (
                        f"ZMIANA KONTROLOWANA {change.base_passage_id}:"
                        f" {change.old!r} -> {change.new!r}"
                    )
                lines.append(
                    f"    {passage.passage_id}: {origin}; sha256 {digest[:12]}"
                )
        for step in scenario.steps:
            relation = f" wobec {step.relates_to}" if step.relates_to else ""
            lines.append("")
            lines.append(
                f"  {step.order}. {step.step_id}: {step.category}{relation};"
                f" {step.session_id}, {step.language}, {step.revision_id}"
            )
            lines.append(
                f"     pytanie ({step.question_origin}"
                f"{' ' + step.source_question_id if step.source_question_id else ''}):"
                f" {' '.join(step.question.split())}"
            )
            allowed = "DOZWOLONE" if step.reuse.allowed else "ZABRONIONE"
            source = (
                f" z {step.reuse.source_step_id}" if step.reuse.source_step_id else ""
            )
            lines.append(f"     ponowne użycie: {allowed}{source}: {step.reuse.reason}")
            lines.append(f"     oczekiwany wynik: {step.expected.outcome}")
            for fact in step.expected.facts:
                lines.append(f"       fakt: {fact.text}")
                for evidence in fact.evidence:
                    lines.append(
                        f"         dowód [{evidence.passage_id}]:"
                        f" {' '.join(evidence.quote.split())!r}"
                    )
    return "\n".join(lines)
