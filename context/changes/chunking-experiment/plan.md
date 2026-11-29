# S-12: eksperyment ze strategiami chunkingu — plan implementacji

## Overview

Operator buduje pięć wariantów zestawu fragmentów obok siebie na wspólnym podkorpusie TechQA w osobnej bazie eksperymentu:

- `sections-v1`: obecny, punkt odniesienia;
- `chars-v1`: okna znakowe z nakładaniem;
- `separators-v1`: rekurencyjne separatory bez sekcji;
- `context-v1`: `sections-v1` z kontekstem dopisanym przez LLM;
- `topics-v1`: granice tematów wyznaczone przez LLM.

Zwycięzcę wybiera się na dev. Osobna, zamrożona decyzja S-12 pozwala potem na jeden przebieg testowy zwycięzcy i punktu odniesienia. Raport porównuje recall, jakość cytatów, tokeny i koszt i zapisuje decyzję o strategii domyślnej z uzasadnieniem. Przełączenie produkcji na zwycięzcę to osobna zmiana.

## Current State Analysis

Pełne ustalenia są w `context/changes/chunking-experiment/research.md`. Najważniejsze dla planu:

- **Schemat i wyszukiwanie obsługują wiele zestawów, import nie.**
  - `chunk_sets`, `chunks` i `chunk_embeddings` mają `chunk_set_id`, a BM25, FTS i wektory filtrują po nim.
  - `import_snapshot` usuwa jednak wszystkie zestawy, dokumenty i wiersz migawki (`backend/app/techqa/importer.py:324-339`).
  - Import wymaga pełnego korpusu, dokładnie `expected_documents=28481` (`importer.py:290-294`). Importu podzbioru nie ma.
- **Wariantu nie da się wybrać.** Każde wywołanie tworzy `ChunkerConfig()` z wartościami domyślnymi (`backend/app/cli.py:231,253,300,460,829`; `backend/app/settings.py:76-86`). `eval-retrieval` i `eval-abstention` biorą zestaw tylko z `CHUNK_SET_ID` (`cli.py:939`, `backend/app/evals/runner.py:493`).
- **Bramka testowa.**
  - Decyzja S-04 to pole `decision` w `backend/evals/retrieval-dataset.json` (model `RetrievalDecision`, `backend/app/evals/retrieval_dataset.py:132-142`). Ma `primary_metric` ustalone na `recall_chunks@8` i jeden `config_sha256`.
  - `assert_test_run_allowed` odrzuca przebieg testowy, jeśli jego hash się różni (`backend/app/evals/retrieval_runner.py:170-185`).
  - `retrieval_dataset_sha256` pomija pole `decision` (`retrieval_dataset.py:821-834`).
- **Indeksy na `text`.**
  - `tsv` to kolumna generowana z `text` (`backend/migrations/0001_techqa_schema.sql:49`).
  - Jedyny indeks ParadeDB obejmuje `(id, chunk_set_id, text::pdb.simple(...))` (`0001:60-64`).
  - Zapytania BM25 i FTS dopasowują `text` i `tsv` (`backend/app/techqa/search.py:15-39`, `backend/app/retrieval.py:97-121`).
- **Embeddingi.**
  - Embedowany jest `chunks.text` (`backend/app/embeddings_index.py:89`).
  - Wektory są ponownie używane, a ich ważność sprawdzana po `text_sha256` (`embeddings_index.py:34-42,57-83`). Złączenie wektorów wymaga `c.text_sha256 = e.text_sha256` (`retrieval.py:135-150`).
- **Cytaty.** Prompt odpowiedzi widzi tylko `chunk.text` (`backend/app/answering/nodes.py:482-530`), a `quote_check` szuka cytatu w `chunk.text` (`nodes.py:122-155`).
- **Artefakt przebiegu** zapisuje dla każdego pytania tylko uszeregowane `chunk_ids` i `doc_ids`, bez długości (`backend/app/evals/retrieval_metrics.py:14-33`).
- **Tokeny.** Są liczone na pytanie w `EvalItemExecution.usage` (`backend/app/evals/metrics.py:61-88`), ale bez sumy w `RunSummary`. Kosztu w walucie nie liczy nic.
- **Model LLM** to `ChatOpenAI` z `max_retries=0` (`backend/app/answering/model.py:26-60`). Współbieżność to `asyncio.Semaphore` z `gather` (np. `runner.py:602-608`). Wersja promptu to 12 znaków SHA-256 pliku (`backend/app/answering/prompts/__init__.py:31`).
- **Migracje** to numerowane pliki `NNNN_*.sql`; edycja zastosowanego pliku jest odrzucana (`backend/app/migrations.py:28`). Ostatnia to 0007.

## Desired End State

- `import-techqa --chunker <wariant> [--subset <plik>]` buduje jeden zestaw fragmentów i nie usuwa pozostałych zestawów tej migawki.
- `sections-v1` ma ten sam `config_sha256` i `state_sha256` co dziś.
- Podkorpus jest zamrożony w `backend/evals/chunking/subset.json`. Ma własny `snapshot_id` z powiązaniem do pełnej migawki.
- W bazie eksperymentu istnieje pięć zestawów fragmentów z pełnym pokryciem embeddingami.
- `eval-retrieval` i `eval-abstention` przyjmują `--chunk-set`.
- `eval-retrieval --split test --decision backend/evals/chunking/decision.json` przepuszcza tylko hash zwycięzcy i punktu odniesienia.
- `eval-report-chunking` daje tabelę porównawczą z liczebnością próby. Kolumny:
  - `recall_docs@8` i `recall_chunks@8`;
  - recall przy budżecie 12 000 znaków;
  - `citation_support_claim_rate`;
  - tokeny i koszt na pytanie;
  - jednorazowy koszt budowy wariantu;
  - czas embeddingów.
- `context/changes/chunking-experiment/eval-report.md` zawiera wyniki i decyzję z uzasadnieniem. Roadmapa S-12 ma wynik.

Weryfikacja: każdy wariant da się odbudować z `config_sha256` i pamięci podręcznej LLM z tym samym `state_sha256`. Ponowny przebieg dev daje identyczną część deterministyczną (`eval-compare-retrieval`).

### Key Discoveries:

- Decyzja jest polem w pliku zestawu i nie wchodzi do jego hasha (`retrieval_dataset.py:821-834`). Osobny plik decyzji S-12 nie zmienia więc `dataset_sha256`.
- `retrieval_dataset_sha256` i `config_sha256` przebiegu obejmują `snapshot_id` i `chunk_set_id` (`backend/app/evals/retrieval_artifact.py:32-57`). Inny podkorpus albo wariant daje automatycznie inny hash.
- Wektor jest ponownie używany po `text_sha256` dla wszystkich zestawów. Wariant, który embeduje kontekst z tekstem, potrzebuje innego hasha niż hash samego tekstu (`embeddings_index.py:57-83`). Inaczej dostałby po cichu wektory bez kontekstu.
- Wzorzec testowy mini-migawki z innym manifestem już istnieje (`backend/tests/techqa/helpers.py:53`, `build_snapshot`). Test `test_import_of_other_snapshot_leaves_first_untouched` jest w `backend/tests/techqa/test_importer.py:225`.

## What We're NOT Doing

- Nie przełączamy produkcji na zwycięzcę. Nie budujemy go na pełnym korpusie i nie zmieniamy domyślnego `CHUNK_SET_ID`. To osobna zmiana po decyzji.
- Nie dodajemy `langchain-text-splitters` ani innych zależności. Splittery są własne, w `chunking.py`.
- Nie uruchamiamy wariantów LLM na pełnym korpusie. Porównujemy wszystkie warianty na tym samym podkorpusie, więc liczby nie są porównywalne wprost z S-04.
- Nie pokazujemy kontekstu z LLM w prompcie odpowiedzi, w cytacie ani w oknie dowodu. Kontekst służy tylko do BM25, FTS i embeddingu.
- Nie używamy testu do wyboru wariantu. Przebieg testowy dostaje tylko zwycięzca i punkt odniesienia, raz.
- Nie importujemy zestawu syntetycznego do bazy eksperymentu.
- Nie tworzymy nowych etykiet na poziomie fragmentu. Etykiety zostają dokumentowe.
- Nie zmieniamy UI ani API aplikacji.
- Nie zmieniamy `DEFAULT_RETRIEVAL_PARAMS` (głębokość kandydatów, `rrf_k`).

## Implementation Approach

1. Najpierw deterministyczne warianty i zawężony import, bez zmian schematu. Ta faza daje użyteczne porównanie trzech wariantów nawet bez LLM.
2. Potem podkorpus jako osobna migawka w osobnej bazie danych. Produkcja zostaje nietknięta, a koszt LLM i embeddingów maleje do ułamka.
3. Warianty LLM wymagają rozdzielenia tekstu dowodowego (`text`) od tekstu wyszukiwania (`search_text`), co oznacza migrację.
4. Harness eksperymentu korzysta z istniejących przebiegów `eval-retrieval` i `eval-abstention` i dodaje tylko to, czego brakuje: decyzję S-12, budżet znaków, sumy tokenów, koszt i raport.
5. Ostatnia faza to wykonanie eksperymentu przez operatora i zapis decyzji.

**Reguła wyboru zwycięzcy, zamrażana w decyzji S-12:**

- Metoda: `hybrid`, decyzja S-04. Metryka główna: `recall_docs@8` na dev (n=175).
- Wariant kwalifikuje się, jeśli:
  - ma więcej trafień `recall_docs@8` niż `sections-v1`;
  - jego `citation_support_claim_rate` na odpowiadalnych pytaniach dev jest nie niższy niż dla `sections-v1`.
- Spośród kwalifikujących się wygrywa najwięcej trafień `recall_docs@8`. Remis rozstrzyga wyższy recall przy budżecie 12 000 znaków, a potem mniej tokenów na pytanie.
- Jeśli żaden wariant się nie kwalifikuje, zwycięzcą jest `sections-v1`, a test obejmuje tylko punkt odniesienia.
- McNemar na teście jest raportowany informacyjnie i nie zmienia decyzji.

## Critical Implementation Details

**Hash punktu odniesienia.** Nowe pola `ChunkerConfig` nie mogą zmienić kanonicznego JSON `sections-v1` (`chunking.py:35-39`). Inaczej zmienia się `chunk_set_id` i `state_sha256`, a cały łańcuch S-04 przestaje się zgadzać. Pola specyficzne dla wariantu trafiają do JSON tylko dla wariantów, które ich używają. Test regresji przypina obecny hash `sections-v1`.

**Statystyki BM25 wspólne dla zestawów.** IDF w pg_search może być liczone na całym indeksie, a nie po filtrze `chunk_set_id` (research, Open Question 8). Wtedy zestawy w jednej bazie wpływają na wyniki BM25 każdego z nich. Faza 2 sprawdza to wprost. Jeśli wyniki BM25 zestawu A zmieniają się po dodaniu zestawu B, każdy wariant jest budowany i oceniany w osobnej, świeżej bazie, a raport to zaznacza.

**Kolejność migracji 0009.** Kolumnę `search_text` i nowe indeksy trzeba utworzyć przed przełączeniem zapytań. Po migracji `search_text = text` dla wierszy bez kontekstu, więc wyniki BM25 i FTS punktu odniesienia nie mogą się zmienić. Sprawdza to ponowny przebieg dev S-04 i `eval-compare-retrieval`.

## Phase 1: Zestawy fragmentów zależne od wariantu

### Overview

Dwa nowe deterministyczne warianty i import, który buduje jeden zestaw bez usuwania pozostałych. Wariant wybiera się flagą CLI.

### Changes Required:

#### 1. Konfiguracja i warianty chunkera

**File**: `backend/app/techqa/chunking.py`

**Intent**: Dodać warianty `chars-v1` i `separators-v1` obok `sections-v1`. Mają wspólne pomocnicze funkcje offsetów i nakładania oraz niezmiennik `text[start:end] == chunk.text`.

**Contract**:
- `ChunkerConfig.variant` przyjmuje `Literal["sections-v1", "chars-v1", "separators-v1", "context-v1", "topics-v1"]`. Wartości `context-v1` i `topics-v1` są obsługiwane od fazy 3; do tego czasu dają czytelny błąd.
- `chunk_document(text, config)` wybiera strategię po `variant`.
- **`chars-v1`:** okna `max_chars` z nakładaniem `overlap_chars`. Cięcie cofa się do białego znaku, żeby nie przecinać tokenów (problem `swg27038676`), a twarde cięcie zostaje tylko dla ciągów bez białych znaków.
- **`separators-v1`:** rekurencyjny podział po `("\n\n", "\n", ". ", " ")` do `max_chars`, z nakładaniem, ignorujący nagłówki sekcji. `headings` fragmentu są puste.
- Obie nowe strategie domyślnie używają tych samych `max_chars=1500` i `overlap_chars=150`, żeby porównanie dotyczyło strategii, a nie rozmiaru.
- `config_sha256()` dla `sections-v1` zwraca bajtowo ten sam JSON co dziś.

#### 2. Import jednego zestawu

**File**: `backend/app/techqa/importer.py`

**Intent**: Rozdzielić import migawki i dokumentów od budowy zestawu, żeby kolejny wariant nie kasował poprzednich (blokada z S-01, przegląd F1).

**Contract**:
- `import_snapshot(conn, data_dir, config, subset=None)`:
  - tworzy wiersz migawki i dokumenty, jeśli ich nie ma;
  - jeśli istnieją, sprawdza, że hashe dokumentów się zgadzają; przy niezgodności kończy się błędem i niczego nie usuwa;
  - usuwa i odbudowuje tylko `chunks` i `chunk_sets` o `chunk_set_id = {snapshot_id}/{variant}`.
- Blokada doradcza i jedna transakcja zostają.
- Komentarz o S-12 przy bloku `DELETE` znika razem z problemem.
- Ponowny import tego samego wariantu nadal jest idempotentny (ten sam `state_sha256`).

#### 3. Import syntetyczny

**File**: `backend/app/synthetic/importer.py`

**Intent**: To samo zawężenie usuwania co w imporcie TechQA (`:137-148`), żeby zachowanie obu importów było spójne.

**Contract**: Import syntetyczny usuwa tylko własny zestaw. Zestaw syntetyczny zostaje w wariancie domyślnym.

#### 4. Wybór wariantu w CLI

**File**: `backend/app/cli.py`

**Intent**: Zastąpić zakodowane `ChunkerConfig()` w `_import_techqa` (`:227-234`) konfiguracją z flagi.

**Contract**:
- `import-techqa --chunker {sections-v1,chars-v1,separators-v1,...}`, domyślnie `sections-v1`.
- Pozostałe wywołania `ChunkerConfig()` (`:253,300,460,829`) zostają domyślne, bo dotyczą zestawu syntetycznego i ścieżek produkcyjnych.

#### 5. Testy

**File**: `backend/tests/techqa/test_chunking.py`, `backend/tests/techqa/test_importer.py`

**Intent**: Pokryć nowe strategie i zawężony import.

**Contract**:
- `check_chunk_invariants` (`helpers.py:30`) dla każdego wariantu na fixture'ach. Obejmuje offsety, pokrycie dokumentu bez dziur i limit `max_chars`.
- `chars-v1` nie tnie w środku słowa, gdy w oknie jest biały znak.
- Przypięty hash `sections-v1`.
- Import `chars-v1` po `sections-v1` zostawia `sections-v1` z tym samym `state_sha256` i liczbą fragmentów.
- Ponowny import tego samego wariantu jest idempotentny.

### Success Criteria:

#### Automated Verification:

- Kontrole backendu przechodzą: `cd backend; uv run ruff check .; uv run ruff format --check .; uv run mypy .; uv run pytest`
- Test przypiętego hasha `sections-v1` przechodzi
- Test importu drugiego wariantu bez naruszenia pierwszego przechodzi (`pytest -m db`)

#### Manual Verification:

- `import-techqa --chunker chars-v1` na pełnej migawce w lokalnej bazie zostawia `sections-v1` z tym samym `state_sha256` co przed importem

**Implementation Note**: Po fazie i zielonych kontrolach automatycznych zatrzymaj się na ręczne potwierdzenie przed fazą 2.

---

## Phase 2: Podkorpus i baza eksperymentu

### Overview

Zamrożony, deterministyczny podkorpus importowany jako osobna migawka do osobnej bazy. Do tego wybór zestawu w obu ewaluacjach i sprawdzenie, czy statystyki BM25 są wspólne dla zestawów.

### Changes Required:

#### 1. Przygotowanie podkorpusu

**File**: `backend/app/techqa/subset.py` (nowy), `backend/app/cli.py`

**Intent**: Wyznaczyć podkorpus, na którym wszystkie warianty są porównywane w tych samych warunkach.

**Contract**:
- `eval-prepare-chunking-subset --out backend/evals/chunking/subset.json [--size 6000] [--neighbors 20] [--seed 1201]`.
- Skład:
  1. złote dokumenty aktywnych pytań `retrieval-dataset.json` (dev i test) oraz odpowiadalnych pytań `abstention-dataset.json` (`canonical_doc_id`);
  2. dla każdego z tych pytań 20 najwyżej ocenionych dokumentów BM25 z głównej bazy (`sections-v1`), czyli trudne rozpraszacze;
  3. losowe dokumenty kanoniczne z ziarnem, aż do `size`.
- Plik zawiera:
  - `parent_snapshot_id`;
  - posortowaną listę `doc_ids`;
  - parametry, liczności każdej grupy;
  - `subset_sha256` z kanonicznego JSON listy i parametrów.
- Polecenie odmawia nadpisania istniejącego pliku bez `--force`.
- Plik jest commitowany, bo zawiera tylko identyfikatory.

#### 2. Import podkorpusu jako migawki

**File**: `backend/app/techqa/importer.py`, `backend/migrations/0008_snapshot_subsets.sql` (nowy)

**Intent**: Import czyta zweryfikowany `corpus.zip` i `train.json`, ale tylko dokumenty z podkorpusu, i zapisuje je pod własnym identyfikatorem migawki.

**Contract**:
- `import-techqa --subset backend/evals/chunking/subset.json`.
- `snapshot_id = {parent_snapshot_id}~sub-{subset_sha256[:12]}`.
- Kontrola `expected_documents` jest zastąpiona kontrolą liczby dokumentów z pliku podkorpusu.
- Tabela `snapshots` dostaje kolumny `parent_snapshot_id text NULL` i `subset_sha256 text NULL` (migracja 0008). Zmiany `chunks` idą osobno w 0009 w fazie 3, bo zastosowanego pliku migracji nie wolno edytować.

#### 3. Zestaw w ewaluacjach

**File**: `backend/app/cli.py`, `backend/app/evals/retrieval_runner.py`, `backend/app/evals/runner.py`

**Intent**: Wybór zestawu flagą zamiast przez `CHUNK_SET_ID`, i przyjęcie migawki podkorpusu przez ewaluacje.

**Contract**:
- `eval-retrieval --chunk-set <id>` oraz `eval-abstention --chunk-set <id>`. Bez flagi działa jak dziś (`settings.effective_chunk_set_id()`).
- Jeśli zestawy ewaluacji odwołują się do migawki pełnej, a zestaw fragmentów należy do podkorpusu, runner przyjmuje go, gdy `snapshots.parent_snapshot_id` jest równe migawce zestawu ewaluacji. Sprawdza też, że każdy złoty dokument pytań z danego podziału jest w podkorpusie; inaczej kończy się błędem.
- `snapshot_id` podkorpusu trafia do hasha przebiegu przez `chunk_set_id` i `snapshot_id`.
- Ewaluacja odpowiedzi dalej przekazuje `include_synthetic=False`.

#### 4. Baza eksperymentu

**File**: `backend/README.md` albo `context/changes/chunking-experiment/runbook.md` (nowy)

**Intent**: Opisać, jak utworzyć i używać osobnej bazy eksperymentu, żeby produkcyjna baza została nietknięta.

**Contract**:
- Baza `knowledgeops_chunking` w tym samym kontenerze ParadeDB.
- `DATABASE_URL` na czas eksperymentu wskazuje tę bazę (`127.0.0.1`).
- Kolejność: `migrate`, potem `import-techqa --subset ... --chunker <wariant>` dla każdego wariantu, potem `build-embeddings --chunk-set-id ...`.
- Główna baza jest używana tylko do wyznaczenia sąsiadów BM25 w kroku 1.

#### 5. Sprawdzenie wspólnych statystyk BM25

**File**: `backend/tests/techqa/test_bm25_isolation.py` (nowy, `@pytest.mark.db`)

**Intent**: Rozstrzygnąć, czy wyniki BM25 jednego zestawu zależą od innych zestawów w indeksie (research, Open Question 8).

**Contract**:
- Na mini-migawce:
  1. zapytanie BM25 ograniczone do zestawu A;
  2. import zestawu B z innym wariantem;
  3. to samo zapytanie.
- Test porównuje kolejność i wartości `pdb.score`.
- Test zapisuje wynik jako fakt w raporcie fazy (`runbook.md`).
- Jeśli wyniki się różnią, runbook przełącza procedurę na „jedna świeża baza na wariant” i test asercji zostaje oznaczony jako dokumentujący to zachowanie.

### Success Criteria:

#### Automated Verification:

- Kontrole backendu przechodzą: `cd backend; uv run ruff check .; uv run ruff format --check .; uv run mypy .; uv run pytest`
- `eval-prepare-chunking-subset` uruchomione dwa razy z tym samym ziarnem daje identyczny `subset_sha256`
- Test importu podkorpusu na mini-migawce przechodzi (`pytest -m db`)
- Test wspólnych statystyk BM25 przechodzi i jego wynik jest zapisany w `runbook.md`

#### Manual Verification:

- `backend/evals/chunking/subset.json` ma około 6000 dokumentów, zawiera wszystkie złote dokumenty i liczności każdej grupy
- `eval-retrieval --split dev --chunk-set <podkorpus>/sections-v1` w bazie eksperymentu kończy się powodzeniem po zbudowaniu embeddingów

**Implementation Note**: Po fazie zatrzymaj się na ręczne potwierdzenie przed fazą 3. Wynik sprawdzenia BM25 decyduje o procedurze w fazie 5.

---

## Phase 3: Warianty z LLM

### Overview

Rozdzielenie tekstu dowodowego od tekstu wyszukiwania, a potem dwa warianty z LLM: `context-v1` i `topics-v1`. Oba mają pamięć podręczną, walidację i fallback.

### Changes Required:

#### 1. Migracja 0009

**File**: `backend/migrations/0009_chunk_search_text.sql`

**Intent**: Dodać kontekst poza `chunks.text` i przełączyć indeksy wyszukiwania na tekst wyszukiwania. Cytaty i okna dowodu zostają na `text` i offsetach.

**Contract**:
- `chunks.context text NULL`.
- `chunks.search_text text GENERATED ALWAYS AS (CASE WHEN context IS NULL THEN text ELSE context || E'\n\n' || text END) STORED`.
- `chunks.search_sha256 text NOT NULL`, liczony w imporcie jako SHA-256 `search_text`. Dla istniejących wierszy jest wypełniany w migracji wartością `text_sha256`, bo wtedy `search_text = text`.
- `tsv` jest odtwarzane z `search_text`.
- `chunks_search_idx` jest usuwany i tworzony ponownie na `(id, chunk_set_id, search_text::pdb.simple('stemmer=english','stopwords_language=english'))`, z tym samym tokenizerem.
- `chunk_embeddings` jest kluczowany po `search_sha256` zamiast `text_sha256`. Migracja zmienia nazwę kolumny i indeksu; istniejące wektory zostają ważne, bo wartości są równe.

#### 2. Zapytania i embeddingi na tekście wyszukiwania

**File**: `backend/app/techqa/search.py`, `backend/app/retrieval.py`, `backend/app/embeddings_index.py`

**Intent**: BM25, FTS i wektory dopasowują `search_text`. Wyniki, prompty, cytaty i okna dowodu dalej używają `text`.

**Contract**:
- BM25: `search_text ||| %(query)s`.
- FTS: `tsv`, już z `search_text`.
- Złączenie wektorów: `c.search_sha256 = e.search_sha256`.
- Embeddingi: wejście `search_text`, ponowne użycie i wykrywanie brakujących po `search_sha256`.
- Kolumny zwracane do odpowiedzi bez zmian: `text`, `headings`, offsety.

#### 3. Wywołania LLM przy budowie zestawu

**File**: `backend/app/techqa/llm_chunking.py` (nowy), `backend/app/techqa/prompts/{chunk_context.md,topic_boundaries.md}` (nowe, z tym samym mechanizmem `prompt_version` co w `answering/prompts`)

**Intent**: Wspólna infrastruktura dla obu wariantów LLM: odtwarzalna i z limitem współbieżności, żeby ponowna budowa nie wołała modelu drugi raz.

**Contract**:
- Model z `make_chat_model(settings)` (`backend/app/answering/model.py:60`), z ustrukturyzowanym wyjściem `strict=True`.
- `asyncio.Semaphore` z konfigurowalną współbieżnością.
- Do 3 prób z odstępem przy błędach sieci i limitów; ponowienia są lokalne dla budowy.
- Pamięć podręczna JSONL w `/data/chunking-cache/<variant>/<config_sha256>.jsonl`, poza repo, z kluczem `(doc_id, wejście_sha256, model, prompt_version)`. Budowa najpierw czyta pamięć podręczną.
- Każde wywołanie zapisuje tokeny wejścia i wyjścia. Suma trafia do pliku `build-usage.json` obok pamięci podręcznej, razem z liczbą wywołań, trafień pamięci podręcznej, fallbacków i czasem.
- `ChunkerConfig` dla wariantów LLM zawiera:
  - `llm_model`;
  - `prompt_version`;
  - `base_variant` (dla `context-v1`: `sections-v1`);
  - `context_window_chars`;
  - `max_document_chars`.
- Te pola nie występują w JSON `sections-v1`.

#### 4. Wariant `context-v1`

**File**: `backend/app/techqa/llm_chunking.py`, `backend/app/techqa/importer.py`

**Intent**: Fragmenty jak w `sections-v1`, a do każdego krótki kontekst sytuujący go w dokumencie, zapisany w `chunks.context`.

**Contract**:
- `text` i offsety są identyczne z `sections-v1` dla tego samego dokumentu.
- Prompt widzi tytuł dokumentu, okno dokumentu wokół fragmentu do `context_window_chars=12000` i sam fragment.
- Odpowiedź to `{context: str}` w języku dokumentu, do 400 znaków.
- Pusta albo za długa odpowiedź po próbach daje `context = NULL` i jest liczona jako fallback.
- `state_sha256` obejmuje `search_sha256`, więc kontekst wchodzi do hasha stanu.

#### 5. Wariant `topics-v1`

**File**: `backend/app/techqa/llm_chunking.py`, `backend/app/techqa/importer.py`

**Intent**: Granice tematów wyznacza LLM, ale tekst fragmentu zawsze jest wycinkiem dokumentu po offsetach, więc niezmiennik cytatów zostaje.

**Contract**:
- Prompt widzi dokument z ponumerowanymi liniami.
- Odpowiedź to `{boundaries: [{start_line: int, topic: str}]}`.
- Walidacja:
  - pierwsza granica to linia 1;
  - granice rosną ściśle;
  - wszystkie mieszczą się w zakresie.
- Linie są mapowane na offsety w znormalizowanym tekście. Segment dłuższy niż `max_chars` jest dzielony rekurencyjnym splitterem z fazy 1.
- `topic` trafia do `headings` fragmentu. `context` zostaje `NULL`, więc `search_text = text`.
- Dokument dłuższy niż `max_document_chars=24000` albo z niepoprawną odpowiedzią po próbach jest dzielony przez `sections-v1` i liczony jako fallback.

#### 6. Testy

**File**: `backend/tests/techqa/test_llm_chunking.py` (nowy), `backend/tests/techqa/test_importer.py`, testy wyszukiwania

**Intent**: Pokryć warianty LLM bez sieci i potwierdzić, że migracja nie zmienia punktu odniesienia.

**Contract**:
- Model zastąpiony atrapą z ustalonymi odpowiedziami, poprawnymi i niepoprawnymi.
- Niezmiennik offsetów dla `topics-v1`.
- Fallback dla niepoprawnych granic i za długiego dokumentu.
- Ponowna budowa z pamięci podręcznej daje ten sam `state_sha256` i zero wywołań.
- `context-v1` ma `text` równe `sections-v1`.
- Dopasowanie BM25 frazy występującej tylko w `context` zwraca fragment.
- `quote_check` odrzuca cytat wzięty z `context`.

### Success Criteria:

#### Automated Verification:

- Migracja 0009 stosuje się na czystej bazie i na bazie z danymi: `cd backend; uv run python -m app.cli migrate`
- Kontrole backendu przechodzą: `cd backend; uv run ruff check .; uv run ruff format --check .; uv run mypy .; uv run pytest`
- Test, że cytat z `context` jest odrzucany przez `quote_check`, przechodzi
- Test ponownej budowy z pamięci podręcznej (ten sam `state_sha256`, zero wywołań) przechodzi
- Kontrakt API bez zmian: `cd backend; uv run python scripts/export_openapi.py` nie zmienia `backend/openapi.json`

#### Manual Verification:

- Po migracji głównej bazy ponowny `eval-retrieval --split dev` dla `sections-v1` daje część deterministyczną identyczną z przebiegiem `retrieval-dev-bca18e93-20261128T134301Z` (`eval-compare-retrieval`)
- Kilkanaście kontekstów z `context-v1` przejrzanych ręcznie: opisują położenie fragmentu w dokumencie i nie dodają faktów spoza dokumentu
- Kilka dokumentów z `topics-v1` przejrzanych ręcznie: granice leżą na zmianach tematu

**Implementation Note**: Po fazie zatrzymaj się na ręczne potwierdzenie przed fazą 4. Migracja dotyczy też głównej bazy.

---

## Phase 4: Harness eksperymentu

### Overview

Decyzja S-12 i jej bramka testowa, recall przy budżecie znaków, sumy tokenów, cennik i raport porównawczy.

### Changes Required:

#### 1. Decyzja S-12 i bramka testowa

**File**: `backend/app/evals/chunking_decision.py` (nowy), `backend/app/evals/retrieval_runner.py`, `backend/app/cli.py`

**Intent**: Osobna, zamrażana raz decyzja eksperymentu, która pozwala na test tylko dla zwycięzcy i punktu odniesienia. Decyzja S-04 zostaje nietknięta.

**Contract**:
- Plik `backend/evals/chunking/decision.json`, model `ChunkingDecision` (`extra="forbid"`):
  - `primary_metric="recall_docs@8"`, `method="hybrid"`;
  - `rule` (tekst reguły wyboru z sekcji Implementation Approach);
  - `winner_chunk_set_id`, `baseline_chunk_set_id`;
  - `allowed_config_sha256` (lista: zwycięzca i punkt odniesienia, jeden element, gdy są tym samym);
  - `dev_runs` (retrieval i answer eval dla każdego wariantu);
  - `dataset_sha256`, `subset_sha256`, `frozen_at`.
- `eval-freeze-chunking-decision --dev-run ... --answer-run ...`:
  - wylicza zwycięzcę według reguły z dostarczonych przebiegów dev;
  - odmawia, jeśli plik istnieje albo przebiegi mają różny `dataset_sha256` lub `subset_sha256`.
- `eval-retrieval --decision <plik>`: przy `--split test` bramka sprawdza `allowed_config_sha256` z tego pliku zamiast pola `decision` zestawu. Bez flagi działa jak dziś.

#### 2. Recall przy budżecie znaków

**File**: `backend/app/evals/chunking_report.py` (nowy)

**Intent**: Metryka niezależna od liczby fragmentów: czy złoty dokument jest w kontekście, który zmieściłby się w promptcie o ustalonym rozmiarze.

**Contract**:
- `recall_budget@12000`: idąc po uszeregowanych `chunk_ids` przebiegu, sumuj `length(chunks.text)`.
- Fragment wchodzi, jeśli suma z nim ≤ 12 000. Pierwszy fragment wchodzi zawsze. Kontekst LLM się nie liczy.
- Trafienie, jeśli którykolwiek fragment, który wszedł, należy do złotego dokumentu.
- Długości są czytane z bazy eksperymentu przy generowaniu raportu i zapisywane w artefakcie raportu JSON. Format artefaktu przebiegu się nie zmienia.

#### 3. Tokeny i koszt

**File**: `backend/app/evals/chunking_report.py`, `backend/evals/chunking/prices.json` (nowy)

**Intent**: Sumy tokenów z przebiegów ewaluacji odpowiedzi i koszt w USD ze śledzonego cennika, osobno dla budowy i dla pytania.

**Contract**:
- Tokeny:
  - z `EvalItemExecution.usage` przebiegu `eval-abstention`, osobno czat i sędzia;
  - suma, średnia i mediana na pytanie.
- `prices.json`:
  - `{model: {input_usd_per_1m, output_usd_per_1m, source_url, checked_at}}`;
  - wartości wpisuje operator ze strony dostawcy.
- Brak ceny dla modelu daje w raporcie „brak ceny”, nie zero.
- Koszt budowy wariantu pochodzi z `build-usage.json`.
- Czas embeddingów to czas z `build-embeddings`, raportowany jako czas GPU, bez kwoty.

#### 4. Raport porównawczy

**File**: `backend/app/evals/chunking_report.py`, `backend/app/cli.py`

**Intent**: Jedna tabela porównawcza z liczebnością próby dla wszystkich wariantów, gotowa do wklejenia do raportu zmiany.

**Contract**:
- `eval-report-chunking --decision backend/evals/chunking/decision.json [--test-run ...] --out <md>`.
- Wiersz dla każdego wariantu. Kolumny:
  - liczba fragmentów i mediana długości;
  - `recall_docs@8`, `recall_chunks@8`, `recall_budget@12000` (dev, a dla zwycięzcy i punktu odniesienia także test);
  - `citation_support_claim_rate` z n;
  - tokeny na pytanie, koszt na pytanie, koszt budowy, czas embeddingów, fallbacki LLM.
- Pod tabelą:
  - reguła wyboru i zwycięzca;
  - McNemar zwycięzcy względem punktu odniesienia na teście (informacyjnie);
  - opis ograniczeń: podkorpus, n, wspólne statystyki BM25 z fazy 2.
- JSON obok markdown.

#### 5. Testy

**File**: `backend/tests/evals/test_chunking_decision.py`, `backend/tests/evals/test_chunking_report.py` (nowe)

**Intent**: Pokryć regułę wyboru i bramkę na danych syntetycznych.

**Contract**:
- Reguła wyboru:
  - zwycięzca z większą liczbą trafień i nie niższym cytowaniem;
  - wariant z większą liczbą trafień, ale niższym cytowaniem, odpada;
  - remis rozstrzyga budżet, potem tokeny;
  - bez kwalifikujących się zwycięzcą jest `sections-v1`.
- Bramka:
  - odrzuca test dla hasha spoza `allowed_config_sha256`;
  - przepuszcza oba dozwolone;
  - druga próba zamrożenia jest odrzucona.
- `recall_budget`:
  - pierwszy fragment dłuższy niż budżet wchodzi;
  - kolejny przekraczający budżet nie wchodzi.
- Brak ceny daje „brak ceny”.

### Success Criteria:

#### Automated Verification:

- Kontrole backendu przechodzą: `cd backend; uv run ruff check .; uv run ruff format --check .; uv run mypy .; uv run pytest`
- Testy reguły wyboru, bramki i `recall_budget@12000` przechodzą
- `eval-retrieval --split test` bez `--decision` dalej używa decyzji S-04 (test regresji bramki przechodzi)

#### Manual Verification:

- `eval-report-chunking` na dwóch przebiegach dev w bazie eksperymentu daje czytelną tabelę z n w każdej komórce

**Implementation Note**: Po fazie zatrzymaj się na ręczne potwierdzenie przed fazą 5.

---

## Phase 5: Przeprowadzenie eksperymentu i decyzja

### Overview

Operator buduje warianty, uruchamia dev, zamraża decyzję, uruchamia test zwycięzcy i punktu odniesienia i zapisuje raport z decyzją. Faza jest głównie ręczna; jej wynikiem są dane i dokumenty, nie kod.

### Changes Required:

#### 1. Budowa wariantów

**File**: `context/changes/chunking-experiment/runbook.md`

**Intent**: Zbudować pięć zestawów na podkorpusie w procedurze ustalonej w fazie 2 (jedna baza albo baza na wariant).

**Contract**:
- Dla każdego wariantu:
  1. `import-techqa --subset backend/evals/chunking/subset.json --chunker <wariant>`;
  2. `build-embeddings --chunk-set-id <id>`, z zapisanym czasem.
- Warianty LLM używają `CHAT_MODEL` zapisanego w ich konfiguracji.
- `build-usage.json` zostaje zachowany w `/data`.

#### 2. Przebiegi dev i zamrożenie decyzji

**File**: przebiegi w `data/evals/` (poza repo), `backend/evals/chunking/decision.json`

**Intent**: Wybrać zwycięzcę na dev według zamrożonej reguły.

**Contract**:
- Dla każdego wariantu:
  - `eval-retrieval --split dev --chunk-set <id> --dataset backend/evals/retrieval-dataset.json`;
  - `eval-abstention --split dev --chunk-set <id>`.
- Potem `eval-freeze-chunking-decision`.
- Plik decyzji jest commitowany.

#### 3. Test i raport

**File**: `context/changes/chunking-experiment/eval-report.md` (nowy), `backend/evals/chunking/prices.json`

**Intent**: Jeden przebieg testowy dla zwycięzcy i punktu odniesienia oraz raport z decyzją.

**Contract**:
- `eval-retrieval --split test --chunk-set <id> --decision backend/evals/chunking/decision.json`, raz dla każdego dozwolonego zestawu.
- `eval-abstention --split test --chunk-set <id>` dla tych samych zestawów.
- Raport zawiera:
  - tabelę z `eval-report-chunking`;
  - decyzję;
  - uzasadnienie;
  - ograniczenia (podkorpus, n, ceny z datą);
  - zalecenie, czy otworzyć zmianę przełączającą produkcję.

#### 4. Roadmapa

**File**: `context/foundation/roadmap.md`

**Intent**: Zapisać wynik S-12 i rozstrzygnąć pytanie otwarte 7 dla chunkingu.

**Contract**:
- W treści S-12 jest odnośnik do `eval-report.md` i jednozdaniowa decyzja.
- Pozycja 7 Open Roadmap Questions jest zaktualizowana o to, że S-12 zostaje w M-1.
- Status zmienia `/10x-archive`, nie ta faza.

### Success Criteria:

#### Automated Verification:

- `backend/evals/chunking/decision.json` istnieje, a druga próba `eval-freeze-chunking-decision` jest odrzucona
- `eval-retrieval --split test` dla zestawu spoza decyzji jest odrzucony przez bramkę
- Ponowny przebieg dev jednego wariantu daje identyczną część deterministyczną (`eval-compare-retrieval`)

#### Manual Verification:

- Wszystkie pięć wariantów ma pełne pokrycie embeddingami i przebiegi dev, albo raport wyjaśnia, dlaczego któregoś brakuje
- `eval-report.md` zawiera tabelę z n, decyzję, uzasadnienie i ograniczenia, bez wymyślonych wyników
- `prices.json` ma ceny z `source_url` i `checked_at` dla każdego użytego modelu
- Roadmapa S-12 i pozycja 7 są zaktualizowane

---

## Testing Strategy

### Unit Tests:

- Niezmiennik offsetów i limit `max_chars` dla każdego wariantu. Obejmuje to puste dokumenty, dokument bez białych znaków i dokument dłuższy niż `max_document_chars`.
- Przypięty `config_sha256` `sections-v1`.
- Walidacja granic `topics-v1`, fallback i ponowna budowa z pamięci podręcznej.
- Reguła wyboru zwycięzcy z remisami, `recall_budget@12000` na krawędziach budżetu i brak ceny.

### Integration Tests:

- Import drugiego wariantu bez naruszenia pierwszego (`@pytest.mark.db`).
- Import podkorpusu na mini-migawce i odrzucenie zestawu, w którym brakuje złotego dokumentu.
- Migracja 0009 na bazie z danymi, a potem BM25 i FTS punktu odniesienia bez zmian.
- Wspólne statystyki BM25 dla dwóch zestawów.
- Bramka testowa z decyzją S-12 i bez niej.

### Manual Testing Steps:

1. Po fazie 3 porównać ponowny przebieg dev S-04 z przebiegiem `retrieval-dev-bca18e93-20261128T134301Z`.
2. Przejrzeć próbkę kontekstów `context-v1` i granic `topics-v1`.
3. Po fazie 5 przeczytać raport i sprawdzić, że każda liczba ma źródło w przebiegu.

## Performance Considerations

- Podkorpus 6000 dokumentów przy medianie 3 fragmentów na dokument daje około 18–22 tys. fragmentów na wariant. Embedding takiego zestawu powinien trwać kilka minut wobec 2025 s dla 105 tys. To przypuszczenie z proporcji, nie pomiar. `context-v1` nie użyje ponownie wektorów `sections-v1`, bo `search_sha256` jest inny.
- `context-v1` to około 20 tys. wywołań, a `topics-v1` około 6 tys. Współbieżność ogranicza semafor; limit dostawcy trzeba sprawdzić przed budową. Pamięć podręczna sprawia, że przerwaną budowę można wznowić.
- Wyszukiwanie wektorowe jest dokładne (`retrieval.py:129-145`). Przy pięciu zestawach po około 20 tys. wierszy w bazie eksperymentu skan pozostaje mały.

## Migration Notes

- Migracja 0008 dodaje tylko kolumny `NULL` do `snapshots`.
- Migracja 0009 dotyczy też głównej bazy:
  - `search_text = text` i `search_sha256 = text_sha256` dla wszystkich istniejących wierszy;
  - indeks BM25 i `tsv` są przebudowane;
  - wektory zostają ważne.
- Przebudowa indeksu BM25 na 105 tys. wierszy wymaga okna bez ruchu.
- Wycofanie: plik migracji nie może być edytowany po zastosowaniu. Cofnięcie wymaga migracji 0010, która przywraca indeksy na `text`; kolumny `context` i `search_text` mogą zostać.
- Baza eksperymentu jest jednorazowa. Po zapisaniu raportu można ją usunąć; artefakty przebiegów zostają w `data/evals/`.

## References

- Research: `context/changes/chunking-experiment/research.md`
- Roadmapa S-12: `context/foundation/roadmap.md` (sekcja `### S-12`)
- S-01 (chunker i import): `context/archive/2026-11-22-techqa-snapshot-import/plan.md`, `reviews/impl-review.md:27-34`
- S-04 (harness, decyzja, raport): `context/archive/2026-11-27-retrieval-comparison/plan.md`, `eval-report.md`
- Chunker: `backend/app/techqa/chunking.py:14-39,198-233`
- Import: `backend/app/techqa/importer.py:42-54,290-294,324-398`
- Bramka: `backend/app/evals/retrieval_runner.py:170-185`, `backend/app/evals/retrieval_dataset.py:132-142,821-834,956-1020`
- Cytaty: `backend/app/answering/nodes.py:122-155,482-530`
- Kurs: `D:\Firma\second-brain\super-brain\AI_DEVS_4\4th-devs\02_02_chunking`

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles. See `references/progress-format.md`.

### Phase 1: Zestawy fragmentów zależne od wariantu

#### Automated

- [x] 1.1 Kontrole backendu przechodzą: `cd backend; uv run ruff check .; uv run ruff format --check .; uv run mypy .; uv run pytest` — eb8c28b
- [x] 1.2 Test przypiętego hasha `sections-v1` przechodzi — eb8c28b
- [x] 1.3 Test importu drugiego wariantu bez naruszenia pierwszego przechodzi (`pytest -m db`) — eb8c28b

#### Manual

- [x] 1.4 `import-techqa --chunker chars-v1` na pełnej migawce w lokalnej bazie zostawia `sections-v1` z tym samym `state_sha256` co przed importem — eb8c28b

### Phase 2: Podkorpus i baza eksperymentu

#### Automated

- [x] 2.1 Kontrole backendu przechodzą: `cd backend; uv run ruff check .; uv run ruff format --check .; uv run mypy .; uv run pytest` — 6dd1590
- [x] 2.2 `eval-prepare-chunking-subset` uruchomione dwa razy z tym samym ziarnem daje identyczny `subset_sha256` — 6dd1590
- [x] 2.3 Test importu podkorpusu na mini-migawce przechodzi (`pytest -m db`) — 6dd1590
- [x] 2.4 Test wspólnych statystyk BM25 przechodzi i jego wynik jest zapisany w `runbook.md` — 6dd1590

#### Manual

- [x] 2.5 `backend/evals/chunking/subset.json` ma około 6000 dokumentów, zawiera wszystkie złote dokumenty i liczności każdej grupy — 6dd1590
- [x] 2.6 `eval-retrieval --split dev --chunk-set <podkorpus>/sections-v1` w bazie eksperymentu kończy się powodzeniem po zbudowaniu embeddingów — 6dd1590

### Phase 3: Warianty z LLM

#### Automated

- [x] 3.1 Migracja 0009 stosuje się na czystej bazie i na bazie z danymi: `cd backend; uv run python -m app.cli migrate` — 70ce95e
- [x] 3.2 Kontrole backendu przechodzą: `cd backend; uv run ruff check .; uv run ruff format --check .; uv run mypy .; uv run pytest` — 70ce95e
- [x] 3.3 Test, że cytat z `context` jest odrzucany przez `quote_check`, przechodzi — 70ce95e
- [x] 3.4 Test ponownej budowy z pamięci podręcznej (ten sam `state_sha256`, zero wywołań) przechodzi — 70ce95e
- [x] 3.5 Kontrakt API bez zmian: `cd backend; uv run python scripts/export_openapi.py` nie zmienia `backend/openapi.json` — 70ce95e

#### Manual

- [x] 3.6 Po migracji głównej bazy ponowny `eval-retrieval --split dev` dla `sections-v1` daje część deterministyczną identyczną z przebiegiem `retrieval-dev-bca18e93-20261128T134301Z` (`eval-compare-retrieval`) — 70ce95e
- [x] 3.7 Kilkanaście kontekstów z `context-v1` przejrzanych ręcznie: opisują położenie fragmentu w dokumencie i nie dodają faktów spoza dokumentu — 70ce95e
- [x] 3.8 Kilka dokumentów z `topics-v1` przejrzanych ręcznie: granice leżą na zmianach tematu — 70ce95e

### Phase 4: Harness eksperymentu

#### Automated

- [x] 4.1 Kontrole backendu przechodzą: `cd backend; uv run ruff check .; uv run ruff format --check .; uv run mypy .; uv run pytest` — cd17f1b
- [x] 4.2 Testy reguły wyboru, bramki i `recall_budget@12000` przechodzą — cd17f1b
- [x] 4.3 `eval-retrieval --split test` bez `--decision` dalej używa decyzji S-04 (test regresji bramki przechodzi) — cd17f1b

#### Manual

- [x] 4.4 `eval-report-chunking` na dwóch przebiegach dev w bazie eksperymentu daje czytelną tabelę z n w każdej komórce — cd17f1b

### Phase 5: Przeprowadzenie eksperymentu i decyzja

#### Automated

- [x] 5.1 `backend/evals/chunking/decision.json` istnieje, a druga próba `eval-freeze-chunking-decision` jest odrzucona — 8e4233a
- [x] 5.2 `eval-retrieval --split test` dla zestawu spoza decyzji jest odrzucony przez bramkę — 8e4233a
- [x] 5.3 Ponowny przebieg dev jednego wariantu daje identyczną część deterministyczną (`eval-compare-retrieval`) — 8e4233a

#### Manual

- [x] 5.4 Wszystkie pięć wariantów ma pełne pokrycie embeddingami i przebiegi dev, albo raport wyjaśnia, dlaczego któregoś brakuje — 8e4233a
- [x] 5.5 `eval-report.md` zawiera tabelę z n, decyzję, uzasadnienie i ograniczenia, bez wymyślonych wyników — 8e4233a
- [x] 5.6 `prices.json` ma ceny z `source_url` i `checked_at` dla każdego użytego modelu — 8e4233a
- [x] 5.7 Roadmapa S-12 i pozycja 7 są zaktualizowane — 8e4233a
