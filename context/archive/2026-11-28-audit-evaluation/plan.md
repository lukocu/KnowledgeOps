# Ewaluacja audytu (S-11, FR-015) Implementation Plan

## Overview

Operator uruchamia ewaluację audytu na oznaczonym zestawie i dostaje: zgodność kategorii tez i notatek z etykietami (osobno dla każdej kategorii), macierze pomyłek z osobnym liczeniem pomylenia braku dowodu ze sprzecznością oraz czas analizy (mediana, p95). Dwa progi zgodności są ustalane na zestawie deweloperskim (pilotaż) i zamrażane przed testem na 24 nowych sprawach.

## Current State Analysis

- Graf audytu `extract → retrieve → verify → aggregate` działa i przyjmuje wstrzykniętą funkcję wyszukiwania (`backend/app/auditing/graph.py:490`), więc ewaluacja może go uruchamiać bez API i bez zapisu audytów do bazy.
- Ewaluacji audytu nie ma. W `backend/app/evals/` są wzorce: bramka kosztu i artefakt przebiegu (`runner.py:205`), eksperyment Langfuse (`langfuse_eval.py:166`, typowany pod `EvalItem` S-06), percentyl (`metrics.py:318`), zamrażanie decyzji z hashem konfiguracji (`retrieval_dataset.py:956`), kontrola spadków do BM25 (`cli.py:177`).
- Pilotaż `docs/pilotaz-audytu-techqa.md`: 12 przypadków z 3 spraw. Kategorie notatek są podane wprost, ocen poszczególnych tez nie ma jako danych, a opisy spraw są po polsku (analiza w MVP jest po angielsku). Etykiety obowiązują tylko dla jednego wskazanego dokumentu.
- Wyszukiwanie (`backend/app/retrieval.py`) nie ma filtra po dokumencie. Aplikacja przeszukuje całą migawkę.
- Błąd lub timeout weryfikacji tezy daje werdykt `insufficient` z polem `error` (`graph.py:402-441`).
- Prompty `extract.md` i `verify_claim.md` nie zawierają przykładów z pilotażu.

## Desired End State

- Polecenia CLI przygotowują i walidują zestawy, uruchamiają ewaluację w trybie przypisanych dokumentów i całej migawki, zamrażają progi i generują raport.
- `backend/evals/audit-dev-dataset.json` (12 przypadków) i `backend/evals/audit-test-dataset.json` (24 przypadki) są zamrożone; `backend/evals/audit-decision.json` zawiera dwa progi, hash konfiguracji i nazwę rozstrzygającego przebiegu testowego.
- `context/changes/audit-evaluation/eval-report.md` pokazuje dev i test osobno, z macierzami, liczebnością próby, czasem i ograniczeniami oraz z wynikiem „próg spełniony / niespełniony”. Niespełniony próg to też poprawne zakończenie zmiany.

### Key Discoveries:

- `normalize_extracted_claims` zapisuje `source_start` i `source_end` tez w notatce (`backend/app/auditing/rules.py:137`); tezy bez znalezionego fragmentu mają `None`.
- `aggregate_note_verdict` (`rules.py:283`) jest deterministyczna, więc etykieta notatki musi wynikać z etykiet tez; walidator może to sprawdzać. Pusta lista tez daje `insufficient`.
- `summarize_retrieval` i `retrieval_fallback_claims` (`graph.py:160`) pozwalają wykryć spadek do BM25.
- `BM25_WHERE` jest współdzielone z `app.techqa.search` (`search.py:15`); filtr po dokumencie nie może go zmieniać.

## What We're NOT Doing

- Zmian w promptach, grafie, regułach audytu, API i interfejsie. Jeśli wyniki dev pokażą błąd, poprawka to osobna decyzja użytkownika, podjęta przed zamrożeniem progów.
- Automatycznego wyboru wartości progów.
- Oceny sędziego LLM, oceny trafności cytatów i zakresu (`scope_note`) oraz pomiaru kosztu tokenów.
- Ręcznego przeglądu i poprawiania etykiet pod wyniki z całej migawki; ten tryb jest tylko informacyjny.
- Tworzenia spraw testowych, tez ani etykiet testowych przez narzędzie, model lub agenta. Robi to wyłącznie użytkownik.
- Eksperymentów S-12–S-14, hostowania i wniosków statystycznych.

## Implementation Approach

Nowe moduły `backend/app/evals/audit_*.py`: dane i walidacja, dopasowanie i miary (czyste funkcje), runner, decyzja o progach, raport. Runner uruchamia prawdziwy graf audytu. Dwa zakresy: `assigned-docs` (zgodność i progi, wyszukiwanie ograniczone do dokumentów przypadku) i `full-corpus` (informacyjny, cała migawka TechQA, bez zestawu syntetycznego).

Reguły oceny:

- **Dopasowanie tez.** Teza wzorcowa ma fragment notatki. Para jest dopuszczalna, gdy wspólny tekst obejmuje co najmniej 50% krótszego z dwóch fragmentów. Dopasowanie jest 1:1, od największego nałożenia; remis rozstrzyga kolejność tezy wzorcowej, potem `claim_index`. Teza systemu bez pozycji w notatce nie pasuje do niczego. Niedopasowana teza wzorcowa to `brak`; niedopasowane tezy systemu są liczone jako nadmiarowe.
- **Błędy.** Teza z polem `error` to wynik `błąd`, nigdy trafne `insufficient`. Gdy jakakolwiek teza (także nadmiarowa) ma błąd, wynik notatki to `błąd`. Nieudany cały audyt: wszystkie tezy wzorcowe i notatka to `błąd`. Wszystko zostaje w mianowniku.
- **Brak tez.** Udany audyt bez wyodrębnionych tez zachowuje ocenę notatki z grafu (`insufficient`), a tezy wzorcowe są `brak`. Raport podaje liczbę takich audytów.
- **Zgodność tez** = trafne dopasowane tezy / wszystkie tezy wzorcowe. **Zgodność notatek** = trafne notatki / wszystkie notatki. **Per kategoria:** trafne / liczba wzorcowych w kategorii, a obok precyzja (trafne / dopasowane lub notatki z tą przewidzianą kategorią; tezy nadmiarowe poza precyzją).
- **Macierze.** Tezy: 3 kategorie wzorcowe × (3 kategorie, `brak`, `błąd`). Notatki: 4 × (4, `błąd`). Osobne liczniki `insufficient → contradiction` i `contradiction → insufficient` dla tez i notatek.
- **Progi.** Spełnione, gdy zgodność tez ≥ próg tez **i** zgodność notatek ≥ próg notatek, w rozstrzygającym przebiegu testowym.
- **Przebiegi.** Po 3 dla każdej pary (dev, test) × (`assigned-docs`, `full-corpus`). Rozstrzyga pierwszy ważny przebieg testowy `assigned-docs`; pozostałe pokazują rozrzut.
- **Ważność.** Przebieg jest ważny, gdy obejmuje wszystkie przypadki i nie ma spadków do BM25. Błędy modelu nie unieważniają przebiegu. Przed startem jest kontrola dostępności modelu czatu i embeddingów; gdy zawiedzie, przebieg się nie zaczyna.
- **Czas.** Audyty biegną po jednym. Mierzony jest czas `graph.ainvoke` z limitem `audit_deadline_s`, dla wszystkich prób, także nieudanych. Mediana i p95 na przebieg.

## Critical Implementation Details

**State sequencing.** Przebieg testowy musi zostać odrzucony przed pierwszym wywołaniem modelu, gdy brak zamrożonych progów albo hash konfiguracji jest inny. Nazwa rozstrzygającego przebiegu i hash zestawu testowego są zapisywane automatycznie po pierwszym ważnym przebiegu `assigned-docs`; potem nie da się ich zmienić, a przebieg ze zmienionym zestawem jest odrzucany.

**Repozytorium.** Pliki w repo nie zawierają fragmentów dokumentów TechQA; surowe przebiegi (z cytatami) zostają w `data/evals/`. W raporcie i metadanych pochodzenie etykiet dev brzmi „z opisów pilotażu, zatwierdzone przez właściciela projektu”; nie nazywamy ich ręcznie utworzonymi. Etykiety testowe są ręczne, bo tworzy je użytkownik.

## Phase 1: Reguły oceny i zestaw deweloperski

### Overview

Format zestawów, walidacja, dopasowanie tez, miary i zamrożony zestaw dev z 12 przypadków pilotażu.

### Changes Required:

#### 1. Zestawy i walidacja

**File**: `backend/app/evals/audit_dataset.py`

**Intent**: Wspólny, walidowany format zestawów dev i test oraz ich zamrażanie z pliku roboczego.

**Contract**: `schema_version: 1`, `split: dev|test`, `snapshot_id`, `label_origin`, `approved_at`, `items[]`: `id`, `source_question_id`, `doc_ids[]` (min. 1), `case_description`, `resolution_note`, `expected_note_verdict` (`full|partial|contradiction|insufficient`), `claims[]` (`id`, `excerpt`, `expected_verdict`: `supported|contradicted|insufficient`). Walidacja: unikalne ID; `excerpt` występuje w notatce i fragmenty tez się nie nakładają; ocena notatki równa `aggregate_note_verdict` z ocen tez; długości zgodne z limitami wejścia API; dokumenty istnieją w korpusie. Polecenie `eval-freeze-audit-dataset` w `backend/app/cli.py` nie nadpisuje istniejącego zamrożonego pliku. Hash zestawu liczony z kanonicznego JSON.

#### 2. Dopasowanie i miary

**File**: `backend/app/evals/audit_metrics.py`

**Intent**: Czyste funkcje realizujące reguły z „Implementation Approach”.

**Contract**: wejście: elementy zestawu i wyniki wykonań; wyjście: dopasowania per przypadek, zgodność tez i notatek, wartości per kategoria z licznikami (nie tylko procentami), dwie macierze, liczniki pomyłek brak dowodu ↔ sprzeczność, tezy nadmiarowe, audyty bez tez, błędy, mediana i p95 czasu (`percentile` z `metrics.py`).

#### 3. Zestaw deweloperski

**File**: `backend/evals/audit-dev-dataset.json`

**Intent**: 12 przypadków P01–P12 z angielskimi opisami spraw i etykietami tez. Agent przygotowuje plik roboczy i czytelny arkusz w `data/evals/`; użytkownik sprawdza każdy przypadek; zamrożenie następuje dopiero po jego zgodzie.

**Contract**: notatki dosłownie z pilotażu; `doc_ids` to dokument z wiersza pilotażu; opisy spraw bez wskazówek o oczekiwanej ocenie, identyczne dla wariantów tej samej sprawy.

### Success Criteria:

#### Automated Verification:

- Kontrole backendu przechodzą: `cd backend; uv run ruff check .; uv run ruff format --check .; uv run mypy .; uv run pytest`
- Testy dopasowania i miar obejmują: tezę rozbitą na dwie, dwie wzorcowe scalone w jedną, tezę bez pozycji, granicę 50%, błąd tezy, nieudany audyt, brak tez i oba kierunki pomyłki brak dowodu ↔ sprzeczność
- Zamrożony zestaw dev przechodzi walidację: 12 przypadków, po 3 na kategorię notatki

#### Manual Verification:

- Użytkownik sprawdził i zatwierdził opisy spraw, tezy i oceny wszystkich 12 przypadków przed zamrożeniem

**Implementation Note**: Po przejściu weryfikacji automatycznej zatrzymaj się na przegląd etykiet przez użytkownika.

---

## Phase 2: Uruchamianie ewaluacji

### Overview

Polecenie `eval-audit` w obu zakresach, z surowym zapisem, Langfuse i kontrolami ważności.

### Changes Required:

#### 1. Filtr po dokumencie

**File**: `backend/app/retrieval.py`

**Intent**: Ograniczyć wyszukiwanie do dokumentów przypadku, bez zmiany zachowania aplikacji.

**Contract**: opcjonalne `doc_ids` w `retrieve` i `retrieve_with_fallback`; filtr jest częścią SQL we wszystkich metodach (przed `LIMIT`, także dla kandydatów RRF). Bez `doc_ids` teksty zapytań pozostają identyczne jak dziś. `BM25_WHERE` i `FTS_WHERE` bez zmian.

#### 2. Runner

**File**: `backend/app/evals/audit_runner.py`

**Intent**: Wykonać graf audytu dla każdego przypadku po kolei i zapisać pełny, odtwarzalny artefakt.

**Contract**: `retrieve_fn` wstrzykiwany do `build_audit_graph`: `assigned-docs` filtruje po `doc_ids`, `full-corpus` przeszukuje migawkę TechQA; oba z `include_synthetic=False`. Hash konfiguracji: snapshot i hash stanu zestawu fragmentów, model czatu, `reasoning_effort`, host dostawcy (bez sekretów), wersje promptów audytu, metoda i parametry wyszukiwania, konfiguracja embeddingów, `audit_k`, `audit_max_claims`, `audit_claim_concurrency`, limity czasu, wersja reguł oceny. Nie obejmuje podziału, zakresu ani zestawu. Artefakt: konfiguracja, hash zestawu, zakres, wyniki i błędy per przypadek, czasy, liczba spadków, ważność, commit git, jeśli dostępny; zapis do `data/evals/audit-<split>-<scope>-<UTC>.json` przed publikacją do Langfuse. Kontrola wstępna modelu i embeddingów.

#### 3. Langfuse i CLI

**File**: `backend/app/evals/audit_langfuse.py`, `backend/app/cli.py`

**Intent**: Zapisać każdy przebieg jako eksperyment i dać operatorowi polecenie z bramką kosztu.

**Contract**: dataset `knowledgeops/audit-eval-<split>`, oceny per przypadek i dla przebiegu, wzorzec z `conflicts.py` i `langfuse_eval.py` przy `max_concurrency=1`. `eval-audit --split dev|test --scope assigned-docs|full-corpus [--limit N] [--no-langfuse] [--yes]`; `--limit` tylko dla dev i oznacza przebieg jako nieważny. Przebieg testowy w tej fazie jest zawsze odrzucany (brak decyzji o progach). Kod wyjścia 1 przy przebiegu nieważnym z powodu spadków.

### Success Criteria:

#### Automated Verification:

- Kontrole backendu przechodzą (ruff, format, mypy, pytest)
- Testy `db`: filtr po dokumencie zwraca tylko wskazane dokumenty w każdej metodzie, a zapytania bez filtra są niezmienione
- Testy runnera z atrapą modelu: błąd tezy, nieudany audyt, spadek do BM25, nieudana kontrola wstępna i `--limit`

#### Manual Verification:

- Przebieg dev jednego przypadku na prawdziwym modelu daje artefakt i ślad w Langfuse, a wyszukane fragmenty pochodzą z przypisanego dokumentu

**Implementation Note**: Zatrzymaj się na potwierdzenie przed płatnym przebiegiem i przed następną fazą.

---

## Phase 3: Narzędzia zestawu testowego

### Overview

Użytkownik dostaje kandydatów, pusty szablon i walidator, żeby przygotować 24 sprawy przed obejrzeniem wyników dev.

### Changes Required:

#### 1. Przygotowanie kandydatów

**File**: `backend/app/evals/audit_prepare.py`, `backend/app/cli.py`

**Intent**: Wylosować powtarzalnie dokumenty i pytania spoza pilotażu, bez udziału modelu i audytu.

**Contract**: `eval-prepare-audit-test`: rekordy `train.json` z `is_impossible=false` po deduplikacji, bez `TRAIN_Q000`, `TRAIN_Q001`, `TRAIN_Q012` i dokumentów `swg21996508`, `swg21675316`, `swg21648497` (także ich identycznych kopii); jeden kandydat na dokument; stały seed; 60 kandydatów. Wynik w `data/evals/`: arkusz kandydatów i szablon 24 pustych pozycji z opisem reguł oznaczania (kategorie z pilotażu, ocena tylko względem przypisanego dokumentu). Nie nadpisuje wypełnionego szablonu bez `--force` i kopii zapasowej.

#### 2. Reguły zestawu testowego

**File**: `backend/app/evals/audit_dataset.py`

**Intent**: Wymusić uzgodnioną strukturę testu przy zamrażaniu.

**Contract**: dokładnie 24 przypadki, po 6 na kategorię notatki, unikalne `source_question_id` i dokumenty między przypadkami, żadnych z listy pilotażu. Komunikaty błędów wskazują przypadek.

### Success Criteria:

#### Automated Verification:

- Kontrole backendu przechodzą (ruff, format, mypy, pytest)
- Testy: powtarzalność losowania, wykluczenia pilotażu i każda reguła zestawu testowego
- Dwa przygotowania z tym samym seedem dają identyczne pliki

#### Manual Verification:

- Użytkownik potwierdził, że arkusz i szablon wystarczają do samodzielnego oznaczania

**Implementation Note**: Po tej fazie użytkownik może oznaczać sprawy. Agent nie pisze ani nie poprawia ich treści i etykiet.

---

## Phase 4: Przebiegi deweloperskie i zamrożenie progów

### Overview

Wyniki dev, raport i dwa progi wybrane przez użytkownika.

### Changes Required:

#### 1. Raport

**File**: `backend/app/evals/audit_report.py`, `backend/app/cli.py`

**Intent**: Wygenerować raport z artefaktów, z dev i testem w osobnych sekcjach.

**Contract**: `eval-report-audit` z listą przebiegów, domyślnie do `data/evals/audit-eval-report.md`. Dla każdego przebiegu: ważność, n przypadków i tez, zgodności z licznikami, per kategoria, macierze, pomyłki brak dowodu ↔ sprzeczność, nadmiarowe i niedopasowane, błędy, mediana i p95, hash zestawu i konfiguracji, odnośnik Langfuse; rozrzut między przebiegami; zestawienie obu zakresów. Stałe ograniczenia: pilotaż to 3 sprawy źródłowe w skorelowanych wariantach; mała próba, p95 bliskie maksimum; `assigned-docs` nie mierzy błędów wyszukiwania w korpusie; w `full-corpus` etykiety mogą nie obowiązywać; czas nie obejmuje API i zapisu postępu. Bez treści TechQA. Test w raporcie obejmuje wszystkie przebiegi testowe z katalogu, także nieważne.

#### 2. Zamrożenie progów

**File**: `backend/app/evals/audit_decision.py`, `backend/app/cli.py`

**Intent**: Zapisać progi z przebiegu dev i zablokować ich zmianę.

**Contract**: `eval-freeze-audit-thresholds --claim-threshold F --note-threshold F --dev-run NAME` zapisuje `backend/evals/audit-decision.json`: oba progi, `config_sha256`, `dev_run`, hash zestawu dev, `frozen_at`, puste `official_test_run` i `test_dataset_sha256`. Wymaga ważnego przebiegu dev `assigned-docs` zgodnego z aktualnym zestawem; progi w [0, 1]; nie nadpisuje. Runner z Fazy 2 dopuszcza test tylko przy zgodnym hashu i ustawia dwa pola po pierwszym ważnym przebiegu `assigned-docs`; `full-corpus` na teście wymaga, by te pola były już ustawione.

### Success Criteria:

#### Automated Verification:

- Kontrole backendu przechodzą (ruff, format, mypy, pytest)
- Testy decyzji: brak nadpisania, odrzucenie przebiegu nieważnego, testowego i `full-corpus`, odrzucenie testu przy innym hashu konfiguracji lub zmienionym zestawie, jednorazowy zapis rozstrzygającego przebiegu, próg równy zgodności jako spełniony
- Są po 3 ważne przebiegi dev w obu zakresach, a raport się generuje

#### Manual Verification:

- Użytkownik przejrzał wyniki dev wraz z przykładami błędów i sam wybrał oba progi, które zostały zamrożone

**Implementation Note**: Agent może przedstawić rozkład wyników, ale nie wybiera progów. Zatrzymaj się na decyzję użytkownika.

---

## Phase 5: Test niezależny i raport końcowy

### Overview

Zamrożenie 24 spraw użytkownika, przebiegi testowe i opublikowany raport. Faza czeka, aż zestaw będzie gotowy.

### Changes Required:

#### 1. Zamrożony zestaw testowy

**File**: `backend/evals/audit-test-dataset.json`

**Intent**: Zamrozić wypełniony przez użytkownika szablon bez zmian treści.

**Contract**: `eval-freeze-audit-dataset` z regułami testu; błędy walidacji poprawia użytkownik. `label_origin` opisuje etykiety ręczne.

#### 2. Raport końcowy i dokumentacja

**File**: `context/changes/audit-evaluation/eval-report.md`, `backend/README.md`

**Intent**: Opublikować wynik reguły progowej i opisać polecenia operatora.

**Contract**: raport z `eval-report-audit` zawiera osobno dev i test, wynik „spełnione / niespełnione” z rozstrzygającego przebiegu i uwagi użytkownika (`--note`). Polecenia opisują uruchomienie w kontenerze uv, bo `uv run` na hoście obecnie nie działa. Po przebiegu testowym nie zmieniamy konfiguracji, etykiet ani progów w ramach tej zmiany.

### Success Criteria:

#### Automated Verification:

- Zamrożony zestaw testowy przechodzi walidację: 24 przypadki, po 6 na kategorię notatki
- Są po 3 przebiegi testowe w obu zakresach, a rozstrzygający jest zapisany w pliku decyzji
- Kontrole backendu przechodzą (ruff, format, mypy, pytest)

#### Manual Verification:

- Użytkownik oznaczył 24 sprawy samodzielnie, bez oglądania wyników audytu dla nich
- Użytkownik przejrzał raport końcowy i zaakceptował opis ograniczeń

**Implementation Note**: Bez 24 spraw tej fazy nie zaczynamy i nie zamykamy S-11.

---

## Odstępstwa od planu

### 2026-11-29: pochodzenie etykiet testowych (F1 z przeglądu implementacji)

- **Stan według danych.** `label_origin` zamrożonego zestawu testowego mówi, że sprawy, tezy i etykiety napisał asystent AI na prośbę użytkownika, z przypisanych dokumentów, bez zaglądania do wyników audytu i dev, i że człowiek nie oznaczył ich niezależnie. To opis z metadanych; repozytorium go nie weryfikuje.
- **Czego to dotyczy.** Nie są spełnione założenia „Etykiety testowe są ręczne, bo tworzy je użytkownik”, kontrakt fazy 5 („`label_origin` opisuje etykiety ręczne”) i zakaz tworzenia spraw i etykiet testowych przez model lub agenta.
- **Pozycja 5.4.** Była zaznaczona w commicie fazy 5, a teraz jest odznaczona, bo przeczą jej metadane. Podczas triage padła odpowiedź „Samodzielnie”, niezgodna z metadanymi; późniejsza decyzja to poprawić dokumentację zgodnie z metadanymi.
- **Błędne wcześniejsze opisy.** Pierwsza wersja raportu i pierwotny opis commita fazy 5 mówiły o ręcznych etykietach. Raport został poprawiony i wygenerowany ponownie z tych samych zapisów. Za zgodą użytkownika przepisano lokalną historię: opis commita fazy 5 poprawiono bez zmian plików (9a96742 → 9a40fc6), przez co zmieniły się też numery dwóch następnych commitów (8bc4571 → 5e6cfe1, 7cf782c → b3ad42b). Pliki w commitach sprzed poprawki, w tym pierwsza wersja raportu, zostają w historii.
- **Bez zmian.** Zestaw, plik decyzji, progi, zapisy przebiegów, liczby i wynik „niespełnione”.
- **Skutek.** Wynik testu nie mierzy zgodności z niezależnymi ludzkimi etykietami, więc kryterium PRD o takim teście nie jest sprawdzone.

### 2026-11-29: oświadczenie o autorstwie etykiet testowych (po wpisie wyżej)

- **Oświadczenie.** Po testach i po poprawce F1 użytkownik oświadczył, że sprawy, tezy i etykiety w szablonie testowym napisał człowiek bez AI.
- **Sprzeczność.** `label_origin` szablonu i zamrożonego zestawu mówi coś przeciwnego. Nie wyjaśniono, skąd wzięło się to zdanie. Oświadczenia nie zweryfikowano. Zapis sesji implementacji tego nie rozstrzyga.
- **Zmiana wpisu wyżej.** Zdania ze „Stanu według danych”, „Czego to dotyczy” i „Skutku” opisują tylko to, co wynika z metadanych. Obecny stan to sporne autorstwo. Raport podaje oba źródła i został wygenerowany ponownie z tych samych zapisów.
- **Pozycja 5.4.** Zostaje odznaczona. Oświadczenie nie mówi, kto dokładnie był autorem i czy nie oglądał wyników audytu.
- **Skutek.** Wyniku testu nie należy przedstawiać jako potwierdzonej zgodności z niezależnymi ludzkimi etykietami. Zestaw, decyzja, progi, liczby i wynik „niespełnione” bez zmian. Opis commita 9a40fc6 podaje tylko wersję z metadanych.

### 2026-11-29: zaznaczenie 5.4 na podstawie oświadczenia (po wpisach wyżej)

- **Oświadczenie.** Przed archiwizacją użytkownik wybrał „Zaznacz 5.4”, potwierdzając, że 24 sprawy oznaczył sam, bez AI i bez oglądania wyników audytu.
- **Podstawa zaznaczenia.** 5.4 jest zaznaczone tylko na podstawie tego oświadczenia. Zastępuje to zdania z wpisów wyżej o pozostawieniu go odznaczonym. Oświadczenia nie zweryfikowano.
- **Sprzeczność pozostaje.** `label_origin` nadal mówi, że etykiety napisał asystent AI, a pochodzenia tego zdania nie wyjaśniono. Zaznaczone 5.4 nie potwierdza niezależnie ludzkich etykiet; raport nadal opisuje autorstwo jako sporne i nie był generowany ponownie.

## Testing Strategy

### Unit Tests:

- Walidacja zestawów, dopasowanie i miary, decyzja o progach, raport (`backend/tests/evals/test_audit_*.py`).

### Integration Tests:

- Filtr po dokumencie na bazie (`@pytest.mark.db`); runner z grafem i atrapą modelu.

### Manual Testing Steps:

1. Przegląd etykiet dev.
2. Przebieg jednego przypadku z prawdziwym modelem.
3. Przegląd arkusza kandydatów.
4. Przegląd wyników dev i wybór progów.
5. Przegląd raportu końcowego.

## Performance Considerations

Łącznie do 216 audytów (dev 12 × 2 zakresy × 3, test 24 × 2 × 3), uruchamianych po jednym. Każdy to wywołanie ekstrakcji i po jednym na tezę. Bramka potwierdzenia pokazuje szacowaną liczbę wywołań przed każdym przebiegiem.

## Migration Notes

Bez migracji bazy. Ewaluacja nie zapisuje audytów ani sesji w bazie.

## References

- Roadmapa: `context/foundation/roadmap.md` (S-11); PRD: FR-015, Success Criteria §Primary, NFR Czas analizy
- Pilotaż: `docs/pilotaz-audytu-techqa.md`
- Graf audytu: `context/archive/2026-11-26-resolved-case-audit/plan.md`
- Wzorzec zamrażania progu: `backend/app/evals/retrieval_dataset.py:956`

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles. See `references/progress-format.md`.

### Phase 1: Reguły oceny i zestaw deweloperski

#### Automated

- [x] 1.1 Kontrole backendu przechodzą — e936c26
- [x] 1.2 Testy dopasowania i miar obejmują przypadki graniczne — e936c26
- [x] 1.3 Zamrożony zestaw dev przechodzi walidację — e936c26

#### Manual

- [x] 1.4 Użytkownik zatwierdził etykiety 12 przypadków przed zamrożeniem — e936c26

### Phase 2: Uruchamianie ewaluacji

#### Automated

- [x] 2.1 Kontrole backendu przechodzą — d9fc6d3
- [x] 2.2 Testy db filtra po dokumencie przechodzą — d9fc6d3
- [x] 2.3 Testy runnera z atrapą modelu przechodzą — d9fc6d3

#### Manual

- [x] 2.4 Przebieg jednego przypadku daje artefakt i ślad z przypisanym dokumentem — d9fc6d3

### Phase 3: Narzędzia zestawu testowego

#### Automated

- [x] 3.1 Kontrole backendu przechodzą — 4cb88a5
- [x] 3.2 Testy losowania, wykluczeń i reguł zestawu testowego przechodzą — 4cb88a5
- [x] 3.3 Dwa przygotowania dają identyczne pliki — 4cb88a5

#### Manual

- [x] 3.4 Użytkownik potwierdził, że arkusz i szablon wystarczają — 4cb88a5

### Phase 4: Przebiegi deweloperskie i zamrożenie progów

#### Automated

- [x] 4.1 Kontrole backendu przechodzą — 27812b0
- [x] 4.2 Testy decyzji o progach przechodzą — 27812b0
- [x] 4.3 Ważne przebiegi dev w obu zakresach i raport są gotowe — 27812b0

#### Manual

- [x] 4.4 Użytkownik wybrał i zamroził oba progi — 27812b0

### Phase 5: Test niezależny i raport końcowy

#### Automated

- [x] 5.1 Zamrożony zestaw testowy przechodzi walidację — 9a40fc6
- [x] 5.2 Przebiegi testowe są wykonane, a rozstrzygający zapisany — 9a40fc6
- [x] 5.3 Kontrole backendu przechodzą — 9a40fc6

#### Manual

- [x] 5.4 Użytkownik oznaczył 24 sprawy bez oglądania wyników audytu — 9a40fc6
- [x] 5.5 Użytkownik zaakceptował raport końcowy — 9a40fc6
