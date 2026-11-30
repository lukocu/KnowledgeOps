# Eksperyment z rerankingiem — plan implementacji S-13

## Overview

Sprawdzamy, czy Cohere Rerank 4 Fast poprawia wybór ośmiu fragmentów dla odpowiedzi na pytania TechQA. Porównamy trafność wyszukiwania, wsparcie cytatów, odmowy, opóźnienie i koszt. Raport uzasadni decyzję o ewentualnym wdrożeniu w osobnej zmianie.

## Current State Analysis

Aplikacja używa wyszukiwania hybrydowego na `sections-v1` i przekazuje do grafu maksymalnie osiem fragmentów. S-04 daje zestaw wyszukiwania (175 pytań dev po wyłączeniu dwóch rekordów `invalid`, 413 test), a S-06 zestaw odpowiedzi (47 dev, 114 test po odfiltrowaniu odpowiednio 13 i 26 rekordów `ambiguous` przez istniejący loader). Na pełnej migawce S-04 hybryda miała 271 trafień `recall_chunks@8` i 310 przy `@20` na 413 pytaniach. To wcześniejszy pomiar potencjału puli. Nowy eksperyment obliczy obie wartości na swoich danych. S-12 pokazał wahania miar cytatów między przebiegami i zostawił `sections-v1` jako domyślny zestaw.

## Desired End State

Operator może uruchomić sparowane porównanie na zamrożonych zbiorach, odtworzyć jego konfigurację i przejść od tabel raportu do wyników dla konkretnego pytania. Raport kończy się jedną z rekomendacji: rozważyć wdrożenie, utrzymać hybrydę albo uzupełnić pomiar, jeśli dane są niepełne.

### Key Discoveries:

- `backend/app/retrieval.py:224` i `:500` oddzielają głębokość obu gałęzi (100) od długości listy po RRF. Zachowujemy `rrf_k=60` i dokładne wyszukiwanie wektorowe.
- `backend/app/evals/retrieval_metrics.py:70` wiąże trafienie fragmentu z dokumentem oznaczonym w TechQA. To przybliżenie trafności, a obecność rzeczywistego dowodu oceni przegląd.
- `backend/app/evals/runner.py:282` mierzy graf odpowiedzi bez sędziego, a `:566` buduje konfigurację przebiegu. Ten pomiar służy jako przybliżenie czasu odpowiedzi użytkownika.
- AI Devs 4, `4th-devs/02_02_hybrid_rag/src/db/search.js:112`, oddziela listy kandydatów od limitu końcowego, realizuje fuzję w JS i nie ma osobnego modelu. U nas eksperyment rozszerza tylko listę wyjściową istniejącego wyszukiwania do 20 i dodaje osobny reranker.

## What We're NOT Doing

- Zmiana ustawień domyślnych, wdrożenie Cohere, modyfikacja UI lub API i zmiana ścieżki audytu są poza S-13.
- Eksperyment obejmuje jedną głębokość puli, jeden model rerankera i dotychczasowy chunking. Cache odpowiedzi należy do S-14.

## Implementation Approach

- **Ranking.** Dla pytania pobierz do 20 fragmentów hybrydą z tego samego pełnego korpusu. Porównaj prefiks RRF z ośmioma najwyżej ocenionymi fragmentami Cohere. Remisy Cohere zachowują pierwotną kolejność RRF. Każdy zwrócony indeks mapuje się na oryginalny fragment, którego treść oraz identyfikatory pozostają podstawą cytatu. Mierz sparowane zyski i straty, `recall_chunks@8` jako miarę główną, dodatkowo `recall_docs@8`, MRR dokumentów i zasięg puli przy `@20`.
- **Odpowiedzi.** Na każdym splicie S-06 uruchom dwa przebiegi każdego wariantu z tymi samymi pytaniami, modelami, promptami i limitem ośmiu fragmentów. Zmieniaj kolejność ramion między powtórzeniami. Raportuj osobno poprawne odmowy, błędne odmowy, wsparcie tez i zgodność z odpowiedzią wzorcową tam, gdzie jest dostępna. Zapisz liczniki i mianowniki oddzielnie dla powtórzeń.
- **Przegląd dowodów.** Przy zmianie odmowy, wsparcia lub treści zmieniającej ocenę odpowiedzi najpierw oceń parę bez etykiety wariantu i ze źródłami faktycznie przekazanymi do grafu. Potem odnotuj, czy wystarczający dowód był w top 8, tylko na dalszej pozycji w puli 20, czy nie znaleziono go w puli. Uwzględnij niepewną etykietę i inne trafne źródło. Potwierdzona regresja to ten sam przypadek, w którym oba powtórzenia wskazują pogorszenie tej samej miary (cytaty, błędna lub utracona poprawna odmowa), a przegląd potwierdza zmianę względem bazowej hybrydy. Raportuj też pogorszenia pojawiające się raz.
- **Reguła rekomendacji.** Na teście wymagana jest pełna para wyników, wzrost `recall_chunks@8` o co najmniej 0,02 (co najmniej 9 dodatkowych trafień netto przy 413 pytaniach), brak potwierdzonej regresji cytatów i odmów oraz p95 grafu z rerankingiem < 10 s w każdym z dwóch przebiegów testowych S-06. Koszt na pytanie raportuj obok wyniku. Niespełniony warunek przy kompletnych danych daje rekomendację utrzymania hybrydy. Brak danych potrzebnych do oceny warunku daje wynik nierozstrzygnięty.

## Critical Implementation Details

Limit próbny Cohere wynosi 1000 wywołań API miesięcznie i 10 żądań Rerank na minutę według dokumentacji. Budżet podstawowy to 175 + 413 wywołań S-04 i 2 × (47 + 114) wywołań S-06, łącznie 910. Przed uruchomieniem operator sprawdza pulę konta i podaje dostępny limit, a runner rejestruje każdą próbę, w tym rozgrzewkę i ponowienia. Po wyczerpaniu dostępnego limitu wznawia się po odnowieniu puli. Żądania wykorzystują klucz Trial i wyłącznie publiczne dane z datasetów.

Ograniczanie tempa odbywa się przed startem pomiaru pojedynczego pytania. Czas realnego wywołania Cohere wchodzi do czasu grafu. Wznowienie biegu wykorzystuje wyniki ukończonych pytań z tej samej konfiguracji, a każde planowe powtórzenie S-06 wykonuje własne wywołania. Błąd Cohere lub fallback BM25 ma jawny status i może uniemożliwić rozstrzygnięcie.

## Phase 1: Adapter i pomiar rankingu

### Overview

Dodaj ścieżkę CLI dla operatora i zapis sparowanych wyników wyszukiwania.

### Changes Required:

#### 1. Adapter Cohere

**File**: `backend/app/evals/rerank.py`, `backend/tests/evals/test_rerank.py`

**Intent**: Nadaj kolejność istniejącym fragmentom pojedynczym wywołaniem Cohere.

**Contract**: Istniejący klient `httpx`, `POST /v2/rerank`, model `rerank-v4.0-fast`, pytanie i oryginalna treść fragmentów, pełna punktacja puli. Jawny limit czasu i zasady ponowień przy błędach przejściowych w ramach budżetu. Waliduj unikalne indeksy, kompletność, zakres i skończoność punktów. Pusta pula omija wywołanie. Klucz odczytywany wyłącznie ze środowiska procesu operatora.

#### 2. Sparowany runner

**File**: `backend/app/cli.py`, `backend/app/evals/reranking_runner.py`, `backend/app/evals/retrieval_metrics.py` (ponowne użycie)

**Intent**: Odizoluj wpływ kolejności od wyszukiwania i umożliw przegląd wyników dla jednego pytania.

**Contract**: `eval-reranking retrieval` z domyślnym dev i testem za bramką fazy 2. Jeden embedding i jedna pula na pytanie. Zapis pod `data/evals/reranking/` zawiera kolejność i punkty obu wariantów, statusy, czasy etapów, metryki i ślad konfiguracji. Zużycie limitu jest wspólne dla przebiegów wskazanych przez operatora. Wywołanie sieciowe następuje po zwolnieniu połączenia z bazą.

### Success Criteria:

#### Automated Verification:

- Test adaptera sprawdza 20 → 8, krótką i pustą pulę, remis, wadliwą odpowiedź dostawcy oraz rozliczenie błędnej próby.
- Test runnera potwierdza jedną pulę na pytanie, odtwarzalne wznowienie i sparowane wyniki bez prawdziwych wywołań Cohere.

#### Manual Verification:

- Operator sprawdza wolny limit Trial i na próbce dev weryfikuje mapowanie pozycji Cohere na oryginalne identyfikatory fragmentów.

## Phase 2: Ewaluacja odpowiedzi na dev i zamrożenie protokołu

### Overview

Zmierz wpływ na odpowiedzi na dev i przygotuj odtwarzalny protokół testu.

### Changes Required:

#### 1. Wejście do grafu w trybie eksperymentu

**File**: `backend/app/answering/graph.py`, `backend/app/answering/nodes.py`, `backend/app/evals/runner.py`, `backend/app/cli.py`

**Intent**: Przetestuj oba warianty w tym samym grafie łącznie z realnym czasem rerankingu.

**Contract**: Opcjonalne wstrzyknięcie strategii tylko przez `eval-reranking answers`, bazowa hybryda z k=8, kandydat z pulą 20 i k=8. Bez dodatkowego modelu w zwykłym wywołaniu grafu. Zapis kolejności, ID i materiału widzianego przez graf, odmów, ocen sędziego, użycia tokenów, błędów i czasu. Tryb pomiarowy uruchamia pytania sekwencyjnie i uwzględnia rozgrzewkę oddzielnie od pomiaru.

#### 2. Protokół i bramka testu

**File**: `backend/app/evals/reranking_runner.py`, `backend/evals/reranking/protocol.json`, `context/changes/reranking-experiment/runbook.md`

**Intent**: Utrwal regułę i warunki jeszcze przed odczytem nowych wyników testowych.

**Contract**: Zamrożenie po pełnym S-04 dev i dwóch powtórzeniach S-06 dev dla obu ramion. Protokół identyfikuje zestawy i ich hashe, rewizję korpusu, stan fragmentów, konfigurację indeksu i embeddingów, kod, wersje promptów i modeli, pulę, ustawienia czasowe, zasady limitu, pliki dev oraz regułę oceny. Oba polecenia testowe walidują zgodność przed pierwszym wywołaniem; wznowienie nie pozwala zmienić konfiguracji ani powtórzenia.

### Success Criteria:

#### Automated Verification:

- Testy grafu i CLI sprawdzają odrębność ewaluacji, pomiar z rerankingiem i blokadę obu ścieżek testowych bez zgodnego protokołu.
- Artefakty dev obejmują komplet S-04 i dwa pełne powtórzenia S-06 dla każdego ramienia, a protokół wiąże je z konfiguracją przyszłego testu.

#### Manual Verification:

- Operator na dev sprawdza przypadek zmienionej odmowy lub, jeśli brak takiego przypadku, przechodzi procedurę na kontrolowanej parze i weryfikuje rejestrowanie opóźnień oraz kosztu.

## Phase 3: Test i raport z rekomendacją

### Overview

Wykonaj zamrożony test i udokumentuj korzyść, ograniczenia oraz koszt.

### Changes Required:

#### 1. Weryfikacja i raport

**File**: `backend/app/evals/reranking_report.py`, `context/changes/reranking-experiment/eval-report.md`

**Intent**: Pozwól operatorowi ocenić, czy zmiana wyników uzasadnia koszt i opóźnienie.

**Contract**: Jeden przebieg S-04 test oraz dwa powtórzenia obu ramion S-06 test. Raport obejmuje liczebność, sparowane trafienia, wyniki odpowiedzi i przegląd dowodów, p50/p95 rerankingu oraz grafu, błędy i liczbę prób, jednostki Cohere, koszt Trial i osobno koszt generowania oraz sędziego. Scenariusz płatnego Cohere podaj według aktualnego publicznego cennika z datą i jednostką, a gdy cena jest niedostępna, oznacz ją jako nieustaloną. Wynik próbnika nie gwarantuje opóźnienia płatnego API ani opóźnienia UI. Wniosek wynika z zamrożonej reguły, bez dostrajania na teście.

### Success Criteria:

#### Automated Verification:

- Test raportu odtwarza próg 9 trafień netto na 413 pytaniach i sprawdza werdykty dla braku danych, potwierdzonej regresji oraz p95 równego 10 s.
- Kontrole backendu przechodzą: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy .`, `uv run pytest`.

#### Manual Verification:

- Operator sprawdza kompletny raport i przegląd zmienionych odpowiedzi, potwierdza zakres danych i zatwierdza rekomendację.

## Testing Strategy

### Unit Tests:

- Podstawienie klienta HTTP i deterministycznych rankingów pokrywa mapowanie, telemetrię prób, obsługę błędów, porównanie sparowane i granice reguły.

### Integration Tests:

- Podstawienie rankingu i modeli sprawdza oba wejścia CLI, bramkę testu, źródła w grafie i zgodność śladu konfiguracji bez zużycia klucza Trial.

### Manual Testing Steps:

1. Sprawdź stan migawki, dostępny limit i próbkę mapowania kandydatów.
2. Na dev porównaj odmowę oraz fragmenty widziane przez graf przed zamrożeniem.
3. Na teście przejrzyj sparowane przypadki, powtarzalność pogorszeń oraz wynik reguły.

## Performance Considerations

Przy limicie 10 żądań na minutę same 910 wywołań Cohere zajmie rząd 91 minut w jednym oknie pomiarowym, przed uwzględnieniem czasu grafu, sędziego i przerw. Czas ścienny biegu raportuj oddzielnie od latencji pytania. Rejestruj rozgrzewkę, błędy, ponowienia i fallbacki. Zapis raportu i logów ogranicz do danych ewaluacyjnych i metadanych bez kluczy.

## Migration Notes

Eksperyment korzysta z istniejącego schematu i pełnej migawki TechQA. Lokalne artefakty pomiaru trafiają pod `data/evals/reranking/`. W repozytorium pozostają protokół, runbook i raport wynikowy.

## References

- [S-13 w roadmapie](../../foundation/roadmap.md#s-13-eksperyment--reranking)
- [Raport S-04](../../archive/2026-11-27-retrieval-comparison/eval-report.md) i [raport S-12](../../archive/2026-11-29-chunking-experiment/eval-report.md)
- `backend/evals/retrieval-dataset.json`, `backend/evals/abstention-dataset.json`
- [Cohere Rerank API](https://docs.cohere.com/v2/reference/rerank), [limity Trial](https://docs.cohere.com/docs/rate-limits), [cennik](https://cohere.com/pricing)

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles.

### Phase 1: Adapter i pomiar rankingu

#### Automated

- [x] 1.1 Test adaptera sprawdza 20 → 8, krótką i pustą pulę, remis, wadliwą odpowiedź dostawcy oraz rozliczenie błędnej próby. — cd8b2cc
- [x] 1.2 Test runnera potwierdza jedną pulę na pytanie, odtwarzalne wznowienie i sparowane wyniki bez prawdziwych wywołań Cohere. — cd8b2cc

#### Manual

- [x] 1.3 Operator sprawdza wolny limit Trial i na próbce dev weryfikuje mapowanie pozycji Cohere na oryginalne identyfikatory fragmentów. — cd8b2cc

### Phase 2: Ewaluacja odpowiedzi na dev i zamrożenie protokołu

#### Automated

- [x] 2.1 Testy grafu i CLI sprawdzają odrębność ewaluacji, pomiar z rerankingiem i blokadę obu ścieżek testowych bez zgodnego protokołu. — da12d32
- [x] 2.2 Artefakty dev obejmują komplet S-04 i dwa pełne powtórzenia S-06 dla każdego ramienia, a protokół wiąże je z konfiguracją przyszłego testu. — da12d32

#### Manual

- [x] 2.3 Operator na dev sprawdza przypadek zmienionej odmowy lub, jeśli brak takiego przypadku, przechodzi procedurę na kontrolowanej parze i weryfikuje rejestrowanie opóźnień oraz kosztu. — da12d32

### Phase 3: Test i raport z rekomendacją

#### Automated

- [x] 3.1 Test raportu odtwarza próg 9 trafień netto na 413 pytaniach i sprawdza werdykty dla braku danych, potwierdzonej regresji oraz p95 równego 10 s. — f5cd44d
- [x] 3.2 Kontrole backendu przechodzą: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy .`, `uv run pytest`. — f5cd44d

#### Manual

- [x] 3.3 Operator sprawdza kompletny raport i przegląd zmienionych odpowiedzi, potwierdza zakres danych i zatwierdza rekomendację. — f5cd44d
