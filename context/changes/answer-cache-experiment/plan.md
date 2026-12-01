# Answer Cache Experiment Implementation Plan

## Overview

S-14 porównuje RAG bez cache, dokładny cache odpowiedzi i cache semantyczny. Eksperyment mierzy trafienia, błędne ponowne użycia, jakość odpowiedzi i cytatów, czas oraz koszt na tych samych sekwencjach.

## Current State Analysis

S-06 dostarcza bazę ewaluacji na TechQA i ocenę abstencji oraz jakości cytatów. Raport S-06 używa BM25 i mierzy czas grafu, dlatego S-14 odtwarza własny wariant bez cache na tych samych danych i z tą samą granicą pomiaru co warianty cache. Graf odpowiedzi pobiera źródła, generuje, weryfikuje i cytuje. API przypisuje rekordy odpowiedzi do sesji. Istniejący zestaw nie opisuje parafraz, myląco podobnych pytań i zmian danych.

## Desired End State

Operator może zwalidować dane, uruchomić smoke bez płatnych wywołań, skalibrować wariant na dev i przeprowadzić porównanie według zamrożonego protokołu. Raport pozwala sprawdzić każdą decyzję o ponownym użyciu i ustalić, przy jakim udziale powtórzeń cache uzasadnia koszt.

### Key Discoveries

- Budowa grafu RAG jest w `backend/app/answering/graph.py:78`. Stan źródeł i preferencje odpowiedzi wpływają na wynik.
- `backend/app/embeddings.py:83` udostępnia embedding pytania. Liczenie i wyszukiwanie wektorów jest częścią czasu żądania semantycznego.
- `backend/app/evals/runner.py:282` zawiera wzorzec pomiaru odpowiedzi i oceny. `backend/app/evals/reranking_protocol.py:61` pokazuje wzorzec zamrażania protokołu.
- Materiał `01_01_grounding` z AI Devs 4 wiąże artefakty etapów z hashem wejść. S-14 stosuje tę zasadę do wykrywania dezaktualizacji oraz sprawdzania zgodności przebiegów.

## What We're NOT Doing

Poza zakresem są wdrożenie cache w produkcji, API i interfejs, migracje, współdzielony magazyn i osobna optymalizacja cache embeddingów. Porównanie korzysta z jednej przypiętej konfiguracji świeżego RAG.

## Implementation Approach

Użyć jednego CLI i wspólnych scenariuszy. Każde ramię odtwarza zamrożony porządek żądań we własnym stanie, a kolejność ramion równoważyć z góry między scenariuszami, by ograniczyć wpływ rozgrzania i zmian w usługach. Liczyć koszty każdego wariantu według rzeczywiście wykonanych połączeń, przechowując artefakty lokalnie zgodnie z regułami repozytorium. Parametry i kryteria zamrozić na podstawie dev przed pełnym testem.

## Critical Implementation Details

### State sequencing

Cache key musi odzwierciedlać dokładnie stan użyty przez retrieval. To samo ID źródła po reimporcie może reprezentować inny tekst. Scenariusze zmian wykonują się sekwencyjnie w odizolowanych danych, a każde ramię ponawia tę samą zmianę między żądaniami.

### Performance constraints

Nie budować pomiaru przez odtworzenie gotowych odpowiedzi z artefaktu bazowego. Koszt fingerprintu, embeddera i walidacji musi być uwzględniony wszędzie, gdzie dany wariant faktycznie go ponosi. Sędzia jest kosztem eksperymentu, a pomiar czasu żądania kończy się przed oceną.

## Phase 1: Dane i porównanie trzech wariantów

### Overview

Przygotować wersjonowane scenariusze i działające lokalnie CLI. Ten etap kończy się powtarzalnym przebiegiem ze stubami.

### Changes Required:

#### 1. Dane i walidacja

**File**: `backend/app/evals/answer_cache_dataset.py`, `backend/tests/fixtures/answer_cache/`, `backend/tests/test_answer_cache_dataset.py`

**Intent**: Zbudować zestaw par i sekwencji na bazie TechQA i kontrolowanych zmian źródła. Zapisać dowód i oczekiwane zachowanie dla każdego przypadku.

**Contract**: Manifest podaje identyfikator scenariusza i grupy, split, kolejność żądań, pytania, kontekst, rewizje, oczekiwane fakty i wskazania do fragmentów. Oznacza, czy odpowiedź z poprzedniego żądania może zostać użyta i dlaczego. Grupy łączą pytania, ich warianty i wspólne dokumenty przed podziałem. Loader odrzuca zduplikowane identyfikatory, przeciek grup lub dokumentów, brak dowodu i błędną kolejność. Manifest ma pokrywać dokładne powtórzenie, parafrazę, nowe pytanie, trudne pary z różną odpowiedzią (m.in. wersja, liczba, produkt i negacja), zmianę tekstu pod tym samym identyfikatorem, zmianę wersji indeksu bez zmiany tekstu oraz zmianę sesji. Scenariusze zmian oznaczyć jako kontrolowane. W scenariuszu źródłowym najpierw sprawdzić, że świeży RAG ma dostęp do właściwej rewizji, a w scenariuszu indeksowym odnotować stan indeksu użyty przez retrieval.

#### 2. Tryby CLI i granice ponownego użycia

**File**: `backend/app/evals/answer_cache.py`, `backend/app/evals/answer_cache_runner.py`, `backend/tests/test_answer_cache_runner.py`

**Intent**: Porównywać brak cache, dopasowanie dokładne i dopasowanie semantyczne w jednym narzędziu operatora. Każdy wariant wykonuje tę samą sekwencję od pustego stanu. Użyć istniejącego grafu przy każdym nietrafieniu.

**Contract**: `python -m app.evals.answer_cache_runner` udostępnia walidację, lokalny smoke, pilotaż i przebieg z zamrożonym protokołem. Cache jest w pamięci, prywatny dla ramienia i biegu. Klucz izolacji zawiera sesję, język i kontekst odpowiedzi, uporządkowane aktywne źródła wraz z hashem ich faktycznej treści, stan indeksu i zestawu fragmentów, konfigurację retrieval, model i wersje promptów. Odczyt i zapis używają tej samej wersji kontekstu. Brak lub niespójność danych o wersji wymusza świeże wykonanie. Tryb dokładny używa identycznego tekstu w danym kontekście. Tryb semantyczny najpierw sprawdza trafienie dokładne, a potem najwyższe podobieństwo kosinusowe w tym samym kontekście. Przy remisie między różnymi odpowiedziami, niezgodności jawnych ograniczeń, wyniku poniżej progu, błędzie embeddingu lub nieweryfikowalnym cytacie uruchamia świeży RAG. Zapisuje wyłącznie poprawnie zakończony wynik z cytatami, z wyłączeniem odmów, konfliktów, błędów i odpowiedzi niekompletnych. Odczyt weryfikuje identyfikatory, zakres i treść cytatów w aktywnych źródłach.

**Contract pomiaru**: Każdy wiersz zawiera identyfikatory żądania, źródła odpowiedzi i ramienia, decyzję cache wraz z przyczyną, wersje kontekstu, czas, status i dane o użyciu usług. Zegar obejmuje czynności wykonywane dla tego żądania od wyboru kontekstu do gotowego wyniku, łącznie z obliczeniem stanu, embeddingiem, wyszukaniem, weryfikacją i zapisem cache. Sędzia działa poza zegarem. Stan źródła lub indeksu pobierać z odizolowanych migawek lub kontrolowanych fixture, po zakończeniu aktualizacji i przed następnym żądaniem.

### Success Criteria:

#### Automated Verification:

- Walidator zbioru wykrywa przeciek dev/test, brak dowodu i niespójny manifest.
- Testy trybów CLI potwierdzają izolację, fallback, wykluczenie odmów i poprawne zachowanie po zmianie źródła i indeksu.
- Smoke ze stubami wykonuje te same żądania we wszystkich trzech trybach i zapisuje kompletne artefakty.
- Ruff, formatowanie, mypy i testy backendu przechodzą.

#### Manual Verification:

- Przegląd przypadków ze wskazaniem cytatów potwierdza, że etykiety wynikają ze źródeł i że scenariusz zmiany naprawdę zmienia stan wejścia.

**Implementation Note**: Po spełnieniu kryteriów automatycznych operator potwierdza weryfikację ręczną przed zamknięciem fazy.

---

## Phase 2: Pilotaż dev i zamrożenie protokołu

### Overview

Zmierzyć małą reprezentatywną próbę, dobrać ustawienia na dev oraz ustalić warunki pełnego przebiegu.

### Changes Required:

#### 1. Pilotaż i kalibracja

**File**: `backend/app/evals/answer_cache_runner.py`, `backend/app/evals/answer_cache_protocol.py`, `backend/tests/test_answer_cache_protocol.py`

**Intent**: Oszacować koszt i jakość pomiaru oraz dobrać próg podobieństwa bez dostępu do wyników testu.

**Contract**: Przed pilotażem CLI pokazuje plan żądań i ograniczenie użycia. Pilotaż uruchamia małą, z góry wybraną podpróbkę dev obejmującą każdą kategorię. Raportuje faktyczne użycie modelu, sędziego i embeddingów, czas i niekompletne metadane. Na pozostałym dev zastosować ustaloną przed odczytem wyników siatkę progów. Wybrać próg, który pozwala na najwięcej bezpiecznych trafień przy zerze potwierdzonych błędnych trafień i braku niejasnych trafień. Przy remisie wybrać najwyższy próg. Jeśli żaden próg nie spełnia warunku z dodatnią liczbą trafień semantycznych, utrzymać w teście trzecie ramię z wyłączonymi trafieniami przybliżonymi i odnotować brak podstaw do rekomendacji. Etykieta dopuszczalności służy wyłącznie do kalibracji oraz ewaluacji, a ścieżka cache jej nie odczytuje.

#### 2. Kontrola odtwarzalności i kosztu

**File**: `backend/app/evals/answer_cache_protocol.py`, `backend/app/evals/answer_cache_runner.py`

**Intent**: Przypiąć ustalenia do konkretnej wersji danych i nie dopuścić do zmiany kryteriów w trakcie testu.

**Contract**: Artefakt protokołu zawiera hash danych oraz podziału, wersje źródeł i indeksów, konfiguracje retrieval i modeli wraz z promptami, ustawienia wszystkich ramion, wybrany próg lub stan wyłączenia, kolejność przebiegów, kryteria decyzji oraz estymację i zaakceptowany limit kosztu lub limit użycia dający równoważne ograniczenie. Estymacja uwzględnia rozgrzanie cache, pełny zakres trzech ramion i koszt ewaluacji. Stawki mają datę i źródło, a brak stawek jest jawny. Przed każdym płatnym żądaniem kontrolować pozostały budżet według górnego limitu dla żądania. Jeżeli nie da się wiarygodnie wyznaczyć limitu, wymagać jawnego ograniczenia wywołań i tokenów przed startem. Wznowienie okresowo zapisuje artefakty, weryfikuje ten sam protokół i odtwarza stan cache lub zaczyna od początku przerwanego scenariusza, wykazując dodatkowe użycie.

### Success Criteria:

#### Automated Verification:

- Pilotaż dev zapisuje kompletność pomiaru i oszacowanie nakładu pełnego przebiegu.
- Kalibracja odtwarza wybór progu z artefaktów dev i nie czyta wyników test.
- Testy protokołu wykrywają zmianę konfiguracji, ograniczają budżet i sprawdzają wznawianie.
- Ruff, formatowanie, mypy i testy backendu przechodzą.

#### Manual Verification:

- Operator ocenia warunki pilotażu i zatwierdza limit użycia dla pełnego przebiegu.

**Implementation Note**: Po spełnieniu kryteriów automatycznych operator potwierdza weryfikację ręczną przed zamknięciem fazy.

---

## Phase 3: Pełny test, przegląd dowodów i raport

### Overview

Uruchomić zamrożony protokół na teście, sprawdzić decyzje cache i dostarczyć rekomendację zależną od jakości i opłacalności.

### Changes Required:

#### 1. Ocena dopasowania i dowodów

**File**: `backend/app/evals/answer_cache_report.py`, `backend/tests/test_answer_cache_report.py`, `context/changes/answer-cache-experiment/evidence-review.md`

**Intent**: Sprawdzić wynik każdego ramienia względem pytania w danym scenariuszu. Wykryć błędne trafienia nawet wtedy, gdy świeży RAG także się pomylił.

**Contract**: Oceniać poprawność względem oznaczonych faktów i aktualnych źródeł, wsparcie cytatów i zachowanie w przypadkach odmowy. Wspólna ocena porównuje sparowane odpowiedzi na te same żądania, a sędzia nie widzi ramienia ani poprzedniej oceny. Agent sprawdza przypadki względem dowodów i zapisuje uzasadnienia. Operator sprawdza błędne i sporne trafienia oraz ślepą próbkę z zamrożonym ziarnem i ukrytym ramieniem. Odpowiedź użyta w niewłaściwym kontekście lub po zmianie wersji jest błędnym trafieniem niezależnie od zgodności tekstu z odpowiedzią referencyjną. Błąd krytycznego inwariantu izolacji wyklucza dany wariant. Przypadek bez rozstrzygnięcia pozostaje osobną kategorią i wstrzymuje pozytywną rekomendację danego wariantu.

#### 2. Raport i próg opłacalności

**File**: `backend/app/evals/answer_cache_report.py`, `context/changes/answer-cache-experiment/eval-report.md`

**Intent**: Pokazać, przy jakim ruchu cache może uzasadnić koszt i kiedy bezpieczniejszy jest wariant bez cache.

**Contract**: Dla każdego ramienia podać liczebności, trafienia na wszystkie żądania, błędne ponowne użycia na trafienia i na niezgodne przypadki, fallbacki i ich powody, jakość sparowaną z bazą, p50/p95 ogółem i według ścieżki oraz koszty, w tym koszt rozgrzania i sędziego. Pokazać pary poprawa/regresja i niepełne obserwacje. Przy mianowniku zero pokazać brak obserwacji. Uwzględnić niepewność oszacowania i kategorie przypadków. Trafienie niedopasowane do nowego pytania, nieważny cytat albo naruszenie kontekstu blokuje rekomendację cache semantycznego po potwierdzeniu. Wariant dokładny kwalifikuje się do rozważenia po zerze potwierdzonych błędnych trafień, zachowaniu inwariantów, braku nierozstrzygniętych trafień i wykazaniu korzyści. Przy braku wystarczających dowodów domyślną rekomendacją jest zachowanie RAG bez cache.

**Contract modelu opłacalności**: We wspólnym rozkładzie żądań oszacować trafienia osobno dla dokładnych powtórzeń i parafraz. Pokazać średni koszt i średni czas dla różnych udziałów powtórzeń przy założonej mieszance tych klas, a dla zaobserwowanego przebiegu podać również p50/p95. Próg jest najmniejszym udziałem powtórzeń, przy którym oczekiwany koszt lub czas wariantu spada poniżej bazy. Ująć narzut nietrafień i rozgrzania; wskazać osobny próg dla czasu i kosztu albo brak progu w badanym zakresie. Niepewność modelu i syntetyczny charakter rozkładu mają być widoczne w raporcie.

### Success Criteria:

#### Automated Verification:

- Raport weryfikuje kompletność sparowanych wyników, hash protokołu i przestrzeganie limitu.
- Testy raportu sprawdzają mianowniki, przypadki błędnego użycia, brak danych oraz obliczenie progu opłacalności.
- Pełny przebieg test zapisuje trzy ramiona, kompletność pomiarów i wyniki z rozbiciem na scenariusze.
- Ruff, formatowanie, mypy i testy backendu przechodzą.

#### Manual Verification:

- Operator kończy niezależny przegląd dowodów i sprawdza, czy rekomendacja wynika z jakości, bezpieczeństwa i kosztu.

**Implementation Note**: Po spełnieniu kryteriów automatycznych operator potwierdza weryfikację ręczną przed zamknięciem fazy.

## Testing Strategy

- Testy jednostkowe obejmują podział i dowody w zbiorze, politykę trafień i odmów, unieważnienie, niepewność, integralność protokołu i rachunek opłacalności.
- Test integracyjny CLI odtwarza tę samą sekwencję we wszystkich trybach ze stubami, a pilotaż sprawdza realny graf i metadane kosztów. Dla źródła i indeksu wykazać różne wersje użyte przez graf oraz poprawne nietrafienia obu wariantów cache.
- Operator czyta dowody względem pytania, w tym dla parafrazy i trudnej pary, zatwierdza limit po pilotażu i sprawdza próbkę wyników po teście.
- W `backend/` wykonać `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy .` oraz `uv run pytest`. Smoke wykonać przez `uv run python -m app.evals.answer_cache_runner` zgodnie z pomocą CLI.

## Performance Considerations

Pilotaż mierzy pełny koszt zapytań i wpływ embeddingu. Sekwencje zachowują kolejność wewnątrz scenariusza. Przebiegi dzielą konfigurację i poziom współbieżności, a raport oddziela próbę od modelu opłacalności dla hipotetycznego ruchu.

## References

- `context/changes/answer-cache-experiment/research.md`
- `context/foundation/roadmap.md`, S-14
- `context/archive/2026-11-25-abstention-evaluation/eval-report.md`
- `context/changes/reranking-experiment/eval-report.md`
- `backend/app/evals/snapshot_scope.py:24`, `backend/app/evals/reranking_answers.py:31`, `backend/app/evals/judge.py:131`

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles.

### Phase 1: Dane i porównanie trzech wariantów

#### Automated

- [x] 1.1 Walidator zbioru wykrywa przeciek dev/test, brak dowodu i niespójny manifest. — 76a7c44
- [x] 1.2 Testy trybów CLI potwierdzają izolację, fallback, wykluczenie odmów i poprawne zachowanie po zmianie źródła i indeksu. — 76a7c44
- [x] 1.3 Smoke ze stubami wykonuje te same żądania we wszystkich trzech trybach i zapisuje kompletne artefakty. — 76a7c44
- [x] 1.4 Ruff, formatowanie, mypy i testy backendu przechodzą. — 76a7c44

#### Manual

- [x] 1.5 Przegląd przypadków ze wskazaniem cytatów potwierdza, że etykiety wynikają ze źródeł i że scenariusz zmiany naprawdę zmienia stan wejścia. — 76a7c44

### Phase 2: Pilotaż dev i zamrożenie protokołu

#### Automated

- [x] 2.1 Pilotaż dev zapisuje kompletność pomiaru i oszacowanie nakładu pełnego przebiegu. — a8c5307
- [x] 2.2 Kalibracja odtwarza wybór progu z artefaktów dev i nie czyta wyników test. — a8c5307
- [x] 2.3 Testy protokołu wykrywają zmianę konfiguracji, ograniczają budżet i sprawdzają wznawianie. — a8c5307
- [x] 2.4 Ruff, formatowanie, mypy i testy backendu przechodzą. — a8c5307

#### Manual

- [x] 2.5 Operator ocenia warunki pilotażu i zatwierdza limit użycia dla pełnego przebiegu. — a8c5307

### Phase 3: Pełny test, przegląd dowodów i raport

#### Automated

- [x] 3.1 Raport weryfikuje kompletność sparowanych wyników, hash protokołu i przestrzeganie limitu. — 18b03ed
- [x] 3.2 Testy raportu sprawdzają mianowniki, przypadki błędnego użycia, brak danych oraz obliczenie progu opłacalności. — 18b03ed
- [x] 3.3 Pełny przebieg test zapisuje trzy ramiona, kompletność pomiarów i wyniki z rozbiciem na scenariusze. — 18b03ed
- [x] 3.4 Ruff, formatowanie, mypy i testy backendu przechodzą. — 18b03ed

#### Manual

- [x] 3.5 Operator kończy niezależny przegląd dowodów i sprawdza, czy rekomendacja wynika z jakości, bezpieczeństwa i kosztu. — 18b03ed
