<!-- IMPL-REVIEW-REPORT -->

# Implementation Review: Ewaluacja audytu (S-11, FR-015)

- **Plan**: context/changes/audit-evaluation/plan.md
- **Scope**: Full plan
- **Reviewed phases**: 1, 2, 3, 4, 5
- **Date**: 2026-11-29
- **Verdict**: REJECTED
- **Findings**: 1 critical, 4 warnings, 3 observations

## Verdicts

| Dimension           | Verdict |
| ------------------- | ------- |
| Plan Adherence      | FAIL    |
| Scope Discipline    | WARNING |
| Safety & Quality    | WARNING |
| Architecture        | PASS    |
| Pattern Consistency | PASS    |
| Success Criteria    | WARNING |

## Weryfikacja kryteriów sukcesu

Uruchomione ponownie w kontenerze uv na HEAD (8bc4571):

- `ruff check`, `ruff format --check` (140 plików), `mypy` (132 pliki): bez błędów.
- `pytest`: 724 przeszły, 1 pominięty (brak `corpus.zip`), 3 odznaczone.
- Testy `db` filtra po dokumencie: 13 przeszło, 6 odznaczonych.
- Sześć plików testów audytu: 139 przeszło.
- Zestawy: dev 12 przypadków (po 3 na ocenę notatki), test 24 (po 6). Sprawdzone liczności i daty zatwierdzenia; pełna walidacja z bazą nie była powtarzana.

Nie powtarzano: płatnych przebiegów ani porównania dwóch przygotowań kandydatów (3.3; sprawdzone w fazie 3).

Pozycji ręcznej 5.4 przeczą metadane zestawu (F1). Pozostałych pozycji ręcznych nie da się zweryfikować z repozytorium.

Ustalenia F2–F6 opisują luki w kodzie. W wykonanych przebiegach testowych nie było nieudanych audytów ani spadków do BM25, uruchamiano je po kolei, a wyjście nie zawierało ostrzeżeń o wektorach.

## Findings

### F1 — Raport podaje nieprawdziwe pochodzenie etykiet testowych

- **Severity**: ❌ CRITICAL
- **Impact**: 🔬 HIGH — stawka architektoniczna; przemyśl przed decyzją
- **Dimension**: Plan Adherence
- **Location**: backend/app/evals/audit_report.py:34; context/changes/audit-evaluation/eval-report.md:569; backend/evals/audit-test-dataset.json (`label_origin`)
- **Detail**: Pole `label_origin` zamrożonego zestawu (i wypełnionego szablonu) brzmi: „Cases, claims, and labels were authored by an AI assistant at the user's request from the assigned candidate documents, without consulting audit or dev results; they have not been independently labeled by a human.” Raport ignoruje to pole i drukuje stały tekst „ręczne, utworzone przez użytkownika”, bez takiego ograniczenia. Commit 9a96742 mówi o przypadkach „ręcznie oznaczonych”, a pozycja 5.4 jest zaznaczona. Plan zabrania tworzenia spraw i etykiet testowych przez model lub agenta. Odpowiedź w sesji („Samodzielnie”) i potwierdzenie 5.4 są sprzeczne z metadanymi; przegląd nie rozstrzyga, jak sprawy faktycznie powstały. Test jest przy zamrażaniu sprawdzany tylko pod kątem niepustego `label_origin`, a przy tej implementacji pole nie zostało przeczytane przed publikacją raportu. Jeśli metadane są prawdziwe, zgodność 42/50 i 20/24 mierzy zgodność z etykietami AI, a kryterium PRD (zgodność z ręcznymi etykietami na niezależnym zestawie) nie jest sprawdzone. Nic nie zostało wypchnięte.
- **Fix A ⭐ Recommended**: Opisać pochodzenie zgodnie z metadanymi: raport ma brać je z `label_origin` (lub z poprawionego opisu), dodać ograniczenie o etykietach AI bez niezależnego oznaczenia przez człowieka, wygenerować raport ponownie z tych samych zapisów, poprawić 5.4, dopisać w planie odstępstwo i poprawić treść lokalnego commita 9a96742 (zmiana historii wymaga osobnej zgody). Zamrożonego zestawu, decyzji i progów nie zmieniać.
  - Strength: Publikowane materiały przestają przeczyć danym; bez płatnych wywołań.
  - Tradeoff: Wynik nie spełnia założenia o ręcznym, niezależnym teście; S-11 nie można uznać za zamknięty w tym zakresie.
  - Confidence: HIGH — metadane i tekst raportu sprawdzone bezpośrednio.
  - Blind spot: Zakres udziału człowieka w tworzeniu lub sprawdzaniu spraw jest nieznany.
- **Fix B**: Fix A, a następnie osobna zmiana z nowym zestawem oznaczonym wyłącznie przez człowieka i nowym testem.
  - Strength: Daje wynik, który może odpowiadać na kryterium PRD.
  - Tradeoff: Nowe 24 sprawy i płatne przebiegi; progi i wyniki obecnego testu są już znane.
  - Confidence: MEDIUM — wymaga ustalenia, jak traktować progi przy drugim teście.
  - Blind spot: Nie sprawdzono, czy puli kandydatów wystarczy na rozłączny zestaw.
- **Decision**: SKIPPED. Podczas triage padła odpowiedź, że sprawy powstały „Samodzielnie” (bez AI). Nie wyjaśnia ona, skąd wzięła się przeciwna treść `label_origin`, i nie została niezależnie potwierdzona. Sprzeczność pozostaje w repozytorium, więc wyniku testu nie należy przedstawiać jako potwierdzonego testu na ręcznych, niezależnych etykietach, dopóki nie zostanie wyjaśniona.
- **Aktualizacja po triage (2026-11-29)**: zapadła decyzja o zastosowaniu Fix A. Opis w raporcie jest przypisany do hasha zestawu i zgodny z `label_origin`, doszło ograniczenie, a raport wygenerowano ponownie z tych samych zapisów (liczby i werdykt bez zmian). W planie dopisano odstępstwo i odznaczono 5.4. Zestawu, decyzji i progów nie zmieniono. Po osobnej zgodzie przepisano opis commita fazy 5 bez zmian plików. Numery lokalnych commitów: 9a96742 → 9a40fc6, 8bc4571 → 5e6cfe1, 7cf782c → b3ad42b; pozostałe sekcje tego przeglądu używają starych. Pliki w commitach sprzed poprawki, w tym pierwsza wersja raportu, zostają w historii. Test na niezależnych ludzkich etykietach nie powstał (Fix B nie był wykonywany). Werdykt REJECTED i pozostałe sekcje opisują stan z chwili przeglądu.
- **Oświadczenie po poprawce (2026-11-29)**: użytkownik oświadczył, że sprawy, tezy i etykiety napisał człowiek bez AI. Przeczy to `label_origin`; pochodzenia tego zdania nie wyjaśniono, a oświadczenia nie zweryfikowano. Raport i plan opisują teraz autorstwo jako sporne. 5.4 zostaje odznaczone.
- **Przed archiwizacją (2026-11-29)**: 5.4 zaznaczono na podstawie oświadczenia użytkownika, że 24 sprawy oznaczył sam, bez AI i bez oglądania wyników audytu. Oświadczenia nie zweryfikowano; sprzeczność z `label_origin` pozostaje.

### F2 — Zestaw testowy nie jest zablokowany przed pierwszym ważnym przebiegiem

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — rzeczywisty kompromis
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/audit_decision.py:87-163
- **Detail**: Po przerwanym lub nieważnym przebiegu testowym widać wyniki, a hash zestawu nie jest jeszcze zapisany, więc zestaw można zmienić i uruchomić ponownie. `freeze_audit_thresholds` nie sprawdza, czy istnieją już przebiegi testowe, więc po usunięciu pliku decyzji progi można wybrać po obejrzeniu testu. Nie ma śladów, że to się stało.
- **Fix**: Zapisywać hash zestawu przed pierwszym wywołaniem modelu w pierwszym przebiegu testowym i odmawiać zamrożenia progów, gdy istnieją przebiegi testowe.
  - Strength: Zamyka obie drogi dopasowania testu do wyników.
  - Tradeoff: Zmienia kontrakt pliku decyzji; nie stosować do istniejącej decyzji.
  - Confidence: HIGH — ścieżka widoczna w kodzie.
  - Blind spot: Usunięcie zapisów i decyzji jednocześnie nadal wymaga historii git.
- **Decision**: FIXED. Test odmawia startu, gdy wcześniejszy zapis testowy ma inny hash zestawu; zamrożenie progów odmawia, gdy istnieją zapisy testowe. Kontrola opiera się na zapisach, więc nie chroni po usunięciu ich razem z decyzją.

### F3 — Przebieg może być ważny przy niepełnym wyszukiwaniu

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — rzeczywisty kompromis
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/audit_runner.py:276-339
- **Detail**: Brak części wektorów daje tylko ostrzeżenie w konsoli, niezapisane w artefakcie. Wywołanie wyszukiwania jest rejestrowane dopiero po powrocie, więc spadek do BM25, który sam zawiedzie lub zostanie przerwany limitem czasu, nie jest policzony.
- **Fix**: Zapisywać pokrycie wektorów w artefakcie i unieważniać przebieg przy niepełnym; liczyć błąd embeddingów w chwili wystąpienia.
  - Strength: Ważność przebiegu odpowiada temu, co obiecuje plan.
  - Tradeoff: Więcej nieważnych przebiegów.
  - Confidence: MEDIUM — z przeglądu statycznego, bez odtworzenia.
  - Blind spot: Nie zmierzono pokrycia wektorów.
- **Decision**: FIXED. Artefakt ma `missing_vectors`, brak wektorów unieważnia przebieg, a spadek do BM25 jest liczony przed próbą BM25 (opcjonalne `on_fallback` w app/retrieval.py).

### F4 — Hash konfiguracji nie obejmuje kodu, który wydaje oceny

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — rzeczywisty kompromis
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/audit_runner.py:98-129
- **Detail**: Zmiana reguł audytu, grafu, schematów wyjścia lub SQL wyszukiwania po zamrożeniu progów nie zmienia hasha. W kontenerze uv `git_commit` jest pusty. Między commitami p4 i p5 kod w `backend/app` się nie zmienił.
- **Fix**: W przyszłych ewaluacjach przekazywać z hosta commit i stan drzewa roboczego do artefaktu i raportu.
  - Strength: Daje ślad wersji kodu bez kruchego hashowania plików.
  - Tradeoff: Ujawnia zmianę, ale jej nie blokuje.
  - Confidence: HIGH — lista pól hasha jest jawna.
  - Blind spot: Hashowania plików potoku nie oceniono.
- **Decision**: FIXED. Commit i stan drzewa przekazuje host (`EVAL_GIT_COMMIT`, `EVAL_GIT_DIRTY`); są w artefakcie i raporcie. Zmiany kodu są widoczne, ale nie blokowane.

### F5 — Awaria infrastruktury może dać rozstrzygający wynik

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — rzeczywisty kompromis
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/audit_runner.py:406-413
- **Detail**: Po kontroli wstępnej szeroki `except` zapisuje także błędy bazy i konfiguracji jako wyniki `błąd`, a przebieg zostaje ważny. Plan mówi tylko, że błędy modelu nie unieważniają przebiegu.
- **Fix**: Błędy bazy i połączeń mają unieważniać przebieg; zachowanie przy całkowitej niedostępności modelu ustala właściciel.
  - Strength: Zgodne z brzmieniem planu.
  - Tradeoff: Wymaga rozróżnienia typów błędów.
  - Confidence: MEDIUM — granica między błędem modelu a infrastruktury bywa nieostra.
  - Blind spot: Nie sprawdzono typów wyjątków dostawcy.
- **Decision**: FIXED. `psycopg.Error` daje powód nieważności `infrastructure`; błędy modelu bez zmian.

### F6 — Równoległe przebiegi testowe mogą trwale zablokować raport

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — szybka decyzja
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/audit_decision.py:173-216; backend/app/evals/audit_report.py:89-93
- **Detail**: Decyzja zapisuje przebieg, który skończył się pierwszy, a raport wymaga tego, który zaczął się pierwszy.
- **Fix**: Zablokować równoległe przebiegi testowe plikiem blokady.
- **Decision**: FIXED. Plik blokady `audit-test.lock` w katalogu przebiegów.

### F7 — Brak kontroli kopiowania treści źródłowych do zestawów

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — szybka decyzja
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/audit_dataset.py:399-439
- **Detail**: Zamrożenie nie porównuje tekstów z dokumentami. Ręczne porównanie opisów i notatek testowych z arkuszem kandydatów: brak wspólnych wycinków od 60 znaków; od 40 znaków w opisach T03, T18, T21 i notatce T23. Commit fazy 5 zatwierdzono z tą informacją. Zestawu dev tak nie porównano.
- **Fix**: Przed push przejrzeć te cztery przypadki.
- **Decision**: FIXED w zakresie przygotowania przeglądu: lokalny arkusz `data/evals/audit-test-overlaps.md` (wycinki 47–57 znaków w T03, T18, T21 i T23). Ocena arkusza przez właściciela przed push pozostaje otwarta. Zestawu nie zmieniano.
- **Ocena właściciela (2026-11-29)**: cztery wycinki z arkusza mogą zostać w repozytorium. Dotyczy to tylko tych wycinków; zestawu dev tak nie porównano.

### F8 — Drobne rozbieżności spoza planu

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — szybka decyzja
- **Dimension**: Scope Discipline
- **Location**: .claude/launch.json; backend/app/evals/audit_prepare.py
- **Detail**: Commit d9fc6d3 zawiera nieplanowany `.claude/launch.json` (serwer frontendu). Generowana instrukcja używa `docker compose run`, a README opisuje kontener uv (ostrzeżenie w README dotyczy tylko `eval-audit`).
- **Fix**: Odnotować jako świadome odstępstwa.
- **Decision**: FIXED przez odnotowanie świadomych odstępstw: `.claude/launch.json` (konfiguracja serwera frontendu, bez wpływu na ewaluację) pozostaje w repozytorium; wygenerowana instrukcja zamrażania z `docker compose run` pozostaje, a ostrzeżenie w README dotyczy `eval-audit`.

## Triage (2026-11-29)

- Naprawione: F2, F3, F4, F5, F6, F7 (ocena arkusza otwarta), F8.
- Pominięte: F1 (krytyczne, sprzeczność otwarta). Werdykt REJECTED pozostaje.
- Bramki po poprawkach: ruff, format, mypy bez błędów; pytest 731 przeszło, 1 pominięty, 3 odznaczone; testy `db` filtra: 13 przeszło.
- Kontrola celowego zepsucia: po osłabieniu zabezpieczeń F2, F3, F5 i F6 nie przeszło 6 nowych testów (50 przeszło); kod przywrócono. Dla F4 jest test, bez osobnego zepsucia.
- Płatnych przebiegów nie uruchamiano. Zestawu, decyzji, progów i raportu końcowego nie zmieniano.
