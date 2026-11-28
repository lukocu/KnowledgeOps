<!-- IMPL-REVIEW-REPORT -->

# Implementation Review: Porównanie wyszukiwania: BM25, wektory, hybryda

- **Plan**: context/changes/retrieval-comparison/plan.md
- **Scope**: Full plan
- **Reviewed phases**: 1, 2, 3, 4, 5
- **Date**: 2026-11-28
- **Verdict**: NEEDS ATTENTION
- **Findings**: 0 critical, 4 warnings, 6 observations

## Verdicts

| Dimension           | Verdict |
| ------------------- | ------- |
| Plan Adherence      | WARNING |
| Scope Discipline    | WARNING |
| Safety & Quality    | WARNING |
| Architecture        | PASS    |
| Pattern Consistency | PASS    |
| Success Criteria    | PASS    |

## Success criteria (uruchomione ponownie przy przeglądzie)

- Backend na jednorazowej bazie: `ruff check`, `ruff format --check`, `mypy`, `migrate` (z 0007) przeszły; `pytest`: 561 passed, 1 skipped, 3 deselected.
- Test na żywo `pytest -m live tests/test_embeddings.py`: 1 passed.
- Kontrakt: `export_openapi.py` i `npm run api:types` nie zmieniły plików.
- Frontend (Windows): `lint`, `format:check`, `typecheck`, `test` (30 passed), `build` przeszły.
- `docker compose config` przechodzi z profilem `embeddings` i bez niego.
- Kryterium 4.4: sekcje `result` dwóch lokalnych zapisów przebiegu testowego (`T144036Z`, `T151337Z`) są identyczne. Samych przebiegów nie powtórzono.
- Punktów Manual nie sprawdzano ponownie. 3.4, 4.5, 5.6 i 5.7 mają w Progress opis, że zostały zastąpione albo sprawdzone automatycznie.

Zakres przeglądu kodu: pliki priorytetowe backendu i diff frontendu. Przegląd jakości nie obejmował `retrieval_report.py` i `retrieval_metrics.py`, a testy sprawdził wybiórczo.

## Po triage

Po poprawkach na jednorazowej bazie przeszły `ruff check`, `ruff format --check`, `mypy`, `migrate` i `pytest` (566 passed, 1 skipped, 3 deselected); eksport OpenAPI nie zmienił kontraktu. Frontend nie był zmieniany. Kontrola pokrycia na działającej bazie (tylko odczyt) trwała 0,75 s i nie zgłosiła braków. Opisy w Findings dotyczą stanu sprzed poprawek.

## Findings

### F1 — Limit embeddingu zjada większość czasu na odpowiedź

- **Severity**: ⚠️ WARNING
- **Impact**: 🔬 HIGH — architectural stakes; think carefully before deciding
- **Dimension**: Safety & Quality
- **Location**: backend/app/settings.py:37, :56; backend/app/retrieval.py:494-507
- **Detail**: `embedding_timeout_s` = 20 s mieści się w `answer_deadline_s` = 25 s. Gdy serwer embeddingów wisi (nie odrzuca połączenia od razu), spadek do BM25 następuje po 20 s i na model zostaje około 5 s przy `chat_timeout_s` = 12 s, więc odpowiedź może skończyć się błędem mimo działającego spadku. Przy zimnym starcie (ok. 14 s, jeden pomiar) zostaje około 11 s. W audycie 12 tez przy współbieżności 3 to 4 fale po 20 s, czyli 80 z 90 s (wyliczenie z ustawień, nie pomiar). Limit 20 s to wcześniejsza decyzja użytkownika.
- **Fix A ⭐ Recommended**: Trzymać model załadowany w Ollamie (albo rozgrzewać go przy starcie), a po pierwszym przekroczeniu limitu w audycie nie próbować embeddingów dla kolejnych tez.
  - Strength: Usuwa zimny start, który był powodem długiego limitu, i ogranicza koszt awarii w audycie.
  - Tradeoff: Model stale zajmuje pamięć GPU; potrzebna logika w audycie.
  - Confidence: MED — wyliczenie z kodu jest pewne, sposobu utrzymania modelu w Ollamie nie sprawdzono w dokumentacji.
  - Blind spot: Nie mierzono zachowania przy zawieszonym (nie zatrzymanym) serwerze.
- **Fix B**: Wydłużyć `answer_deadline_s` i `audit_deadline_s`.
  - Strength: Mała zmiana w ustawieniach.
  - Tradeoff: Jeszcze dalej od celu p95 < 10 s.
  - Confidence: MED — nie wiadomo, jaki zapas wystarczy dla modelu czatu.
  - Blind spot: Limity po stronie frontendu.
- **Decision**: SKIPPED

### F2 — Częściowy brak wektorów pogarsza wyniki bez sygnału

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: backend/app/retrieval.py:133-136, :379-386
- **Detail**: Złączenie po `text_sha256` pomija fragmenty bez aktualnego wektora, a `EmbeddingUnavailableError` powstaje tylko przy zerze wierszy. Po imporcie lub zmianie zestawu syntetycznego bez `build-embeddings` nowe fragmenty nie trafiają do `vector`, a w `hybrid` dostają tylko punkty z BM25. Rekord i interfejs nadal mówią `hybrid`, bez `fallback_reason`. Może zniknąć jedna strona sprzeczności. Pokrycie sprawdza tylko `eval-retrieval`, i tylko dla zestawu TechQA.
- **Fix A ⭐ Recommended**: Ostrzegać operatora: po imporcie kazać uruchomić `build-embeddings`, a przy starcie i w preflight ewaluacji logować pokrycie każdego aktywnego zestawu.
  - Strength: Korzysta z istniejącego `embedding_coverage`; nie zmienia ścieżki zapytania.
  - Tradeoff: Interfejs nadal nie pokaże niepełnego pokrycia.
  - Confidence: HIGH — funkcja pokrycia już istnieje.
  - Blind spot: Operator może przeoczyć log.
- **Fix B**: Przy niepełnym pokryciu spadać jawnie do BM25 (z pamięcią podręczną wyniku kontroli).
  - Strength: Zgodne z zasadą planu „bez cichej degradacji”.
  - Tradeoff: Jeden brakujący wektor wyłącza hybrydę; potrzebne unieważnianie pamięci podręcznej.
  - Confidence: MED — koszt kontroli na 105 tys. fragmentów nie był mierzony.
  - Blind spot: Czy potrzebny nowy `fallback_reason` w kontrakcie API.
- **Decision**: FIXED (Fix A): ostrzeżenia przy starcie backendu, po importach i przed eval-abstention oraz eval-conflicts

### F3 — Ewaluacje ze spadkiem do BM25 wyglądają jak czyste przebiegi hybrydowe

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/runner.py:527-561; backend/app/evals/conflicts.py:1095-1131
- **Detail**: W `eval-abstention` i `eval-conflicts` hash konfiguracji powstaje z metody skonfigurowanej, przed wykonaniem. Przebieg, w którym część albo wszystkie przypadki spadły do BM25, ma ten sam hash co czysty. Metadane Langfuse i podsumowanie CLI nie podają liczby spadków; pokazują ją tylko surowy JSON i raport Markdown. `eval-retrieval` tego problemu nie ma, bo błąd embeddingów przerywa przebieg.
- **Fix**: Dodać liczbę spadków do podsumowania CLI i metadanych Langfuse, a ewaluację z choć jednym spadkiem domyślnie kończyć błędem po zapisaniu surowego wyniku.
  - Strength: Hash zostaje bez zmian, więc stare przebiegi BM25 nadal się zgadzają.
  - Tradeoff: Chwilowa awaria Ollamy unieważni płatny przebieg.
  - Confidence: HIGH — `count_fallbacks` już istnieje.
  - Blind spot: Czy ktoś celowo chce mierzyć przebieg ze spadkami.
- **Decision**: FIXED: eval-abstention i eval-conflicts kończą się kodem 1 przy spadku; liczba spadków jest w terminalu i jako ocena przebiegu retrieval_fallback_count w Langfuse (nie w metadanych, bo powstają przed wykonaniem)

### F4 — Zestaw w repo nie odpowiada hashom w raporcie

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Plan Adherence
- **Location**: backend/evals/retrieval-dataset.json; context/changes/retrieval-comparison/eval-report.md:112, :172
- **Detail**: Raport podaje hash zestawu `906ce1a7…`, a plik w repo daje `3597ea86…`. `decision.config_sha256` nie da się odtworzyć z commitów, więc nowy przebieg `--split test` powinien zostać zablokowany (wniosek z kodu, nie uruchomiono). Raport mówi o tym w ograniczeniach; notatki w `change.md` tego nie wymieniają.
- **Fix A ⭐ Recommended**: Zostawić wyniki i dopisać to odstępstwo do `change.md`.
  - Strength: Raport już to ujawnia; identyfikatory, podział, złote dokumenty i etykiety są bez zmian. Użytkownik wcześniej zrezygnował z ponownego przebiegu.
  - Tradeoff: Odtwarzalność z repo pozostaje niepełna.
  - Confidence: HIGH — dotyczy tylko dokumentacji.
  - Blind spot: S-12 i S-13 mogą potrzebować przebiegu bazowego na obecnym pliku.
- **Fix B**: Powtórzyć przebiegi, zamrozić decyzję z tym samym progiem i wygenerować raport od nowa.
  - Strength: Przywraca pełną odtwarzalność.
  - Tradeoff: Około godziny pracy; wyniki testu są już znane, więc raport musi to powiedzieć.
  - Confidence: MED — wymaga obsługi ponownego zamrożenia decyzji.
  - Blind spot: Limit zapytań Langfuse.
- **Decision**: FIXED (Fix A): odstępstwo dopisane do change.md

### F5 — Dokumentacja nie opisuje, co `eval-retrieval` wysyła do Langfuse

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Adherence
- **Location**: docs/przeplyw-danych.md:19-25
- **Detail**: Domyślnie do Langfuse trafiają: identyfikator i pełna treść pytania TechQA, split, złoty dokument, etykieta przeglądu, rankingi, wyniki i hashe. Wyłącza to `--no-langfuse`. Zdanie o tym, że treść nie opuszcza maszyny, dotyczy tylko embeddingów. Dodatkowo roadmapa w pytaniu otwartym 1 nadal ma próg Recall@k jako otwarty. Oba pliki są w `.gitignore`.
- **Fix**: Dodać sekcję o `eval-retrieval` i zaktualizować pytanie otwarte w roadmapie.
- **Decision**: FIXED: sekcja w docs/przeplyw-danych.md i stan pytania otwartego 1 w roadmapie (oba pliki poza Gitem)

### F6 — Brak testu spadku do BM25 w ewaluacji sprzeczności

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: backend/tests/evals/test_conflicts.py
- **Detail**: Testy uruchamiające graf używają tylko `bm25`. Usunięcie pola `retrieval` albo ostrzeżenia z raportu nie zostałoby wykryte testem spadku. Odpowiednik dla abstencji istnieje w `test_runner.py`.
- **Fix**: Dodać dla `run_conflicts_eval` test wzorowany na `test_hybrid_run_without_embeddings_records_the_bm25_fallback`.
- **Decision**: FIXED: test spadku w test_conflicts.py

### F7 — Błąd publikacji w Langfuse gubi policzone wyniki

- **Severity**: 👁 OBSERVATION
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/retrieval_runner.py:388-422; backend/app/evals/retrieval_langfuse.py:41-42, :188-195
- **Detail**: Surowy JSON powstaje dopiero po publikacji. Tak przepadł pierwszy przebieg testowy po HTTP 429 (notatka w `change.md`); ponawianie dodano tylko do części wywołań. Nazwa przebiegu w Langfuse nie ma znacznika czasu, więc powtórzenie dostaje tę samą nazwę; zachowania Langfuse przy duplikacie nie sprawdzono.
- **Fix**: Zapisywać plik przed publikacją, potem dopisywać identyfikatory Langfuse; do nazwy przebiegu dodać czas UTC.
  - Strength: Długi przebieg nie przepada przez błąd zewnętrznej usługi.
  - Tradeoff: Plik zapisywany dwa razy.
  - Confidence: MED — zmiana nazwy może wpłynąć na porównywanie przebiegów.
  - Blind spot: Kod raportu czytający referencje Langfuse.
- **Decision**: FIXED: zapis przed publikacją i czas UTC w nazwie eksperymentu

### F8 — Nieużywany indeks HNSW i nieprawdziwy komentarz w migracji

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: backend/migrations/0007_chunk_embeddings.sql:23-27
- **Detail**: Po decyzji o wyszukiwaniu dokładnym indeks jest nadal budowany i aktualizowany przy każdym zapisie wektora. Komentarz mówi, że parametry HNSW wchodzą do hasha przebiegu, a nie wchodzą. Indeks zostawiono świadomie (`change.md`).
- **Fix**: Nie edytować zastosowanej migracji. Sprostowanie jest już w `embeddings_index.py`; indeks usunąć nową migracją tylko wtedy, gdy S-12 i S-13 nie będą go potrzebować.
- **Decision**: SKIPPED

### F9 — Statystyki McNemara w raporcie nie mają kodu w repo

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Adherence
- **Location**: context/changes/retrieval-comparison/eval-report.md:168
- **Detail**: Plan wymaga raportu z surowych wyników. Liczby i wartości p pochodzą z osobnego skryptu, którego nie ma w repo, i weszły przez `--note`. Nie są częścią reguły decyzji. Przegląd ich nie przeliczył.
- **Fix**: Dodać obliczenie do generatora raportu albo dopisać w raporcie, że skryptu nie ma w repo.
- **Decision**: FIXED: uwaga w eval-report.md, że skryptu nie ma w repo

### F10 — Zmiany spoza planu bez wpisu w planie

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Scope Discipline
- **Location**: commit 76ebd27; commit 3340081; docker-compose.yml:44
- **Detail**: Zmieniono harnessy ewaluacji S-06 i S-07 (nowe pola, dodatkowe pola hasha dla metod innych niż BM25, ostrzeżenie w raporcie) i naprawiono `package-lock.json` dla CI. Backend w Compose czyta adres embeddingów z `EMBEDDING_DOCKER_BASE_URL` (opisane w Compose, README i `.env.example`). Zmiany wyglądają na potrzebne, ale `plan.md` i `change.md` ich nie wymieniają.
- **Fix**: Dopisać te trzy zmiany do notatek w `change.md`.
- **Decision**: FIXED: zmiany dopisane do change.md
