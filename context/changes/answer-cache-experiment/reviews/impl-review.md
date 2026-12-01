<!-- IMPL-REVIEW-REPORT -->

# Implementation Review: Answer Cache Experiment Implementation Plan

- **Plan**: context/changes/answer-cache-experiment/plan.md
- **Scope**: Full plan
- **Reviewed phases**: 1, 2, 3
- **Date**: 2026-12-01
- **Verdict**: NEEDS ATTENTION
- **Findings**: 0 critical, 7 warnings, 3 observations

## Verdicts

| Dimension           | Verdict |
| ------------------- | ------- |
| Plan Adherence      | WARNING |
| Scope Discipline    | PASS    |
| Safety & Quality    | WARNING |
| Architecture        | PASS    |
| Pattern Consistency | PASS    |
| Success Criteria    | PASS    |

## Success criteria

- `ruff check`, `ruff format --check`, `mypy`: bez błędów.
- `pytest`: 1028 passed, 1 skipped, 3 deselected.
- `answer_cache_report verify` dla `test-1`: hash, manifest, plan, konfiguracja i hash przebiegu zgodne; 0 problemów kompletności, limitów i pomiaru; 0 trafień z naruszeniem inwariantów.
- `validate`: 16 scenariuszy, 92 żądania (bez porównania z lokalnymi danymi TechQA). `smoke` na stubach: bez problemów kompletności i izolacji.
- Pozycje Manual (1.5, 2.5, 3.5) są odhaczone po potwierdzeniu operatora.

Po poprawkach F3 i F4: ruff, formatowanie i mypy bez błędów; `pytest` 1028 passed, 1 skipped, 3 deselected; `verify` dla `test-1` bez problemów. Po celowym wyłączeniu blokady nadpisywania `test_cli_review_flow` nie przeszedł.

Po poprawkach F1, F2 i F5-F10: ruff, formatowanie i mypy bez błędów; `pytest` 1042 passed, 1 skipped, 3 deselected; `validate` i `smoke` bez problemów. Celowe wyłączenie na kopii kodu każdego z zabezpieczeń F1, F2, F5, F6, F7, F8 (zapas i pomiar) oraz F9 wywracało co najmniej jeden test. Poprawek F10 i obsługi bazy z F9 tym sposobem nie sprawdzano.

Poprawki zmieniają pliki objęte hashem, więc zaczynają protokół w wersji 2. `run` i `--resume` odrzucają stary protokół; kolejny pomiar wymaga nowego pilotażu, zbierania i zamrożenia. Kod zgodny z hashami `test-1` jest w commicie `77775ed`. `verify` dla `test-1` na nowym kodzie: 0 problemów, 2 uwagi (kryteria raportu niezamrożone, różnica kodu).

Pomiar heurystyki ograniczeń (offline, `collect-1`, bez wywołań usług): z filtrem i bez niego żaden próg nie spełnia warunku. Przy 0.70 jest z filtrem 8 bezpiecznych i 7 błędnych trafień, bez filtra 15 bezpiecznych, 10 błędnych i 8 niejasnych. Przy 0.88 z filtrem jest 5 bezpiecznych i 6 błędnych, bez filtra 5 bezpiecznych, 13 błędnych i 0 niejasnych. Filtr traci część bezpiecznych parafraz i usuwa część błędnych trafień; to nie on wyłączył ramię semantic.

## Uwagi o zakresie przeglądu

- Pliki objęte hashem zamrożonego protokołu: `answer_cache.py`, `answer_cache_corpus.py`, `answer_cache_dataset.py`, `answer_cache_protocol.py`, `answer_cache_runner.py` oraz współdzielone `judge.py`, `answering/*`, `retrieval.py`, `embeddings.py`, `techqa/search.py`. Po ich zmianie `run` i `--resume` odrzucą protokół, a raport tylko ostrzeże o różnicy kodu. `answer_cache_report.py` i testy nie są objęte.
- F1-F7 sprawdzono ponownie na kodzie, raporcie lub zapisanych danych (F5: stałe w kodzie raportu). Szczegóły F8-F10 pochodzą od agentów przeglądu i nie były osobno weryfikowane.
- Autor przeglądu brał udział w implementacji i w ocenie dowodów, więc przegląd nie jest w pełni niezależny. Dwaj agenci przeglądu dostali świeży kontekst.

## Findings

### F1 — Limit użycia liczony dla artefaktu, nie dla protokołu

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/answer_cache_runner.py:1026-1052
- **Detail**: `run` bez `--resume` odmawia tylko wtedy, gdy istnieje ten sam plik wyjściowy. Z innym `--run-id` lub katalogiem zaczyna od `Spend()` i pełnego zatwierdzonego limitu. N przebiegów może zużyć N razy zatwierdzony limit, a test można powtarzać do lepszego wyniku. Raport widzi tylko jeden artefakt. W katalogu danych jest jeden artefakt testowy (`test-1.json`).
- **Fix**: W następnej wersji protokołu prowadzić rejestr przebiegów i użycia według `protocol_sha256`, z jawnym obejściem. Do tego czasu przyjąć regułę operatora: ujawniać wszystkie przebiegi. Plik jest objęty zamrożonym protokołem.
  - Strength: Zamyka lukę w kontroli kosztu; `reranking_runner.Quota` ma już wspólny licznik.
  - Tradeoff: Wymaga nowego zamrożenia.
  - Confidence: HIGH — wynika wprost z kodu.
  - Blind spot: Nie sprawdzono zużycia u dostawcy.
- **Decision**: FIXED — rejestr `<protokół>.runs.json` według `protocol_sha256`; kolejny przebieg wymaga `--allow-repeat`, a wcześniejsze przebiegi i ich zużycie trafiają do artefaktu i uwag `verify`. Obejście daje pełny limit; rejestru nie chroni nic przed usunięciem pliku lub skopiowaniem protokołu

### F2 — Pary mogą być oceniane różną miarą

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Plan Adherence
- **Location**: backend/app/evals/answer_cache_report.py:461-470, 663-690
- **Detail**: Plan wymaga wspólnej oceny sparowanych odpowiedzi. `paired_difference` powstaje tylko z różnic ocen automatycznych. Gdy operator zmieni ocenę jednej strony, inna odpowiedź drugiej strony nie trafia do przeglądu. Tak stało się w `test-datapower-hsm-02`: to jedna z dwóch „popraw” exact i część różnicy 85% wobec 75%. Uwaga ręczna to ujawnia, ale tabele pozostają bez zmian. Obecna reguła rekomendacji nie korzysta z par.
- **Fix**: Gdy rozstrzygnięcia pary się różnią, a odpowiedzi nie są identyczne, wymagać przeglądu obu stron albo oznaczać parę jako niepełną.
  - Strength: Porównanie jakości staje się spójne; plik nie jest objęty protokołem.
  - Tradeoff: Zmiana reguły po poznaniu wyniku. Dla `test-1` trzeba ją opisać jako wprowadzoną po teście; nowe oceny nie byłyby ślepe.
  - Confidence: HIGH — przypadek wystąpił w przebiegu.
  - Blind spot: Nie policzono, jak zmieniłyby się tabele.
- **Decision**: FIXED — para po rozstrzygnięciu jest niepełna, gdy różne odpowiedzi mają różne wyniki, a operator ocenił tylko jedną stronę. Reguła powstała po `test-1`. Zapisanego raportu nie wygenerowano ponownie. Próba do osobnego pliku: exact improvement 2→1, incomplete 0→1 (`test-datapower-hsm-02`); semantic regression 1→0, incomplete 0→1 (`test-itcam-refused-01`). Tabele na ramię (w tym 85% i 75% poprawnych) i rekomendacja bez zmian

### F3 — `report` nadpisuje raporty i ręczne uwagi

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/answer_cache_report.py:2360-2373
- **Detail**: Polecenie `report` bez ostrzeżenia nadpisuje `eval-report.md` i `evidence-review.md`, także ręczną sekcję „Uwagi ręczne”. Bez plików ocen zastąpi sprawdzony raport wersją roboczą. Polecenia pakietów odmawiają nadpisania przez `_write_new`.
- **Fix**: Odmawiać nadpisania istniejących plików bez `--force`.
- **Decision**: FIXED — `report` odmawia nadpisania istniejących plików bez `--force`; test pokrywa oba pliki i przypadek jednego istniejącego

### F4 — Nieprawdziwy opis p95

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Adherence
- **Location**: backend/app/evals/answer_cache_report.py:1952; eval-report.md, sekcja „Czas żądania”
- **Detail**: Raport mówi, że przy małych n p95 to w praktyce maksimum. Przy n=20 metoda najbliższej rangi daje drugą największą wartość. Dla exact p95 „all” wynosi 1959 ms, a p95 ścieżki świeżej (n=19, czyli jej maksimum) 3394 ms. Czytelnik może uznać, że najwolniejsze żądanie trwało około 2 s.
- **Fix**: Poprawić zdanie w generatorze i w zapisanym raporcie (edycja punktowa, bez ponownego generowania), opcjonalnie dodać kolumnę z maksimum.
- **Decision**: FIXED — poprawione zdanie w generatorze i punktowo w eval-report.md, bez ponownego generowania

### F5 — Część kryteriów decyzji poza zamrożonym protokołem

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Plan Adherence
- **Location**: backend/app/evals/answer_cache_report.py:59-67, 1478-1484
- **Detail**: Mieszanka 50%, decyzja według wartości punktowej, obcinanie ujemnego narzutu, ziarno i rozmiar próbki oraz kod raportu nie są objęte protokołem. Można je zmienić po wynikach bez błędu spójności. `consider_cache:exact` opiera się na jednym trafieniu; przy 0% dokładnych powtórzeń i w pesymistycznym wariancie 50% progu nie ma. Stałe przyjęto na czacie przed testem, ale kod raportu trafił do repozytorium dopiero po nim. Raport ujawnia, że mieszanki nie ma w protokole.
- **Fix**: W następnym protokole zamrozić te kryteria i hash kodu raportu. Dla `test-1` zachować zastrzeżenie.
  - Strength: Spełnia kontrakt planu bez ingerencji w obecny przebieg.
  - Tradeoff: Obecny wynik nie zyskuje dowodu zamrożenia.
  - Confidence: HIGH — stałych nie ma w protokole.
  - Blind spot: Brak.
- **Decision**: FIXED — kryteria raportu są w module protokołu i trafiają do protokołu w wersji 2; hash `answer_cache_report.py` jest w `code_sha256`. Raport odrzuca inne kryteria niż zamrożone, a dla starszego protokołu ostrzega. Dla `test-1` zastrzeżenie pozostaje

### F6 — Kalibracja przyjmuje przebieg z fallbackiem retrieval

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/answer_cache_runner.py:1133-1193
- **Detail**: `_complete_dev_artifact` nie sprawdza `artifact.problems`. Przy przejściu na BM25 odpowiedzi nie są zapisywane, więc kandydaci znikają z odtworzenia progów. Może to ukryć błędne trafienia i zmienić wybrany próg. To samo dotyczy błędnej rewizji, także w pilotażu. Obecnego wyniku to nie dotyczy: pilotaż i zbieranie mają puste `problems` i żadnego `not_stored:retrieval_fallback`.
- **Fix**: W następnej wersji odrzucać takie problemy przed kalibracją i zamrożeniem. Plik jest objęty protokołem.
  - Strength: Chroni wybór progu przed cichym błędem.
  - Tradeoff: Wymaga nowego zamrożenia.
  - Confidence: HIGH — brak kontroli widać w kodzie.
  - Blind spot: Brak testu odtwarzającego zmianę progu.
- **Decision**: FIXED — kalibracja i zamrożenie odrzucają artefakt dev z niepustym `problems` (fallback retrieval, zła rewizja)

### F7 — Adres API zapisywany w artefaktach bez oczyszczenia

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: backend/app/evals/answer_cache.py:165
- **Detail**: `chat_base_url` trafia surowy do wersji kontekstu w wierszach artefaktu. Adres z danymi logowania lub kluczem w parametrach zostałby zapisany. `effective_config` usuwa je przez `_public_url`, ta ścieżka nie. W `pilot-1`, `collect-1` i `test-1` adres nie ma danych logowania ani parametrów.
- **Fix**: W następnej wersji zapisywać hash adresu. Plik jest objęty protokołem.
- **Decision**: FIXED — wersja kontekstu zapisuje `chat_base_url_sha256` zamiast adresu

### F8 — Niedokładności kontroli budżetu i pomiaru

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Adherence
- **Location**: answer_cache_runner.py:903-911; answer_cache.py:429-433; answer_cache_report.py:1068-1088
- **Detail**: Zapas budżetu przed żądaniem sprawdzany jest tylko dla embeddingów, więc szkic może zostać opłacony, a weryfikacja odrzucona (limity wywołań nadal działają). Częściowe metadane tokenów liczą się jako pełne (w `test-1` brak wywołań bez pomiaru). Embeddingi nie mają ceny, więc próg kosztowy obejmuje tylko model odpowiedzi; raport to ujawnia.
- **Fix**: W następnej wersji sprawdzać zapas w `hold()`, mierzyć każde wywołanie i opisać próg jako „tylko model”.
- **Decision**: FIXED — `hold()` wymaga zapasu na całe żądanie (przebieg zatrzymuje się przed żądaniem); tokeny są zgłaszane tylko, gdy każde wywołanie je podało; raport nazywa próg kosztu progiem tylko modelu odpowiedzi

### F9 — Obsługa awarii

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: answer_cache_runner.py:1065-1127; answer_cache_corpus.py:117-127, 448-450
- **Detail**: Po awarii dostawcy przebieg trwa dalej i zostaje oznaczony jako ukończony, więc nie da się go wznowić. Twarde zabicie procesu lub błąd DROP może zostawić bazę `kops_s14_cache_*`. `pool.open` jest poza `try/finally`. Agent nie znalazł ścieżki, która usuwa lub zapisuje do bazy z `DATABASE_URL`.
- **Fix**: W następnej wersji przerywać bez finalizacji po powtarzających się błędach, przenieść `open` do `try` i podawać nazwę bazy, gdy DROP zawiedzie.
- **Decision**: FIXED — po 3 nieudanych żądaniach z rzędu przebieg zatrzymuje się bez finalizacji, a ich sekwencje przechodzą do porzuconych i można je wznowić; `pool.open` jest w `try`; nieudany DROP podaje nazwę bazy. Twarde zabicie procesu nadal może zostawić bazę

### F10 — Drobne luki protokołu i metody

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Adherence
- **Location**: answer_cache_protocol.py:128-142, 495-497; answer_cache_runner.py:1315-1365; answer_cache.py:216-235
- **Detail**: Hash kodu pomija `evals/runner.py`, `evals/metrics.py` i `embeddings_index.py`. Podgląd przed pilotażem nie pokazuje limitu podanego przez operatora. Heurystyka ograniczeń traktuje zwykłe słowa wielką literą jak nazwy i odrzuca 7 z 16 dozwolonych parafraz kalibracyjnych (kalibracji bez filtra nie odtworzono). Kolejność ramion jest zrównoważona tylko częściowo (5 z 6 permutacji).
- **Fix**: Uwzględnić przy następnej wersji protokołu; przed ponowną kalibracją zmierzyć wpływ heurystyki.
- **Decision**: FIXED częściowo — hash obejmuje `evals/runner.py`, `evals/metrics.py` i `embeddings_index.py`; podgląd pokazuje limity operatora. Heurystyka bez zmian: zmierzono offline na `collect-1` (niżej). Kolejność ramion bez zmian: przy 5 scenariuszach i 3 ramionach pozycji nie da się zrównoważyć, a inna kolejność zerwałaby weryfikację `test-1`
