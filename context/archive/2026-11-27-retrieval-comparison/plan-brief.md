# Porównanie wyszukiwania: BM25, wektory, hybryda — Plan Brief

> Full plan: `context/changes/retrieval-comparison/plan.md`

## What & Why

Etap S-04 (FR-013, kryterium Primary: Recall@k hybrydy > leksykalnego). Dodajemy lokalne embeddingi i indeks wektorowy, a potem mierzymy na zamrożonym zestawie pytań TechQA, czy wektory albo hybryda znajdują właściwy dokument częściej niż BM25. Wynik zmierzony uczciwie (dev wybiera, test potwierdza) decyduje o domyślnym wyszukiwaniu odpowiedzi i audytu.

## Starting Point

Odpowiedź i audyt szukają dziś wyłącznie przez BM25 (`backend/app/retrieval.py:185`) w 105 450 fragmentach. pgvector jest zainstalowany, ale nie ma ani wektorów, ani klienta embeddingów. Z S-06 zostały gotowe elementy: deduplikacja, podział dev/test bez przecieku, hashe, eksperymenty Langfuse i format raportu.

## Desired End State

Ollama z bge-m3 działa na GPU w Compose, a wszystkie dane leżą na dysku D. Operator buduje wektory jednym wznawialnym poleceniem i uruchamia porównanie pięciu metod z raportem Recall@k (liczebność próby, hashe, ograniczenia). Odpowiedź i audyt używają potwierdzonego zwycięzcy. Gdy Ollama nie działa, oba przepływy spadają do BM25 i interfejs mówi o tym wprost.

## Key Decisions Made

| Decision | Choice | Why (1 sentence) |
| --- | --- | --- |
| Model embeddingów | bge-m3 (1024 wym.) w Ollamie, GPU, profil Compose `embeddings`, zmienne `EMBEDDING_*` | Zero kosztów i dane nie opuszczają maszyny (RTX 5070 Ti, 16 GB); czat zostaje przy Gemini. |
| Dysk | Dane Dockera przeniesione na D (agent, po kopii `pg_dump` i ponownym potwierdzeniu); modele w `./data/ollama` | Wymóg użytkownika: instalacje tylko na D. |
| Przechowywanie wektorów | `chunk_embeddings` z kluczem `(konfiguracja, chunk_id)` i `text_sha256`, bez kaskady z `chunks`; HNSW cosine | Ponowny import migawki nie kasuje 105 tys. wektorów. |
| Złote dokumenty | `contexts` + ręczny przegląd losowej próbki 40 pytań dev | Ocena szumu etykiet bez dotykania testu; ograniczenie testu opisane jawnie. |
| Recall@k | Główna: złoty dok. wśród dokumentów top-k fragmentów (k=8); dodatkowa: top-k różnych dokumentów; k ∈ {1,3,5,8,10,20} | Mierzy to, co model naprawdę dostaje, plus standardowy ranking. |
| Hybryda | RRF K=60, 100 kandydatów na metodę, remis: lepsza ranga, potem id; bez strojenia | Brak doboru parametrów; głębokość niezależna od k. |
| Wybór zwycięzcy | Dev wybiera kandydata (Recall@8), użytkownik zamraża próg, test potwierdza; zmiana tylko, gdy kandydat > BM25 i ≥ próg; remis → BM25 | Zgodnie z zasadą „nie dobieramy na teście”. |
| Linia bazowa FTS | FTS-AND (obecne) i FTS-OR | Pokazuje stratę obecnego zapytania i daje uczciwe porównanie. |
| Awaria embeddingów | Odpowiedź i audyt: jawny spadek do BM25 zapisany w config i śladzie + komunikat w UI; ewaluacja: błąd | Demo działa bez GPU, a interfejs mówi prawdę. |

## Scope

**In scope:**
- Usługa Ollama z GPU i automatycznym pobraniem modelu, przeniesienie dysku Dockera na D
- Migracja `0007`, polecenie `build-embeddings`, metody `vector`, `hybrid`, `fts_or`, `fts_and`
- Zamrożony `backend/evals/retrieval-dataset.json` (split zgodny z S-06, przegląd próbki)
- `eval-retrieval`, zamrożenie decyzji, Langfuse, `eval-report.md`
- `RETRIEVAL_METHOD`, spadek do BM25, pole `retrieval` w API, komunikat w UI (PL/EN)

**Out of scope:**
- Reranking, chunking, cache (S-12–S-14); kilka modeli embeddingów
- Strojenie hybrydy; ręczna weryfikacja części testowej
- Ollama w CI (testy na sztucznych wektorach); magazyny wektorowe LangChain

## Architecture / Approach

Ollama (`/v1/embeddings`) ← `OpenAIEmbeddings(check_embedding_ctx_length=False)` → `chunk_embeddings` (pgvector HNSW). Jeden asynchroniczny `retrieve(method=…)` zwraca `RetrievedChunk` dla każdej metody. Hybryda łączy dwie listy SQL w czystej funkcji `rrf_fuse`. Ewaluacja wykorzystuje warstwę danych S-06 i zapisuje przebiegi w Langfuse. Grafy odpowiedzi i audytu wołają `retrieve_with_fallback`, który zwraca też metodę użytą. API i UI pokazują tę metodę z zapisanego rekordu.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| --- | --- | --- |
| 1. Infrastruktura embeddingów | Docker na D, Ollama GPU z bge-m3, `EMBEDDING_*`, klient | Przeniesienie ~55 GB i dane bazy (kopia przed) |
| 2. Indeks i metody | `chunk_embeddings` + HNSW, `build-embeddings`, vector/hybrid/FTS-OR, pełny build | Czas budowy i pamięć HNSW |
| 3. Zamrożony zestaw | Split zgodny z S-06, przegląd 40 pytań dev, zamrożenie | Wymaga przeglądu użytkownika |
| 4. Ewaluacja i decyzja | Recall@k (2 miary), Langfuse, próg przed testem, raport | Przeciek, jeśli test uruchomiony przed decyzją (blokada w CLI) |
| 5. Domyślne wyszukiwanie | `RETRIEVAL_METHOD`, spadek do BM25, API + UI, docs | Częściowy spadek w audycie (per teza) |

**Prerequisites:** S-01 (fragmenty), S-06 (`abstention-dataset.json`, warstwa ewaluacji); sterownik NVIDIA i runtime `nvidia` w Docker Desktop (sprawdzone); ~10 GB wolnego miejsca na D; klucze Langfuse w `.env`.
**Estimated effort:** ~4–6 sesji w 5 fazach, plus czas budowy wektorów i dwie bramki użytkownika (przegląd próbki, próg).

## Open Risks & Assumptions

- Złoty dokument z `contexts` może być błędny lub niejedyny; próbka dev daje tylko oszacowanie szumu, a test nie jest weryfikowany ręcznie.
- HNSW jest przybliżony; powtarzalność dotyczy tego samego zbudowanego indeksu i ustawień zapisanych w hashu.
- Profil podaje 19 grup duplikatów, kod liczy 20; raport opisuje rozbieżność.
- Hybryda może nie pokonać BM25 — wtedy domyślne zostaje BM25 i to jest prawidłowy wynik.

## Success Criteria (Summary)

- Raport Recall@k dla BM25, wektorów, hybrydy, FTS-AND i FTS-OR z liczebnością próby, hashami i ograniczeniami, z przebiegami w Langfuse; ponowny przebieg z tym samym hashem daje ten sam wynik.
- Domyślne wyszukiwanie odpowiedzi i audytu to metoda potwierdzona na teście (albo BM25 z uzasadnieniem).
- Bez Ollamy aplikacja dalej odpowiada, a interfejs pokazuje słowem i ikoną, że użyto BM25.
