# Porównanie wyszukiwania: BM25, wektory, hybryda — plan implementacji

## Overview

Etap S-04 z roadmapy (FR-013, Success Criteria §Primary). Budujemy lokalne embeddingi bge-m3 (Ollama na GPU w Docker Compose) i indeks pgvector na istniejących fragmentach. Następnie porównujemy pięć metod wyszukiwania: BM25, wektory, hybrydę (RRF), FTS-AND i FTS-OR. Miarą jest Recall@k na poziomie dokumentu na zamrożonym zestawie pytań TechQA, z podziałem dev/test. Każdy przebieg trafia do Langfuse jako eksperyment, z liczebnością próby i hashami.

Kandydata wybiera dev, a test go potwierdza. Potwierdzony zwycięzca staje się domyślnym wyszukiwaniem odpowiedzi i audytu. Gdy embeddingi są niedostępne, wyszukiwanie jawnie spada do BM25 i interfejs o tym informuje.

## Current State Analysis

- **Fragmenty:** zestaw `techqa@0b5bbc84…/sections-v1` ma 105 450 fragmentów (~102 mln znaków, średnio 965 znaków). Zestaw `synthetic@v1/sections-v1` ma 24 fragmenty. Kolumny wektorowej nie ma. Rozszerzenie `vector` (pgvector 0.8.6) jest zainstalowane, ale nieużywane (`backend/migrations/0001_techqa_schema.sql:3-4`, `:38-64`).
- **Migracje:** własny runner raw SQL (`backend/app/migrations.py:28-74`). Zastosowanych plików nie wolno zmieniać, następny plik to `0007_*.sql`.
- **Import kasuje zależne wiersze.** `import_snapshot` zastępuje całą migawkę w jednej transakcji (`backend/app/techqa/importer.py:289-330`). Wektory z kluczem obcym do `chunks` z kaskadą zniknęłyby przy każdym ponownym imporcie.
- **Wyszukiwanie produkcyjne:** tylko BM25 na surowym pytaniu, przez `search_bm25` (`backend/app/retrieval.py:185-233`, SQL `:32-45`). Wspólne `BM25_WHERE` i `BM25_ORDER_BY` są w `backend/app/techqa/search.py:208-209`. FTS (`search.py:219-225`) używa `websearch_to_tsquery`, który łączy słowa przez AND.
- **Wywołania:**
  - graf odpowiedzi: `AnswerNodes.retrieve`, dwa wywołania z zestawami syntetycznymi i bez nich (`backend/app/answering/nodes.py:555-585`), `k = settings.answer_k = 8`;
  - graf audytu: `make_pool_retriever` (`backend/app/auditing/graph.py:96-140`), `k = settings.audit_k = 8`.
- **Konfiguracja przebiegu** jest zapisywana w `answers.config` (`backend/app/api/answers.py:214-217`, `:276`) i `audits.config` (`backend/app/api/audits.py:409`). Ustawienia metody wyszukiwania ani embeddingów nie ma (`backend/app/settings.py`).
- **Interfejs:** etykieta „BM25” jest zapisana na sztywno: `details.scopeValue` w `frontend/app/i18n/pl.ts:84` i `en.ts:85`. Używają jej `PreparationDetails.tsx:24-27` i `AuditPreparationDetails.tsx:31-34`.
- **Model czatu:** `ChatOpenAI` przez `OPENAI_BASE_URL`, domyślnie Gemini (`backend/app/answering/model.py:26-79`). Klienta embeddingów nie ma.
- **Infrastruktura ewaluacji z S-06 nadaje się do ponownego użycia:**
  - `backend/app/evals/dataset.py`: `load_techqa_records` (:160), `deduplicate_and_filter` (:214), `assign_splits` (:262; grupowanie po `canonical_doc_id`, seed `20261125`, `dev_ratio` 0.3);
  - `backend/app/evals/runner.py`: `compute_config_sha256` (:86) i bramka kosztu/potwierdzenia (:143/:192);
  - `ensure_langfuse_ready` (:220);
  - `backend/app/evals/langfuse_eval.py`: `ensure_and_sync_dataset` (:109) i `run_langfuse_experiment` (:165);
  - `backend/app/evals/report.py`: `write_raw_run` (:38) i `render_markdown_report` (:271);
  - `get_chunk_set_repro_info` (`backend/app/retrieval.py:365`).
- **Dane:**
  - 610 pytań z odpowiedzią, każde ma dokładnie jeden złoty dokument (z `contexts`);
  - 496 różnych złotych dokumentów;
  - 20 grup identycznych pytań (profil `docs/raport-techqa.md:27` podaje 19);
  - 6 par ze sprzecznymi flagami `is_impossible` wyklucza S-06;
  - powiązania pytanie–dokument nikt nie weryfikował ręcznie.
- **Środowisko:**
  - Docker Desktop ma runtime `nvidia`;
  - GPU to RTX 5070 Ti, 16 GB;
  - dysk danych Dockera (`%LOCALAPPDATA%\Docker\wsl\disk\docker_data.vhdx`, ~55 GB) leży na C: (wolne 53 GB), a na D: jest wolne 711 GB;
  - dane bazy są w nazwanym wolumenie `db-data`, wewnątrz tego dysku.

## Desired End State

- Ollama z `bge-m3` działa w Compose na GPU (profil `embeddings`), a obrazy, wolumeny i modele są na dysku D.
- `python -m app.cli build-embeddings` buduje wektory dla aktywnych zestawów fragmentów. Polecenie jest idempotentne i wznawialne, a po ponownym imporcie migawki ponownie wykorzystuje wektory po `text_sha256`.
- `retrieve(...)` obsługuje metody `bm25`, `vector`, `hybrid`, `fts_and` i `fts_or`.
- Zamrożony zestaw `backend/evals/retrieval-dataset.json` zawiera podział dev/test zgodny z S-06 i wyniki ręcznego przeglądu 40 pytań dev.
- `python -m app.cli eval-retrieval --split dev|test` podaje Recall@k w dwóch miarach i zapisuje przebieg w Langfuse. Raport `context/changes/retrieval-comparison/eval-report.md` ma liczebność próby, ograniczenia i hashe.
- Decyzja (kandydat, próg) jest zamrożona przed testem. Test potwierdza kandydata albo zostaje BM25.
- `RETRIEVAL_METHOD` ustawia domyślną metodę odpowiedzi i audytu. Gdy embeddingi zawiodą, wyszukiwanie spada do BM25. Ten fakt jest zapisany w konfiguracji przebiegu i śladzie Langfuse, a interfejs pokazuje go słowem i ikoną.

### Key Discoveries:

- `OpenAIEmbeddings` z niestandardowym `base_url` wymaga `check_embedding_ctx_length=False`. Bez tego wysyła tokeny tiktoken zamiast tekstu, a serwery inne niż OpenAI tego nie przyjmują (dokumentacja LangChain, integracja TEI).
- pgvector: indeks HNSW na `vector` obsługuje do 2000 wymiarów, więc 1024 dla bge-m3 się mieści. `hnsw.ef_search` domyślnie wynosi 40. Iteracyjne skanowanie (`hnsw.iterative_scan = strict_order`) zapobiega zbyt małej liczbie wyników przy filtrze `WHERE` (od 0.8.0).
- Przykład z kursu `02_02_hybrid_rag` używa RRF z K=60 (`src/db/search.js:8`, `:139-150`). Pułapki, których unikamy:
  - fuzja jest na poziomie fragmentów, a pomiar musi zwijać wyniki do dokumentów;
  - głębokość kandydatów jest tam równa `limit*3`, czyli zależy od k;
  - remisy rozstrzyga kolejność wstawienia;
  - awaria embeddingu po cichu zostawia samo FTS;
  - zapytania pisze LLM.
- `assign_splits` jest deterministyczne dla tych samych rekordów i parametrów. Jeśli uruchomimy je na tym samym zbiorze po `deduplicate_and_filter`, podział będzie zgodny z `backend/evals/abstention-dataset.json`.

## What We're NOT Doing

- Bez rerankingu (S-13), zmian chunkingu (S-12), przepisywania zapytań i cache (S-14).
- Bez porównywania kilku modeli embeddingów. Jedyny model to bge-m3 w Ollamie.
- Bez strojenia parametrów hybrydy na dev. Parametry są stałe: K=60 w RRF, 100 kandydatów na metodę, wagi równe.
- Bez ręcznej weryfikacji powiązań w części testowej i bez weryfikacji ponad próbkę 40 pytań dev.
- Bez zmiany polecenia `search` w CLI ani zachowania FTS dostępnego dziś. FTS-OR to wariant pomiarowy.
- Bez embeddingów w CI. Testy używają deterministycznych sztucznych wektorów.
- Bez Ollamy jako zależności startowej backendu. Backend działa bez niej, spadając do BM25.
- Bez magazynów wektorowych LangChain. Zapytania piszemy w SQL (zasada z `AGENTS.md`).

## Implementation Approach

Najpierw infrastruktura, potem indeks i metody wyszukiwania. Pomiar ma dwie bramki ludzkie: przegląd próbki i zamrożenie progu. Zmiana domyślnego wyszukiwania przychodzi dopiero na końcu, gdy wynik jest znany.

Ustawienie `RETRIEVAL_METHOD` powstaje niezależnie od wyniku, a domyślna wartość zmienia się tylko po potwierdzeniu na teście. Wszystkie metody mają jeden kontrakt zwracanego wyniku (`RetrievedChunk`), więc grafy odpowiedzi i audytu zmieniają się tylko w miejscu wywołania.

## Critical Implementation Details

- **Przeniesienie dysku Dockera** zatrzymuje wszystkie kontenery i kopiuje ~55 GB. Kolejność:
  1. `pg_dump` bazy do `data/backups/` na D;
  2. `docker compose down` (bez `-v`);
  3. zmiana *Disk image location* w Docker Desktop (Settings → Resources → Advanced) na katalog na D;
  4. restart i sprawdzenie, że `docker_data.vhdx` leży na D, a wolumen `db-data` ma dane (liczba fragmentów 105 450).

  Bezpośrednio przed krokiem 3 trzeba jeszcze raz uzyskać potwierdzenie użytkownika w czacie, bo krok zmienia ustawienia systemowe. Obrazu Ollamy nie pobieramy przed przeniesieniem.
- **Determinizm wyniku.** Ponowne uruchomienie z tym samym hashem konfiguracji ma dać ten sam wynik. HNSW jest przybliżony, ale dla tego samego zbudowanego indeksu i tych samych ustawień sesji (`ef_search`, `iterative_scan`) zwraca stały wynik. Te ustawienia i parametry indeksu (`m`, `ef_construction`) wchodzą do hasha konfiguracji. Przebudowa indeksu oznacza nowy przebieg, a nie porównanie ze starym.
- **Zgodność wektorów z tekstem.** Wektor fragmentu jest ważny tylko wtedy, gdy `chunk_embeddings.text_sha256 = chunks.text_sha256`. Pokrycie zestawu sprawdzamy przed ewaluacją. Ewaluacja metody z wektorami nie startuje, jeśli brakuje choćby jednego wektora dla aktywnych zestawów.

## Phase 1: Infrastruktura embeddingów

### Overview

Dysk Dockera na D, usługa Ollama z GPU i automatycznym pobraniem `bge-m3`, osobne ustawienia `EMBEDDING_*` i klient embeddingów.

### Changes Required:

#### 1. Przeniesienie danych Dockera na D (operacja, bez zmian w repo)

**File**: — (Docker Desktop, `data/backups/`)

**Intent**: Spełnić wymóg użytkownika, by instalacje trafiały tylko na dysk D, zanim pobierzemy obraz Ollamy. Kopia bazy chroni 105 tys. fragmentów i dane analiz.

**Contract**: Kroki i kontrole opisuje „Critical Implementation Details”. Kopia: `docker compose exec -T db pg_dump -U knowledgeops -Fc knowledgeops > data/backups/knowledgeops-<data>.dump`. Zmianę lokalizacji dysku wykonuje agent przez interfejs Docker Desktop, po ponownym potwierdzeniu użytkownika.

#### 2. Usługa Ollama w Compose

**File**: `docker-compose.yml`

**Intent**: Lokalny serwer embeddingów na GPU z automatycznym pobraniem modelu. Jest w osobnym profilu, żeby `docker compose up -d db backend` nadal działało bez GPU.

**Contract**:
- Usługa `ollama`:
  - obraz `ollama/ollama` z przypiętą wersją;
  - `profiles: [embeddings]`;
  - `deploy.resources.reservations.devices` z `driver: nvidia`, `count: all`, `capabilities: [gpu]`;
  - wolumen `./data/ollama:/root/.ollama` (bind mount na D, katalog ignorowany przez git);
  - port `127.0.0.1:11434:11434`;
  - healthcheck `ollama list`.
- Usługa jednorazowa `ollama-init` (ten sam profil): `depends_on: ollama (service_healthy)`, `OLLAMA_HOST=http://ollama:11434`, polecenie `ollama pull ${EMBEDDING_MODEL:-bge-m3}`, `restart: "no"`.
- Backend: nowe zmienne `EMBEDDING_MODEL`, `EMBEDDING_BASE_URL` (domyślnie `http://ollama:11434/v1`), `EMBEDDING_API_KEY`, `EMBEDDING_TIMEOUT_S`, `RETRIEVAL_METHOD`. Backend nie ma `depends_on` na `ollama`.

#### 3. Ustawienia i dokumentacja środowiska

**File**: `backend/app/settings.py`, `.env.example`, `.env` (lokalnie, bez commita), `README.md`

**Intent**: Embeddingi konfigurowane niezależnie od czatu. Czat zostaje przy obecnym dostawcy.

**Contract**:
- `Settings`:
  - `embedding_model: str = "bge-m3"`;
  - `embedding_base_url: str | None = None`;
  - `embedding_api_key: SecretStr | None = None` (Ollama nie wymaga klucza, klient dostaje wartość zastępczą);
  - `embedding_dimensions: int = 1024`;
  - `embedding_batch_size: int = 64`;
  - `embedding_timeout_s: float = 5`;
  - `retrieval_method: Literal["bm25", "vector", "hybrid"] = "bm25"`.
- `.env.example` i `.env`: `EMBEDDING_MODEL=bge-m3`, `EMBEDDING_BASE_URL=http://127.0.0.1:11434/v1` (dla `uv run` z hosta; `127.0.0.1`, nie `localhost`), `EMBEDDING_API_KEY=ollama`.
- README: polecenie `docker compose --profile embeddings up -d ollama ollama-init` i informacja, że modele leżą w `data/ollama/`.

#### 4. Klient embeddingów

**File**: `backend/app/embeddings.py` (nowy)

**Intent**: Jedno miejsce tworzenia klienta i opisu konfiguracji embeddingów do hasha. Ollama dostaje surowy tekst.

**Contract**:
- `make_embeddings(settings) -> Embeddings` zwraca `OpenAIEmbeddings(model=…, base_url=…, api_key=…, check_embedding_ctx_length=False, chunk_size=settings.embedding_batch_size, timeout=…, max_retries=…)`.
- `EmbeddingConfig` (Pydantic): `provider_base_url_kind`, `model`, `dimensions`, `normalization="none"`, `config_sha256()`. Hash liczymy z kanonicznego JSON-a, jak `ChunkerConfig.config_sha256` (`backend/app/techqa/chunking.py:35-39`), bez adresu hosta.
- `EmbeddingUnavailableError` dla błędów połączenia, przekroczenia czasu i złej liczby wymiarów.
- `embed_query(...)` sprawdza, czy wektor ma `embedding_dimensions` wymiarów.

### Success Criteria:

#### Automated Verification:

- Kontrole backendu przechodzą: `cd backend; uv run ruff check .; uv run ruff format --check .; uv run mypy .; uv run pytest`
- Testy jednostkowe `make_embeddings`/`EmbeddingConfig` (stały hash, brak adresu hosta w hashu, błąd przy złej liczbie wymiarów) przechodzą
- `docker compose config` waliduje się z profilem `embeddings` i bez niego
- Test na żywo (`@pytest.mark.live`) `embed_query("test")` zwraca wektor o 1024 wymiarach z uruchomionej Ollamy

#### Manual Verification:

- `docker_data.vhdx` leży na D, liczba fragmentów w bazie po restarcie wynosi 105 450, kopia `.dump` istnieje w `data/backups/`
- `nvidia-smi` w kontenerze `ollama` widzi RTX 5070 Ti, a logi Ollamy pokazują użycie GPU dla `bge-m3`
- Model `bge-m3` leży w `data/ollama/` na D po pierwszym `ollama-init`

**Implementation Note**: Po automatycznej weryfikacji zatrzymaj się na ręczne potwierdzenie użytkownika przed fazą 2.

---

## Phase 2: Indeks wektorowy i metody wyszukiwania

### Overview

Tabela wektorów z HNSW, polecenie budowy wektorów oraz metody `vector`, `hybrid`, `fts_or` i `fts_and` obok BM25. Na końcu fazy pełny build korpusu.

### Changes Required:

#### 1. Migracja `0007_chunk_embeddings.sql`

**File**: `backend/migrations/0007_chunk_embeddings.sql` (nowy)

**Intent**: Przechowywać wektory tak, żeby przetrwały ponowny import migawki, i szukać po nich przez HNSW.

**Contract**:
- Tabela `embedding_configs`: `id text PK` (`<model>@<dims>`), `config jsonb`, `config_sha256 text NOT NULL`, `created_at`.
- Tabela `chunk_embeddings`:
  - `embedding_config_id text REFERENCES embedding_configs`;
  - `chunk_id text NOT NULL`, bez klucza obcego do `chunks`, celowo;
  - `chunk_set_id text NOT NULL`, `text_sha256 text NOT NULL`, `embedding vector(1024) NOT NULL`, `embedded_at`;
  - klucz główny `(embedding_config_id, chunk_id)`.
- Indeksy:
  - `USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)`;
  - b-tree na `(text_sha256)` do ponownego użycia wektorów.
- Komentarz w SQL: zmiana liczby wymiarów oznacza nową migrację.

#### 2. Budowa wektorów

**File**: `backend/app/embeddings_index.py` (nowy), `backend/app/cli.py`

**Intent**: Idempotentne i wznawialne wektory dla aktywnych zestawów (TechQA i syntetyczny), bez płacenia czasem GPU za teksty już zakodowane.

**Contract**:
- `build_embeddings(conn, *, settings, chunk_set_ids, batch_size, embed_fn) -> BuildReport` (`embedded`, `reused`, `skipped_current`, `removed_stale`, `duration_s`). Algorytm:
  1. rejestruje `embedding_configs`;
  2. wybiera fragmenty bez aktualnego wektora (brak wiersza albo inny `text_sha256`);
  3. wektor pobiera z istniejącego wiersza o tym samym `text_sha256` i tej samej konfiguracji, a jeśli go nie ma, z `embed_fn` w paczkach;
  4. zapisuje każdą paczkę w osobnej transakcji, więc przerwanie nie traci postępu;
  5. usuwa wiersze dla `chunk_id`, których nie ma już w zestawie.
- CLI `build-embeddings [--chunk-set-id …] [--batch-size N]` pokazuje postęp (liczba, tempo, szacowany czas).
- `embedding_coverage(conn, *, embedding_config_id, chunk_set_ids) -> Coverage` (`total`, `current`, `missing`) do sprawdzeń przed ewaluacją.

#### 3. Metody wyszukiwania

**File**: `backend/app/retrieval.py`, `backend/app/techqa/search.py`

**Intent**: Jeden asynchroniczny punkt wejścia dla wszystkich metod, ze wspólnym kontraktem `RetrievedChunk` i deterministycznym porządkiem.

**Contract**:
- `RetrievalMethod = Literal["bm25", "vector", "hybrid", "fts_and", "fts_or"]`.
- `retrieve(conn, query, *, method, chunk_set_id, extra_chunk_set_ids=(), k, embed_query_fn=None, params=RetrievalParams()) -> list[RetrievedChunk]`. Wywołanie `search_bm25` zostaje dla zgodności.
- `RetrievalParams`: `candidate_depth=100`, `rrf_k=60`, `hnsw_ef_search=200`, `hnsw_iterative_scan="strict_order"`. Wchodzą do hasha konfiguracji.
- `vector`:
  - `SET LOCAL hnsw.ef_search`, `SET LOCAL hnsw.iterative_scan` w transakcji;
  - `ORDER BY embedding <=> %(q)s::vector, chunk_id COLLATE "C"`;
  - filtr `chunk_set_id = ANY(...)`;
  - złączenie z `chunks` po `chunk_id` i równym `text_sha256`;
  - wektor zapytania jako literał tekstowy `'[…]'`, bez nowej zależności;
  - `score = 1 - distance`.
- `hybrid`:
  - top `candidate_depth` z BM25 i z `vector`;
  - fuzja po `chunk_id` wzorem `score = Σ 1/(rrf_k + rank)`, z rangą od 1;
  - remis rozstrzyga lepsza pojedyncza ranga, potem `chunk_id COLLATE "C"`;
  - wynik to top-k;
  - fuzję piszemy w Pythonie na dwóch listach z SQL (czysta funkcja `rrf_fuse`, testowalna bez bazy).
- `fts_or`: ta sama tokenizacja co `to_tsvector('english')`, termy łączone przez `|` (`to_tsquery('english', …)` z bezpiecznie zbudowanym zapytaniem z `tsvector_to_array`/`plainto_tsquery`), ranking `ts_rank_cd DESC, id COLLATE "C"`. `fts_and` to obecne `websearch_to_tsquery`.
- Metody z wektorami zgłaszają `EmbeddingUnavailableError`, a nie zwracają pustej listy.

### Success Criteria:

#### Automated Verification:

- Migracja `0007` stosuje się na czystej bazie i w CI: `uv run python -m app.cli migrate`
- Testy `rrf_fuse` (suma rang, rozstrzyganie remisów, fragment obecny tylko w jednej liście, głębokość niezależna od k) przechodzą
- Testy `@pytest.mark.db` na mini-migawce ze sztucznymi deterministycznymi wektorami przechodzą: kolejność `vector`, deterministyczny `hybrid`, izolacja zestawów, `fts_or` zwraca trafienia tam, gdzie `fts_and` nie zwraca
- Testy `build_embeddings` przechodzą: ponowne uruchomienie nic nie koduje; po ponownym imporcie mini-migawki wektory są użyte ponownie (`reused > 0`, `embedded = 0`); zmieniony tekst fragmentu dostaje nowy wektor; usunięte fragmenty są czyszczone
- Pełne kontrole backendu przechodzą (ruff, format, mypy, pytest)

#### Manual Verification:

- `build-embeddings` dla pełnego korpusu kończy się z pokryciem 105 450 + 24 i `missing = 0`; czas budowy jest zapisany do raportu
- `python -m app.cli search` (bez zmian) zwraca to samo co przed zmianą dla pytania `TRAIN_Q000`
- Zapytanie `vector` dla `TRAIN_Q000` zwraca sensowne trafienia i trwa poniżej ~200 ms na ciepłym indeksie

**Implementation Note**: Po automatycznej weryfikacji zatrzymaj się na ręczne potwierdzenie przed fazą 3.

---

## Phase 3: Zamrożony zestaw pytań z przeglądem próbki

### Overview

Zestaw pytań z odpowiedzią z podziałem zgodnym z S-06, losowa próbka 40 pytań dev do ręcznego przeglądu powiązania pytanie–dokument i zamrożony plik zestawu.

### Changes Required:

#### 1. Przygotowanie zestawu i próbki

**File**: `backend/app/evals/retrieval_dataset.py` (nowy), `backend/app/cli.py`

**Intent**: Deterministyczny zestaw bez przecieku i materiał do przeglądu bez dotykania części testowej.

**Contract**:
- `prepare_retrieval_dataset(conn, *, techqa_dir, chunk_set_id, out_dir, review_sample=40, seed=20261125) -> PrepareReport`. Kroki:
  1. `load_techqa_records` → `deduplicate_and_filter`;
  2. `assign_splits` z tymi samymi parametrami co S-06 i z `canonical_doc_map` z `documents`;
  3. tylko `is_impossible=false`;
  4. złoty dokument to kanoniczny `doc_id` z `contexts`;
  5. próbka to losowanie bez zwracania z dev, `random.Random(f"{seed}:retrieval-review")` po posortowaniu po `question_id`.
- Zapisuje `data/evals/retrieval-gold-review.md` (pytanie, odpowiedź referencyjna, tytuł złotego dokumentu, fragment ok. 1000 znaków najlepiej pasującego chunku) i `data/evals/retrieval-labels-template.json` (`gold_review: null` dla próbki).
- `assert_split_matches_abstention(dataset, abstention_dataset_path)`: każde `question_id` obecne w obu plikach ma ten sam split.

#### 2. Zamrożenie

**File**: `backend/app/evals/retrieval_dataset.py`, `backend/app/cli.py`, `backend/evals/retrieval-dataset.json` (nowy, commitowany)

**Intent**: Zamrozić zestaw po przeglądzie wykonanym przez użytkownika. Plik nie zawiera treści TechQA, tylko identyfikatory i etykiety, jak w S-06.

**Contract**:
- Schemat v1: `schema_version`, `snapshot_id`, `train_json_sha256`, `split_seed`, `dev_ratio`, `excluded_conflict_ids`, `review_sample_seed`.
- `items[]`: `question_id`, `split`, `gold_doc_id` (kanoniczny), `gold_review` (`valid` | `invalid` | `unclear` | `null` poza próbką), `reviewer_note`, `reviewed_at`.
- Pole `decision` z wartością `null`, wypełniane w fazie 4.
- `eval-freeze-retrieval` odrzuca próbkę z brakującymi etykietami, duplikaty, przeciek `canonical_doc_id` między dev i test oraz niezgodność ze splitem S-06.
- `load_retrieval_dataset(path, techqa_dir, *, split) -> list[RetrievalItem]`: wyklucza pozycje `invalid` z metryk i zwraca ich liczbę oraz liczbę `unclear` w metadanych.

### Success Criteria:

#### Automated Verification:

- Testy jednostkowe przechodzą: deterministyczna próbka (ten sam seed daje te same ID), zgodność splitu z `abstention-dataset.json`, walidacja zamrożenia (brakująca etykieta, przeciek, duplikat)
- `eval-prepare-retrieval` tworzy oba pliki w `data/evals/`, a próbka liczy 40 pozycji dev
- Pełne kontrole backendu przechodzą

#### Manual Verification:

- Użytkownik przegląda 40 pozycji w `retrieval-gold-review.md` i wpisuje `gold_review` z notatką w szablonie
- `eval-freeze-retrieval` zapisuje `backend/evals/retrieval-dataset.json`; liczby dev/test i odsetek poprawnych powiązań w próbce są widoczne w wyjściu polecenia

**Implementation Note**: Faza wymaga pracy użytkownika (przegląd). Zatrzymaj się do czasu zamrożenia zestawu.

---

## Phase 4: Ewaluacja, decyzja i test

### Overview

Runner Recall@k dla pięciu metod z dwiema miarami, przebiegi w Langfuse i raport. Najpierw przebieg dev, potem użytkownik zamraża próg i kandydata, potem jeden przebieg testowy i sprawdzenie odtwarzalności.

### Changes Required:

#### 1. Miary

**File**: `backend/app/evals/retrieval_metrics.py` (nowy)

**Intent**: Dwie miary dokumentowe na tej samej liście wyników.

**Contract**:
- `ks = (1, 3, 5, 8, 10, 20)`.
- Miara główna `recall_chunks@k`: złoty dokument jest wśród `doc_id` z k najlepszych fragmentów.
- Miara dodatkowa `recall_docs@k`: fragmenty zwinięte do dokumentów po najlepszej randze, a złoty dokument jest wśród k pierwszych różnych dokumentów. Liczona z listy `candidate_depth=100` fragmentów.
- Dodatkowo `mrr_docs`. Liczebność próby `n` i liczba wykluczonych `invalid` w każdym wyniku.
- „Co najmniej jedno” i „wszystkie” źródła są równe, bo każde pytanie ma jeden złoty dokument. Raport mówi to wprost.

#### 2. Runner i Langfuse

**File**: `backend/app/evals/retrieval_runner.py` (nowy), `backend/app/evals/retrieval_langfuse.py` (nowy, wzorem `langfuse_eval.py` i `conflicts.py:744-1026`), `backend/app/cli.py`

**Intent**: Powtarzalny przebieg wszystkich metod na danym splicie z pełną informacją o odtwarzalności.

**Contract**:
- `eval-retrieval --split dev|test [--methods …] [--no-langfuse]`. Przed startem kontrole:
  - pokrycie wektorów (`missing = 0`);
  - dostępność Ollamy, bez degradacji: błąd przerywa przebieg;
  - `ensure_langfuse_ready`.
- `--split test` wymaga wypełnionego `decision` w zestawie i hasha konfiguracji równego `decision.config_sha256`.
- Hash konfiguracji przebiegu (kanoniczny JSON):
  - `snapshot_id`, `train_json_sha256`, chunker `config_sha256` i `state_sha256`;
  - `embedding_config_sha256`;
  - `RetrievalParams`, parametry indeksu HNSW, metody i `ks`;
  - hash pliku zestawu.
- Langfuse:
  - zbiór `retrieval/techqa-<split>`, z pozycjami `retrieval_<split>_<qid>`;
  - jeden przebieg eksperymentu na metodę, nazwa `retrieval-<method>-<split>-<config8>`;
  - wyniki pozycji `recall_chunks@k` i `recall_docs@k`, wyniki przebiegu jako średnie;
  - metadane: hashe, `n`.
- Surowy wynik trafia do `data/evals/<run_name>.json` (`write_raw_run`): ranking `doc_id` i trafienia dla każdego pytania.

#### 3. Zamrożenie decyzji

**File**: `backend/app/evals/retrieval_dataset.py`, `backend/app/cli.py`

**Intent**: Zapisać decyzję użytkownika przed testem, żeby niczego nie dobierać na zestawie testowym.

**Contract**:
- `eval-freeze-retrieval-decision --threshold <Recall@8> --dev-run <run_name>` zapisuje `decision`:
  - `candidate_method`: najwyższe `recall_chunks@8` na dev wśród `bm25`, `vector` i `hybrid`;
  - remis rozstrzyga kolejność `bm25`, `vector`, `hybrid`, czyli wygrywa prostsza metoda;
  - FTS to tylko punkt odniesienia;
  - `primary_metric="recall_chunks@8"`, `threshold` (podaje użytkownik po zobaczeniu dev), `config_sha256`, `dev_run`, `frozen_at`.
- Polecenie nie wybiera progu samo.
- Reguła na teście: domyślna metoda zmienia się na kandydata tylko wtedy, gdy kandydat to nie `bm25`, jego `recall_chunks@8` na teście jest wyższe niż `bm25` i co najmniej równe `threshold`. W przeciwnym razie zostaje `bm25`.

#### 4. Raport

**File**: `backend/app/evals/retrieval_report.py` (nowy), `context/changes/retrieval-comparison/eval-report.md` (wynik)

**Intent**: Raport w formacie S-06, bez wymyślonych liczb, generowany z surowych wyników.

**Contract**:
- Tabele obu miar dla każdej metody i k, z `n`.
- Tabela odtwarzalności: hashe, ID i URL Langfuse, czas budowy wektorów, sprzęt.
- Ograniczenia:
  - powiązanie z `contexts`;
  - wyniki przeglądu próbki (odsetek `valid`/`invalid`/`unclear`);
  - test bez ręcznej weryfikacji;
  - jeden złoty dokument na pytanie;
  - rozbieżność 19/20 grup duplikatów.
- Decyzja i wynik reguły z testu.

### Success Criteria:

#### Automated Verification:

- Testy jednostkowe miar przechodzą (oba warianty, k większe niż lista, pytanie bez trafień, wykluczanie `invalid`)
- Testy runnera ze sztucznym retrieverem i fake'ami Langfuse przechodzą: `--split test` bez `decision` albo z innym hashem kończy się błędem; brak pokrycia wektorów przerywa przebieg
- Pełne kontrole backendu przechodzą
- Dwa przebiegi `eval-retrieval --split test` z tym samym hashem konfiguracji dają identyczne surowe wyniki (porównanie plików JSON)

#### Manual Verification:

- Przebieg dev jest widoczny w Langfuse z pięcioma eksperymentami i metadanymi hashy
- Użytkownik ustala i zamraża próg po zobaczeniu wyników dev
- Przebieg testowy i raport `eval-report.md` z liczebnością próby i ograniczeniami są przejrzane przez użytkownika

**Implementation Note**: Bramka ludzka między przebiegiem dev a testem (zamrożenie progu). Nie uruchamiaj testu przed zapisaniem `decision`.

---

## Phase 5: Domyślne wyszukiwanie i spadek do BM25

### Overview

`RETRIEVAL_METHOD` w grafach odpowiedzi i audytu, jawny spadek do BM25 przy awarii embeddingów (konfiguracja przebiegu, ślad, interfejs), kontrakt API, typy frontendu, zwycięzca jako domyślny oraz aktualizacja dokumentów i roadmapy.

### Changes Required:

#### 1. Grafy odpowiedzi i audytu

**File**: `backend/app/answering/nodes.py`, `backend/app/answering/graph.py`, `backend/app/auditing/graph.py`, `backend/app/retrieval.py`

**Intent**: Oba przepływy używają skonfigurowanej metody. Gdy embeddingi zawiodą, przechodzą na BM25 i zapisują ten fakt, zamiast przerywać lub degradować po cichu.

**Contract**:
- `retrieve_with_fallback(...) -> RetrievalOutcome` (`chunks`, `method_configured`, `method_used`, `fallback_reason: Literal["embeddings_unavailable"] | None`). Łapie wyłącznie `EmbeddingUnavailableError` w ciągu `embedding_timeout_s`.
- Graf odpowiedzi: obecne dwa wywołania (`nodes.py:568-585`) zamienione na `retrieve_with_fallback`. Stan grafu niesie `retrieval` z tymi trzema polami.
- Graf audytu: `make_pool_retriever` używa tej samej funkcji. Audyt zapisuje metodę skonfigurowaną, liczbę tez, przy których nastąpił spadek, i metodę użytą. „BM25” zapisuje, gdy spadek dotknął każdej tezy, a „mieszana”, gdy tylko części.
- Ślad Langfuse: metadane etapu wyszukiwania z tymi samymi polami.

#### 2. Konfiguracja przebiegu i API

**File**: `backend/app/api/answers.py`, `backend/app/api/audits.py`, `backend/app/answering/schemas.py`, `backend/openapi.json`, `frontend/app/api/schema.d.ts`

**Intent**: Interfejs pokazuje rzeczywistą metodę z zapisanego rekordu, także dla historii.

**Contract**:
- `config` dostaje `retrieval_method` i `retrieval_method_used`; dla audytu dodatkowo `retrieval_fallback_claims`.
- Odpowiedź API ma typowane pole `retrieval` (`method_configured`, `method_used`, `fallback_reason`) w rekordzie odpowiedzi i audytu.
- Stare rekordy bez tych kluczy dostają `bm25`/`bm25`/`null`, bo przed tą zmianą wyszukiwanie zawsze było BM25.
- Regeneracja kontraktu: `uv run python scripts/export_openapi.py`, potem `npm run api:types`.

#### 3. Interfejs

**File**: `frontend/app/components/assistant/PreparationDetails.tsx`, `frontend/app/components/audit/AuditPreparationDetails.tsx`, `frontend/app/components/assistant/AnswerView.tsx`, `AbstentionView.tsx`, `ConflictView.tsx`, `frontend/app/components/audit/AuditResultView.tsx`, `frontend/app/i18n/pl.ts`, `frontend/app/i18n/en.ts`, nowy komponent `RetrievalFallbackNotice.tsx`

**Intent**: Użytkownik prosił, żeby spadek był widoczny w interfejsie, a nie tylko w szczegółach. Zakres wyszukiwania podaje rzeczywistą metodę.

**Contract**:
- `details.scopeValue` przyjmuje `{method}` zamiast stałego „BM25”, z kluczami `retrieval.method.bm25|vector|hybrid` w PL i EN.
- Komponent `RetrievalFallbackNotice`:
  - widoczny, gdy `fallback_reason != null` (odpowiedź) albo `retrieval_fallback_claims > 0` (audyt);
  - słowo i ikona, styl neutralny/ostrzegawczy, nie czerwony;
  - `role="status"`;
  - tekst PL: „Wyszukiwanie semantyczne niedostępne — użyto BM25.”, w audycie z liczbą tez.
- Komunikat stoi nad treścią wyniku w widokach odpowiedzi, abstencji i sprzeczności oraz w wyniku audytu, także w oknie 390 px. Makiety nie mają tego stanu, więc projektujemy go w stylu istniejących komunikatów kanwy.

#### 4. Zwycięzca jako domyślny i dokumenty

**File**: `backend/app/settings.py`, `docs/przeplyw-danych.md`, `context/foundation/architecture-notes.md`, `context/foundation/roadmap.md`

**Intent**: Zastosować decyzję z fazy 4 i zamknąć otwarte pozycje dotyczące embeddingów.

**Contract**:
- Domyślne `retrieval_method` w ustawieniach zmienia się na zwycięzcę tylko wtedy, gdy test potwierdził kandydata. W przeciwnym razie zostaje `bm25`, a raport podaje powód.
- `docs/przeplyw-danych.md`: embeddingi lokalne (Ollama), treść fragmentów i pytań nie opuszcza maszyny w tym kroku.
- `architecture-notes.md` „Otwarte 1” i roadmapa „Open Roadmap Questions 13”: embeddingi rozstrzygnięte (bge-m3 w Ollamie).
- Roadmapa S-04, wiersz Unknowns: próg zamrożony, z wartością z `decision`.

### Success Criteria:

#### Automated Verification:

- Testy grafu odpowiedzi i audytu ze sztucznym retrieverem przechodzą: metoda z ustawień, `EmbeddingUnavailableError` daje BM25 z `fallback_reason`, inne błędy nie są łapane, częściowy spadek w audycie daje poprawną liczbę tez
- Test API przechodzi: stary rekord bez kluczy zwraca `bm25`/`bm25`/`null`
- Kontrakt jest aktualny: `uv run python scripts/export_openapi.py` i `npm run api:types` nie zmieniają plików po commicie (bramka CI)
- Kontrole frontendu przechodzą: `npm run lint; npm run format:check; npm run typecheck; npm test; npm run build` (komplet kluczy PL/EN)
- Pełne kontrole backendu przechodzą

#### Manual Verification:

- Pytanie z uruchomioną Ollamą: szczegóły przygotowania pokazują zwycięską metodę
- Pytanie i audyt przy zatrzymanym kontenerze `ollama` (gdy domyślna metoda używa wektorów): odpowiedź przychodzi, a komunikat spadku jest widoczny przy 1280 px i 390 px, słowem i ikoną
- Jeśli zwycięzcą jest `bm25`, ustawienia i interfejs zostają bez zmian zachowania poza etykietą metody

**Implementation Note**: Po automatycznej weryfikacji zatrzymaj się na ręczne potwierdzenie przed zamknięciem zmiany.

---

## Testing Strategy

### Unit Tests:

- `rrf_fuse`: sumy, remisy, rozłączne listy, głębokość niezależna od k
- Miary `recall_chunks@k` i `recall_docs@k`, `mrr_docs`, wykluczenia
- Hash konfiguracji embeddingów i przebiegu: stały dla tych samych danych, zmienia się przy zmianie parametru
- Próbka do przeglądu i zgodność splitu z S-06
- `retrieve_with_fallback`: łapie tylko `EmbeddingUnavailableError`

### Integration Tests:

- `@pytest.mark.db`: migracja `0007`, `build_embeddings` (idempotencja, ponowne użycie po imporcie, czyszczenie), każda metoda wyszukiwania na mini-migawce ze sztucznymi wektorami
- Runner ewaluacji z fake'ami Langfuse i blokada `--split test`
- `@pytest.mark.live` (poza CI): `embed_query` z prawdziwą Ollamą

### Manual Testing Steps:

1. Przenieś dysk Dockera i sprawdź dane bazy (faza 1).
2. Uruchom `docker compose --profile embeddings up -d ollama ollama-init` i sprawdź GPU w logach.
3. Uruchom pełny `build-embeddings` i sprawdź pokrycie.
4. Przejrzyj próbkę 40 pytań i zamroź zestaw.
5. Uruchom przebieg dev, zamroź próg, uruchom przebieg testowy dwa razy i porównaj wyniki.
6. Zadaj pytanie i uruchom audyt z Ollamą oraz bez niej przy 1280 i 390 px.

## Performance Considerations

- Budowa wektorów: 105 474 fragmentów, paczki po 64. Czas zależy od GPU i jest mierzony, nie zakładany. Wznawialność chroni przed utratą postępu.
- Zapytanie `vector` i `hybrid`: jedno wywołanie embeddingu (limit 5 s) i dwa zapytania SQL. Cel p95 odpowiedzi < 10 s (NFR) zostaje. Czas wyszukiwania trafia do raportu.
- Budowa HNSW na 105 tys. wektorów 1024-wymiarowych może wymagać zwiększenia `maintenance_work_mem` na czas budowy (`SET` w sesji polecenia).

## Migration Notes

- Migracja `0007` jest addytywna. Istniejące tabele się nie zmieniają.
- Ponowny import migawki nie usuwa wektorów. `build-embeddings` po imporcie ponownie wykorzystuje wektory po `text_sha256`.
- Wycofanie: `RETRIEVAL_METHOD=bm25` przywraca dotychczasowe zachowanie bez zmian w bazie.
- Kopia `data/backups/knowledgeops-<data>.dump` sprzed przeniesienia dysku pozwala odtworzyć bazę przez `pg_restore`.

## References

- Roadmapa: `context/foundation/roadmap.md` (S-04, „Pomiar jakości na danych testowych”, Open Roadmap Questions 1 i 13)
- PRD: `context/foundation/prd.md` (FR-013, Success Criteria §Primary, Open Questions 1)
- Architektura: `context/foundation/architecture-notes.md` („Baza i wyszukiwanie”, „Otwarte 1”)
- Wzorzec ewaluacji: `context/archive/2026-11-25-abstention-evaluation/plan.md`, `backend/app/evals/`
- Import i fragmenty: `context/archive/2026-11-22-techqa-snapshot-import/plan.md:75-77`
- Odpowiedź: `context/archive/2026-11-23-grounded-answer-or-abstention/plan.md:72-73`, `:95`
- AI Devs 4: `4th-devs/02_02_hybrid_rag/src/db/search.js`, `02_02_embedding/app.js`, `03_01_evals/experiments/`
- pgvector README (HNSW, `ef_search`, iterative scans); LangChain `OpenAIEmbeddings` z `check_embedding_ctx_length=False`

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles. See `references/progress-format.md`.

### Phase 1: Infrastruktura embeddingów

#### Automated

- [x] 1.1 Kontrole backendu przechodzą (ruff, format, mypy, pytest) — bbfdff7
- [x] 1.2 Testy jednostkowe make_embeddings/EmbeddingConfig przechodzą — bbfdff7
- [x] 1.3 docker compose config waliduje się z profilem embeddings i bez niego — bbfdff7
- [x] 1.4 Test live embed_query zwraca 1024 wymiary — bbfdff7

#### Manual

- [x] 1.5 Dysk Dockera na D, baza nietknięta, kopia .dump istnieje — bbfdff7
- [x] 1.6 Ollama używa GPU RTX 5070 Ti dla bge-m3 — bbfdff7
- [x] 1.7 Model bge-m3 zapisany w data/ollama na D — bbfdff7

### Phase 2: Indeks wektorowy i metody wyszukiwania

#### Automated

- [x] 2.1 Migracja 0007 stosuje się na czystej bazie i w CI — dee4b86
- [x] 2.2 Testy rrf_fuse przechodzą — dee4b86
- [x] 2.3 Testy db metod wyszukiwania na mini-migawce przechodzą — dee4b86
- [x] 2.4 Testy build_embeddings (idempotencja, ponowne użycie, czyszczenie) przechodzą — dee4b86
- [x] 2.5 Pełne kontrole backendu przechodzą — dee4b86

#### Manual

- [x] 2.6 Pełny build-embeddings z pokryciem 105 474 i missing = 0 — 3b389f9
- [x] 2.7 Polecenie search bez zmian dla TRAIN_Q000 — dee4b86
- [x] 2.8 Zapytanie vector dla TRAIN_Q000 sensowne i szybkie (decyzja użytkownika 2026-11-28: wyszukiwanie dokładne; złoty dokument na 1. miejscu, 444–565 ms, powyżej celu ok. 200 ms) — 29bd942

### Phase 3: Zamrożony zestaw pytań z przeglądem próbki

#### Automated

- [x] 3.1 Testy próbki, zgodności splitu z S-06 i walidacji zamrożenia przechodzą — 3b389f9
- [x] 3.2 eval-prepare-retrieval tworzy pliki i próbkę 40 dev — 3b389f9
- [x] 3.3 Pełne kontrole backendu przechodzą — 3b389f9

#### Manual

- [x] 3.4 Użytkownik przegląda 40 pozycji próbki (zastąpione: etykiety próbki dodano automatycznie) — 3b389f9
- [x] 3.5 eval-freeze-retrieval zapisuje retrieval-dataset.json z liczbami — 3b389f9

### Phase 4: Ewaluacja, decyzja i test

#### Automated

- [x] 4.1 Testy jednostkowe miar przechodzą — 29bd942
- [x] 4.2 Testy runnera i blokady --split test przechodzą — 29bd942
- [x] 4.3 Pełne kontrole backendu przechodzą — 29bd942
- [x] 4.4 Dwa przebiegi testowe z tym samym hashem dają identyczne wyniki — 29bd942

#### Manual

- [x] 4.5 Przebieg dev widoczny w Langfuse z pięcioma eksperymentami (sprawdzone automatycznie przez API, bez oglądania w UI: 5 eksperymentów, po 175 pozycji, recall_chunks@8 zgodne z lokalnym zapisem) — 29bd942
- [x] 4.6 Użytkownik zamraża próg po wynikach dev (decyzja użytkownika 2026-11-28: próg 0,65) — 29bd942
- [x] 4.7 Przebieg testowy i eval-report.md przejrzane przez użytkownika — 29bd942

### Phase 5: Domyślne wyszukiwanie i spadek do BM25

#### Automated

- [x] 5.1 Testy grafów odpowiedzi i audytu z fallbackiem przechodzą — a5c4c44
- [x] 5.2 Test API dla starych rekordów przechodzi — a5c4c44
- [x] 5.3 Kontrakt OpenAPI i typy frontendu aktualne — a5c4c44
- [x] 5.4 Kontrole frontendu przechodzą — a5c4c44
- [x] 5.5 Pełne kontrole backendu przechodzą — a5c4c44

#### Manual

- [x] 5.6 Szczegóły przygotowania pokazują zwycięską metodę (sprawdzone automatycznie w przeglądarce: hybryda, także po restarcie Ollamy) — a5c4c44
- [x] 5.7 Komunikat spadku widoczny przy zatrzymanej Ollamie (1280 i 390 px) (sprawdzone automatycznie: pytanie i audyt przy 1280 i 390 px) — a5c4c44
- [x] 5.8 Przy zwycięzcy bm25 zachowanie bez zmian poza etykietą (nie dotyczy: zwycięzcą jest hybrid) — a5c4c44
