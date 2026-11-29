<!-- IMPL-REVIEW-REPORT -->

# Implementation Review: S-12: eksperyment ze strategiami chunkingu

- **Plan**: context/changes/chunking-experiment/plan.md
- **Scope**: Full plan
- **Reviewed phases**: 1, 2, 3, 4, 5
- **Date**: 2026-11-29
- **Verdict**: REJECTED
- **Findings**: 1 critical, 5 warnings, 4 observations

Werdykt REJECTED wynika z F1, czyli z treści raportu z eksperymentu. Przegląd nie znalazł krytycznego błędu w kodzie, brakującej zmiany ani naruszenia „What We're NOT Doing”.

## Verdicts

| Dimension           | Verdict |
| ------------------- | ------- |
| Plan Adherence      | FAIL    |
| Scope Discipline    | PASS    |
| Safety & Quality    | WARNING |
| Architecture        | PASS    |
| Pattern Consistency | PASS    |
| Success Criteria    | PASS    |

## Kryteria sukcesu (ponownie 2026-11-29)

- `ruff check`, `ruff format --check`, `mypy`: bez błędów. `pytest`: 859 passed, 1 skipped, 3 deselected.
- `export_openapi.py`: `openapi.json` bez zmian.
- 5.1: druga próba zamrożenia odrzucona (exit 1), `decision.json` bez zmian (sha256 `78bbeeb2…`).
- 5.3: `eval-compare-retrieval` dla pięciu par dev: sekcje `result` identyczne, 0 różnych wektorów zapytań.
- 5.4: w pięciu bazach 0 fragmentów bez wektora; hashe stanów zgodne z przebiegami.
- 5.2: **nie powtórzono** (przy niesprawnej bramce ruszyłby test spoza decyzji). Podstawa: sprawdzenie z tego samego dnia i testy automatyczne.
- Nie powtórzono 2.2 i ręcznych kroków faz 1–3.

## Findings

### F1 — Raport pomija dwa płatne przebiegi dev, które zmieniają zwycięzcę

- **Severity**: ❌ CRITICAL
- **Impact**: 🔬 HIGH — architectural stakes; think carefully before deciding
- **Dimension**: Plan Adherence
- **Location**: context/changes/chunking-experiment/eval-report.md:134 (także sekcje „Uzasadnienie” i „Koszt przebiegów odpowiedzi”)
- **Detail**: Raport mówi, że płatne ewaluacje uruchomiono raz. To nieprawda. Przy próbie z kroku 4.4 (zamrożenie próbne `data/evals/decision-proba.json`, 19:18Z) uruchomiono wcześniej `eval-abstention --split dev` dla `sections-v1` (`…T191637Z`) i `chars-v1` (`…T191733Z`). Mają ten sam `config_sha256` i `state_sha256` co przebiegi użyte w decyzji. Wsparte tezy w mierze z reguły: `sections-v1` 26/26 (100%) wobec 27/28 (96,4%), `chars-v1` 32/34 (94,1%) wobec 31/31 (100%). Z wcześniejszym przebiegiem punktu odniesienia i pozostałymi liczbami bez zmian `context-v1` (96,8%) nie kwalifikuje się, a wygrywa `chars-v1` (131 > 130 trafień, 100%). Warunek cytatów zmienia się więc między identycznie skonfigurowanymi przebiegami. Od przebiegu zależą zwycięzca, lista dozwolona na teście i zalecenie. Nic nie wskazuje na wybieranie przebiegów: decyzja korzysta z późniejszego, kompletnego zestawu pięciu wariantów. Przebiegi wyszukiwania i wyniki testu wyszukiwania się nie zmieniają. Koszt tych dwóch przebiegów (ok. 0,22 USD) też pominięto: dev to ok. 0,73 USD, a dev z testem ok. 1,26 USD.
- **Fix A ⭐ Recommended**: Poprawić `eval-report.md` i linię wyniku w roadmapie: opisać oba przebiegi, niestabilność warunku cytatów i pełny koszt. `decision.json` bez zmian. Zalecenie sformułować tak: przewaga `context-v1` dotyczy wyszukiwania, a reguła z cytatami nie rozstrzyga stabilnie między wariantami.
  - Strength: Raport zgodny z dowodami, bez nowych kosztów i bez zmiany zamrożonej decyzji.
  - Tradeoff: Wybór według reguły zostaje formalnie ważny, ale słabo uzasadniony.
  - Confidence: HIGH — liczby sprawdzone w surowych plikach przebiegów.
  - Blind spot: Dwa przebiegi na wariant nie mierzą rozkładu zmienności.
- **Fix B**: Fix A oraz powtórzone płatne przebiegi dev dla zmierzenia zmienności, jako osobny pomiar, który nie zmienia decyzji.
  - Strength: Daje liczbę, na której plan przełączenia może oprzeć próg.
  - Tradeoff: Koszt ok. 0,10 USD na jeden przebieg wariantu; kuszące dobieranie wyniku po teście.
  - Confidence: MEDIUM — liczba powtórzeń potrzebna do wniosku nie jest znana.
  - Blind spot: Zmienności sędziego i odpowiedzi nie da się rozdzielić samym powtarzaniem.
- **Decision**: FIXED (Fix A). Pozostałych ustaleń nie rozpatrzono; użytkownik zdecydował o archiwizacji bez triage.

### F2 — Jednorazowość testu jest chroniona tylko częściowo

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: backend/app/cli.py:2177-2182; backend/app/evals/chunking_decision.py:36-49; backend/app/evals/chunking_report.py:295
- **Detail**: `eval-abstention` nie ma bramki, a `--split` domyślnie to `all` (domyślna wartość sprzed zmiany). Po dodaniu `--chunk-set` pominięcie `--split dev` uruchamia pytania testowe na dowolnym wariancie. `eval-retrieval --decision` przyjmuje dowolny plik decyzji, a zamrożenie nie wymaga wszystkich pięciu wariantów. Próbne zamrożenie pod inną ścieżką dopuszcza więc test wariantu, który nie jest końcowym zwycięzcą.
- **Fix**: Dla zestawów podkorpusu wymagać `--decision` przy `test` i `all` w obu ewaluacjach oraz przyjmować tylko decyzję z kompletem wariantów.
  - Strength: Reguła z procedury trafia do kodu.
  - Tradeoff: Zmiana CLI i testów; próby decyzji wymagają jawnego wyjątku dla dev.
  - Confidence: HIGH — domyślna wartość i brak bramki są w kodzie.
  - Blind spot: Nie sprawdzono innych skryptów polegających na domyślnym `all`.
- **Decision**: PENDING

### F3 — Zestawy w jednej bazie mogą po cichu zmienić ranking aplikacji

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: backend/app/techqa/importer.py:561-566
- **Detail**: Import nie kasuje już innych zestawów. Drugi zestaw w głównej bazie zmienia wspólne statystyki BM25 (test izolacji, runbook), a `state_sha256` zestawu `sections-v1` się nie zmienia. Zasada „jedna baza na wariant” istnieje tylko w runbooku. Stan teraz: główna baza ma tylko `techqa…/sections-v1` i `synthetic@v1/sections-v1`. Nie sprawdzono, czy po wcześniejszym imporcie z kroku 1.4 zostały martwe wiersze w indeksie.
- **Fix**: Wymagać jawnej flagi przy dodawaniu drugiego zestawu TechQA do bazy i opisać usuwanie zestawu z `VACUUM`/`REINDEX`.
  - Strength: Chroni produkcję przed zmianą, której nie widać w hashach.
  - Tradeoff: Przełączenie na `context-v1` musi świadomie obsłużyć okres z dwoma zestawami.
  - Confidence: HIGH — mechanizm potwierdzony testem w repo.
  - Blind spot: Nie zmierzono wielkości wpływu na pełnym korpusie.
- **Decision**: PENDING

### F4 — Zamrożenie przyjmuje przebiegi z nieudanymi pytaniami i błędami sędziego

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/chunking_report.py:249-292
- **Detail**: Pytania `failed` i oceny z `judge_error` po cichu wypadają ze wsparcia cytatów. Przy ok. 25–31 tezach może to zmienić warunek reguły. W zatwierdzonej decyzji (i w teście) jest 0 nieudanych pytań i 0 błędów sędziego, więc wynik na tym nie ucierpiał.
- **Fix**: W `_dev_evidence` odrzucać przebiegi z `outcome == "failed"` lub `judge_error`.
- **Decision**: PENDING

### F5 — Raport pomija udokumentowane odstępstwa

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Adherence
- **Location**: context/changes/chunking-experiment/eval-report.md, sekcja „Ograniczenia”
- **Detail**: Kroki 3.7 i 3.8 zaliczono na próbce 20 dokumentów zbudowanej Gemini ze starymi promptami. Nie ma więc zapisu ręcznego przeglądu kontekstów i granic z ocenianej budowy Qwen. Krok 3.6 zaliczono mimo braku ścisłej identyczności i na kopii bazy. Podkorpus ma 12 sąsiadów BM25 zamiast planowanych 20 (decyzja użytkownika, runbook.md:75).
- **Fix**: Dopisać te trzy ograniczenia do raportu.
- **Decision**: PENDING

### F6 — Koszt budowy może być zaniżony, a wygląda na dokładny

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: backend/app/techqa/llm_chunking.py:540-549
- **Detail**: Próby zakończone timeoutem, błędem przejściowym lub anulowaniem zwiększają `calls`, ale nie `calls_without_usage` ani tokeny. Dostawca mógł je policzyć. Nie ustalono, czy dotyczy to kwoty 0,8476 USD dla `topics-v1`.
- **Fix**: Liczyć każdą próbę bez danych o zużyciu w `calls_without_usage`, a kwotę z brakami podawać jako „co najmniej”; w raporcie tak opisać 0,85 USD.
- **Decision**: PENDING

### F7 — Budowa na pełnym korpusie ma trzy słabe punkty

- **Severity**: 💡 OBSERVATION
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: backend/app/techqa/llm_chunking.py:211, 385-411, 515-559
- **Detail**: `context-v1` tworzy wszystkie wiadomości i zadania przed pierwszym wywołaniem (przy ok. 105 tys. fragmentów szacunkowo ponad 1 GB, nie zmierzono). Zapis pamięci podręcznej urwany w środku znaku wielobajtowego daje `UnicodeDecodeError` dla całego pliku. Wyjątek spoza listy, np. błędna odpowiedź HTTP 200 dostawcy, przerywa budowę bez ponowienia.
- **Fix**: Przed pełną budową: ograniczona kolejka zadań, dekodowanie pamięci wiersz po wierszu, ograniczone ponawianie znanych błędów dostawcy.
- **Decision**: PENDING

### F8 — Do uwzględnienia przy wdrożeniu i przełączeniu

- **Severity**: 💡 OBSERVATION
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: backend/migrations/0009_chunk_search_text.sql; backend/app/synthetic/importer.py:177-188; backend/app/api/evidence.py:84-87
- **Detail**: Migracja 0009 nie ma skryptu cofającego i nie działa ze starym kodem. Import syntetyczny po zmianie dokumentów odmawia i każe ręcznie usunąć wiersz migawki. `/api/documents` dla innej migawki niż skonfigurowana nie wybiera zestawu, więc przy kilku zestawach może zmieszać ich fragmenty.
- **Fix**: Przekazać te punkty do planu przełączenia; w `/api/documents` wybierać zestaw deterministycznie.
- **Decision**: PENDING

### F9 — Raport i testy nie wykrywają części niespójności

- **Severity**: 💡 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/chunking_report.py:199, 464-501, 653
- **Detail**: `eval-report-chunking` nie przelicza trafień ani wsparcia cytatów z plików przebiegów, więc podmieniony plik z tym samym stanem zestawu da mieszany wiersz. W dwóch nowych plikach testów S-12 nie znaleziono testu odmowy przy różnym `dataset_sha256` lub podkorpusie. McNemar drukuje się jako `p=0.0000`.
- **Fix**: Porównać odtworzone `DevEvidence` z zamrożonym, dodać dwa testy odmowy i czytelny format p.
- **Decision**: PENDING

### F10 — Zapisy robocze są częściowo nieaktualne lub nietrwałe

- **Severity**: 💡 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Adherence
- **Location**: context/changes/chunking-experiment/runbook.md:188, 220; context/foundation/roadmap.md (S-12, Unknowns)
- **Detail**: Runbook mówi, że bramka S-12 dopiero powstanie i że `prices.json` jest pusty, i nie ma tabeli czasów ostatecznych budów. Liczby ponownie użytych wektorów są zgodne z logami (919, 8151, 472, 6, a także 306 dla `chars-v1`, którego raport nie wymienia), ale logi leżą tylko w katalogu tymczasowym sesji. Udział fragmentów poniżej 200 znaków sprawdzono w bazach: 1368/22007 (6,2%) i 14224/41615 (34,2%). W roadmapie S-12 zostało otwarte pytanie o kamień milowy, rozstrzygnięte w pozycji 7.
- **Fix**: Zapisać w runbooku tabelę budów z liczbami z logów, poprawić dwie linie i pole Unknowns.
- **Decision**: PENDING
