---
date: 2026-11-29T14:42:46+01:00
researcher: Lukocu (z Claude Code)
git_commit: aa2861442c265ad5a4a00d31463128004d4eb3e7
branch: main
repository: KnowledgeOps
topic: "S-12 chunking-experiment: co istnieje, co trzeba zmienić, żeby porównać strategie chunkingu"
tags: [research, chunking, retrieval, evals, techqa, embeddings, citations]
status: complete
last_updated: 2026-11-29
last_updated_by: Lukocu (z Claude Code)
---

# Research: eksperyment ze strategiami chunkingu (S-12)

**Date**: 2026-11-29T14:42:46+01:00
**Researcher**: Lukocu (z Claude Code)
**Git Commit**: aa28614
**Branch**: main
**Repository**: KnowledgeOps

## Research Question

`change.md` nie zawiera pytania, więc zakres wzięto z roadmapy S-12 (`context/foundation/roadmap.md:412-432`): operator buduje alternatywne zestawy fragmentów oznaczone hashem migawki i konfiguracji. Warianty to okna znakowe z nakładaniem, separatory, kontekst dopisany przez LLM i granice tematów. Na tym samym zestawie pytań porównuje Recall@k, jakość cytatów, liczbę tokenów i koszt, a potem zapisuje uzasadnioną decyzję o strategii domyślnej.

Pytania badawcze:
1. Jak działa i jest zapisany obecny chunking?
2. Czy schemat, import, wyszukiwanie i embeddingi pozwalają trzymać kilka zestawów fragmentów obok siebie?
3. Którą część harnessu ewaluacji można użyć ponownie dla Recall@k, jakości cytatów, tokenów i kosztu, a czego brakuje?
4. Jak przykład z kursu `02_02_chunking` ma się do stosu i ograniczeń projektu, zwłaszcza zasady „kontekst z LLM nie trafia do cytatu”?

## Summary

- **Bazowy chunker `sections-v1` jest własny i nie korzysta z LangChain.** Łączy sekcje TechQA do 1500 znaków z nakładaniem 150 znaków i separatorami `\n\n` oraz `\n` (`backend/app/techqa/chunking.py:16-25`). Zapisuje offsety do znormalizowanego tekstu dokumentu (`chunking.py:198-233`). Hash konfiguracji to SHA-256 kanonicznego JSON z polami `ChunkerConfig` (`chunking.py:35-39`). Korpus: 105 450 fragmentów, mediana 3 na dokument (`context/archive/2026-11-22-techqa-snapshot-import/import-report.md`). `langchain-text-splitters` nie jest zależnością. W `backend/pyproject.toml` jest tylko `langchain-openai`, choć `architecture-notes.md` przewiduje splittery LangChain do tego eksperymentu.
- **Schemat i wyszukiwanie obsługują wiele zestawów, import nie.**
  - Identyfikatory `chunk_sets`, `chunks` i `chunk_embeddings` zawierają `chunk_set_id`.
  - BM25, FTS i wyszukiwanie wektorowe filtrują po `chunk_set_ids`.
  - `import_snapshot` usuwa wszystkie zestawy, dokumenty i wiersz migawki (`backend/app/techqa/importer.py:325-339`). Komentarz w kodzie mówi wprost, że przy S-12 trzeba to zawęzić do jednego zestawu.
  - Każde wywołanie w CLI i w ustawieniach tworzy `ChunkerConfig()` z wartościami domyślnymi (`backend/app/cli.py:231,253,300,460,829`; `backend/app/settings.py:80,86`). Nie da się więc wybrać wariantu.
- **Etykiety złote są na poziomie dokumentu** (`gold_doc_id`). Pozostają ważne po zmianie chunkingu (`backend/app/evals/retrieval_metrics.py:80-83`). Główna metryka `recall_chunks@8` zależy jednak od rozmiaru fragmentu: 8 fragmentów po 500 znaków to inny budżet kontekstu niż 8 po 1500. `recall_docs@k` nie ma tej zależności.
- **Bramka testowa zablokuje przebieg testowy każdego nowego wariantu.** Inny zestaw fragmentów oznacza inny `config_sha256` niż ten w zamrożonej decyzji (`backend/app/evals/retrieval_runner.py:170-185`). Decyzji nie da się nadpisać. Do tego obecny plik zestawu pytań i tak nie przejdzie porównania hasha (`context/archive/2026-11-27-retrieval-comparison/eval-report.md:172`). Eksperyment potrzebuje własnej reguły użycia testu.
- **Jakość cytatów i tokeny mierzy tylko ewaluacja odpowiedzi.** Służą do tego niezmienniki cytatów, sędzia `citation_support` i suma tokenów na pytanie. Ta ewaluacja działa na znacznie mniejszym zestawie, a tokenów nie agreguje się w raporcie. Kosztu w walucie nie liczy nic w `backend/app/`.
- **Kontekst z LLM musi leżeć poza `chunks.text`.** `quote_check` szuka cytatu w `chunk.text` (`backend/app/answering/nodes.py:138-155`), a okno dowodu tnie `documents.text` po offsetach. Kontekst dopisany do `text` byłby cytowalny i zepsułby offsety.

## Detailed Findings

### 1. Obecny chunker i jego zapis

- `ChunkerConfig` ma pola `variant="sections-v1"`, `max_chars=1500`, `overlap_chars=150`, `heading_pattern` (regex nagłówków WIELKIMI literami) i `normalizer=norm-v1` (`backend/app/techqa/chunking.py:14,19-25`). Walidacja: `chunking.py:27-33`.
- Algorytm działa tak:
  - `_sections` wyznacza sekcje: nagłówek to linia po pustej linii (`chunking.py:64-87`).
  - Kolejne małe sekcje są łączone do limitu (`chunking.py:213-228`).
  - Za długa sekcja jest dzielona rekurencyjnie po `\n\n`, potem po `\n`, a na końcu twardo, z cofnięciem do białego znaku (`chunking.py:90-135`).
  - Kolejne części dostają nakładanie od początku linii lub od białego znaku (`chunking.py:138-195`).
  - Nakładanie dotyczy tylko podziału za długiej sekcji, nie granic między sekcjami (`chunking.py:213-219`).
- Niezmiennik: `text[start:end] == chunk.text` (`chunking.py:199,230-233`).
- Identyfikatory:
  - zestaw: `{snapshot_id}/{variant}` (`importer.py:53-54`);
  - fragment: `{chunk_set_id}/{doc_id}/{ordinal}` (`importer.py:374`).
  - `state_sha256` liczony jest z manifestu, konfiguracji, hashy dokumentów i wierszy fragmentów (`importer.py:246-275`).
- Profil danych: mediana dokumentu 3182 znaki, p90 6696, p99 9643, maksimum 178 392. Nagłówki WIELKIMI literami znaleziono w 28 332 z 28 481 dokumentów. Nagłówki zapisane jak w zdaniu, np. `Problem Description` w `swg21996508`, nie są wykrywane (`context/archive/2026-11-22-techqa-snapshot-import/plan.md:29-30`).

### 2. Schemat, import, indeksy i embeddingi

- **Schemat** (`backend/migrations/0001_techqa_schema.sql`):
  - `chunk_sets` (`:27-36`) ma kolumny `variant`, `config` jsonb, `config_sha256` i `state_sha256`.
  - `chunks` (`:38-53`) ma `UNIQUE (chunk_set_id, doc_id, ordinal)`.
  - `documents.text` należy do migawki, nie do zestawu. Offsety każdego wariantu wskazują więc na ten sam tekst.
- **Indeksy:**
  - BM25 (`chunks_search_idx`, `0001:60-64`) i GIN na `tsv` są wspólne dla wszystkich zestawów. `chunk_set_id` jest polem indeksu BM25.
  - HNSW (`0007_chunk_embeddings.sql:24-26`) jest wspólny, ale zapytania go omijają. Sortowanie po `distance + 0` wymusza wyszukiwanie dokładne (`backend/app/retrieval.py:129-145`).
  - Na `chunk_embeddings.chunk_set_id` nie ma osobnego indeksu. Przy dwóch zestawach po ok. 100 tys. wierszy skan może się wydłużyć. To niezmierzone przypuszczenie.
- **Import zastępuje całą migawkę.** `DELETE` obejmuje wszystkie `chunks`, `chunk_sets`, `documents` i `snapshots` danej migawki (`importer.py:325-339`). Import syntetyczny działa tak samo (`backend/app/synthetic/importer.py:137-148`). Ten sam problem zgłasza przegląd S-01, F1 (`context/archive/2026-11-22-techqa-snapshot-import/reviews/impl-review.md:27-34`).
- **Wybór aktywnego zestawu.** `Settings.effective_chunk_set_id()` zwraca `CHUNK_SET_ID` z env albo zestaw z domyślnym `ChunkerConfig()` (`settings.py:76-86`). Zestaw syntetyczny zawsze ma wariant domyślny (`settings.py:86`), a `resolve_active_chunk_set_ids` dokłada go do wyszukiwania (`backend/app/techqa/search.py:530-545`). Przy innym wariancie TechQA odpowiedzi mieszałyby warianty.
- **Embeddingi:**
  - `build-embeddings --chunk-set-id` przyjmuje wskazany zestaw (`cli.py:1385-1401`).
  - Wektory są ponownie używane po `text_sha256` (`backend/app/embeddings_index.py:62-86`).
  - `embedding_configs` (`bge-m3@1024`) nie zawiera wariantu chunkera. Powiązanie wektora z zestawem daje tylko `chunk_set_id` w wierszu.
  - Pełna budowa dla 105 474 fragmentów trwała 2024,9 s na RTX 5070 Ti przy partii 64 (`context/archive/2026-11-27-retrieval-comparison/change.md:15`). To jeden przebieg, nie benchmark.

### 3. Harness ewaluacji wyszukiwania

- **Zestaw** `backend/evals/retrieval-dataset.json`:
  - 590 pytań: 177 dev i 413 test.
  - W dev 2 pytania oznaczono `invalid` i wykluczono, więc aktywnych jest 175.
  - Złoty dokument pochodzi z `contexts[0]` TechQA (`backend/app/evals/retrieval_dataset.py:78-88,353-362`).
  - Podział po grupach dokumentów wyklucza ten sam złoty dokument w dev i w teście (`retrieval_dataset.py:325-332`).
- **Metryki** (`retrieval_metrics.py:11,62-63,80-83,111-116`):
  - `recall_chunks@k`: ranga pierwszego fragmentu ze złotego dokumentu ≤ k.
  - `recall_docs@k`: ranga po zwinięciu fragmentów do dokumentów.
  - `mrr_docs`.
  - k ∈ {1, 3, 5, 8, 10, 20}, głębokość kandydatów 100.
- **Hash przebiegu** (`backend/app/evals/retrieval_artifact.py:32-57`) obejmuje `chunk_set_id`, `chunker_config_sha256`, `chunk_set_state_sha256`, konfigurację embeddingów, parametry, metody i k. Nie obejmuje `split`. Raw run nie nadpisuje istniejącego pliku, a `compare_raw_runs` porównuje część deterministyczną (`retrieval_artifact.py:136-142,212-243`).
- **Bramka testowa.** `--split test` wymaga zamrożonej decyzji z tym samym `config_sha256` (`retrieval_runner.py:170-185`). Decyzji nie da się nadpisać (`retrieval_dataset.py:973-977`).
- **CLI.** `eval-retrieval` nie ma flagi `--chunk-set`. Zestaw bierze z `settings.effective_chunk_set_id()` (`cli.py:939`), więc wariant ustawia się przez `CHUNK_SET_ID`.
- **Wyniki bazowe** (`sections-v1`, `eval-report.md:13-18,28-34,58-70`), w kolumnach `recall_chunks@8`:

  | metoda | dev (n=175) | test (n=413) |
  | --- | --- | --- |
  | bm25 | 65,1% | 62,2% |
  | vector | 66,3% | 66,3% |
  | hybrid | 69,1% | 65,6% |

  Na teście `hybrid` ma 271 trafień na 413, a próg 0,65 wymaga co najmniej 269. Test McNemara dla żadnej pary metod nie daje p < 0,05 (`eval-report.md:166-168`). Na 413 pytaniach różnice rzędu 1–3 p.p. między wariantami chunkingu prawdopodobnie nie będą rozstrzygające. To wniosek, nie pomiar.

### 4. Jakość cytatów, tokeny, koszt

- **Jakość cytatów** mierzy tylko ewaluacja odpowiedzi (`eval-abstention`, `backend/app/evals/runner.py`):
  - niezmienniki cytatów (`backend/app/evals/metrics.py:137-214`);
  - sędzia LLM `citation_support`, który dla każdej tezy widzi cytat i cały fragment (`backend/app/evals/judge.py:74-110,162-186`; `backend/app/evals/prompts/citation_support.md`);
  - agregaty `citation_support_claim_rate` i `citation_support_answer_rate` (`metrics.py:392-414`).
  - Zestaw tej ewaluacji (`backend/evals/abstention-dataset.json`) po odrzuceniu `ambiguous` liczy ok. 47 pytań dev i 114 test. Liczby policzył pracownik z pliku JSON, bez ponownej weryfikacji.
  - Zestaw fragmentów pochodzi z `settings.effective_chunk_set_id()` (`runner.py:493,537,556`) i jest zapisywany w metadanych przebiegu (`runner.py:433-461`).
- **Tokeny.** `TokenUsage` na pytanie obejmuje czat i sędziego, a pochodzi z `UsageMetadataCallbackHandler` (`runner.py:256-307`). `RunSummary` nie ma pól z tokenami (`metrics.py:93-117`). Ewaluacja wyszukiwania zapisuje same identyfikatory, więc nie da się z niej policzyć rozmiaru kontekstu top-k.
- **Koszt.** W `backend/app/` nie ma cennika ani kwot. Jest tylko szacunek liczby wywołań LLM (`runner.py:141-202`). `retrieval_usage.py` dotyczy pól hasha i fallbacku BM25, nie tokenów.
- W przejrzanych plikach nie ma zapisanego wyniku bazowego `citation_support` ani tokenów dla `sections-v1`.

### 5. Cytaty a kontekst dopisany przez LLM

- Szkic tezy zawiera `chunk_id` i dosłowny `quote` (`backend/app/answering/prompts/draft.md`).
- `quote_check` odrzuca tezę, jeśli fragmentu nie ma wśród pobranych albo cytatu nie ma w `chunk.text` z dokładnością do białych znaków (`nodes.py:122-155`).
- Okno dowodu w API tnie `documents.text` po `start_offset` i `end_offset` (`backend/app/retrieval.py:660-678`).
- Wniosek: wariant z kontekstem musi zostawić `chunks.text` i offsety bez zmian, a kontekst trzymać osobno, np. w nowej kolumnie używanej tylko do BM25 i embeddingu. Trzeba wtedy rozstrzygnąć trzy rzeczy:
  1. BM25 i `tsv` indeksują dziś kolumnę `text` (`0001:56-64`), więc dodanie kontekstu wymaga migracji z REINDEX.
  2. Ważność wektora sprawdza `text_sha256`, więc hash musi obejmować tekst, który faktycznie był embedowany.
  3. Trzeba zdecydować, czy prompt odpowiedzi widzi kontekst. Dziś widzi `Section:` i `Text:` (`nodes.py:486-487,522-529`).
- To samo ograniczenie zapisują roadmapa (`roadmap.md:428`) i założenia (`docs/zalozenia-projektu.md:56`).

### 6. Przykład z kursu `02_02_chunking` a projekt

Źródło: `D:\Firma\second-brain\super-brain\AI_DEVS_4\4th-devs\02_02_chunking`.

| strategia | kurs | LLM | uwaga dla projektu |
| --- | --- | --- | --- |
| characters | `slice` 1000/200, tnie w środku słowa (`src/strategies/characters.js`) | nie | Przenosi się łatwo. Cięcie w środku numerów wersji psuje BM25 (problem `swg27038676`, plan S-01). |
| separators | rekursja `## `, `### `, `\n\n`, `\n`, `. `, ` `, 1000/200; sekcja przez `indexOf` (`src/strategies/separators.js`, `src/utils.js`) | nie | Najbliżej `sections-v1`, który jest wzorowany na tym kodzie (plan S-01 `plan.md:52`), ale zapisuje dokładne offsety zamiast `indexOf`. |
| context | separators, potem jedno wywołanie na fragment, model widzi tylko fragment; kontekst w `metadata.context`, nie w `content` (`src/strategies/context.js`) | tak, N wywołań | Przy ok. 105 tys. fragmentów to ok. 105 tys. wywołań na pełny korpus. W kursie model nie widzi dokumentu, więc „sytuowanie w dokumencie” jest słabe. |
| topics | jedno wywołanie na cały dokument, zwraca `[{topic, content}]`, bez sprawdzenia dosłowności (`src/strategies/topics.js`) | tak, 1 na dokument | Treść z LLM może nie być dosłowna. W projekcie `content` trzeba odwzorować na offsety w `documents.text` albo odrzucić, inaczej łamie to niezmiennik cytatów. Dokument 178 tys. znaków przekracza rozsądny pojedynczy prompt. |

Kurs nie mierzy niczego. „Porównanie” to cztery pliki JSONL obok siebie. Metryki projekt musi wziąć z własnego harnessu (sekcje 3–4).

## Code References

- `backend/app/techqa/chunking.py:14-39`: `ChunkerConfig`, hash konfiguracji.
- `backend/app/techqa/chunking.py:198-233`: `chunk_document`, niezmiennik offsetów.
- `backend/app/techqa/importer.py:53-54,374`: identyfikatory zestawu i fragmentu.
- `backend/app/techqa/importer.py:325-339`: usuwanie całej migawki (blokada S-12).
- `backend/app/synthetic/importer.py:137-148`: to samo dla zestawu syntetycznego.
- `backend/app/settings.py:76-86`: `effective_chunk_set_id`, `CHUNK_SET_ID`, zestaw syntetyczny z domyślnym wariantem.
- `backend/app/cli.py:231,253,300,460,829`: `ChunkerConfig()` z wartościami domyślnymi.
- `backend/app/cli.py:939`: `eval-retrieval` bierze zestaw z ustawień.
- `backend/migrations/0001_techqa_schema.sql:27-64`: `chunk_sets`, `chunks`, indeksy BM25 i GIN.
- `backend/migrations/0007_chunk_embeddings.sql:14-29`: `chunk_embeddings`, HNSW, `text_sha256`.
- `backend/app/embeddings_index.py:62-86,192-334`: ponowne użycie i budowa wektorów.
- `backend/app/retrieval.py:129-145,660-678`: wyszukiwanie dokładne, okno dowodu po offsetach.
- `backend/app/answering/nodes.py:122-155`: `locate_quote`, `quote_check`.
- `backend/app/evals/retrieval_metrics.py:11,62-63,80-83`: metryki recall.
- `backend/app/evals/retrieval_artifact.py:32-57`: hash przebiegu.
- `backend/app/evals/retrieval_runner.py:170-185`: bramka testowa.
- `backend/app/evals/retrieval_dataset.py:973-977`: decyzji nie da się nadpisać.
- `backend/app/evals/metrics.py:137-214,392-414`: niezmienniki i agregaty cytatów.
- `backend/app/evals/judge.py:162-186`: sędzia `citation_support`.
- `backend/app/evals/runner.py:141-202,256-307`: szacunek wywołań, tokeny na pytanie.

## Architecture Insights

- Projekt rozdziela tekst dowodowy, czyli `documents.text` i offsety fragmentu, od tego, co służy do wyszukiwania. Dziś obie role pełni `chunks.text`. Wariant z kontekstem LLM jest pierwszym, który wymusza ich rozdzielenie.
- Odtwarzalność opiera się na łańcuchu hashy: `ChunkerConfig.config_sha256`, potem `state_sha256` zestawu, potem `config_sha256` przebiegu ewaluacji. Nowy wariant dostaje cały łańcuch automatycznie, jeśli jego parametry są w `ChunkerConfig`. Strategia oparta na LLM potrzebuje w konfiguracji co najmniej modelu i wersji promptu. Wynik LLM nie jest deterministyczny, więc `state_sha256` może się różnić między przebiegami. To wniosek, nie weryfikacja.
- Zasada z `AGENTS.md` mówi, że zapytania wyszukiwania pisze się w SQL bez magazynów LangChain. Splittery LangChain (`architecture-notes.md:31`) wolno używać, ale ich dodanie (`uv add langchain-text-splitters`) to decyzja o zależności. Muszą też dawać offsety; `RecursiveCharacterTextSplitter` ma `add_start_index`, czego nie sprawdzono w Context7.

## Historical Context (from prior changes)

- `context/archive/2026-11-22-techqa-snapshot-import/plan-brief.md:30`: wybrano `sections-v1`, bo typowy dokument daje 2–3 fragmenty, a cytat jest precyzyjny. **Nadal prawdziwe:** mediana 3 według `import-report.md`.
- `context/archive/2026-11-22-techqa-snapshot-import/plan.md:78`: eksperymenty z chunkingiem i strategie LLM wyłączono do S-12. **Nadal prawdziwe.**
- `context/archive/2026-11-22-techqa-snapshot-import/reviews/impl-review.md:27-34` (F1): import usuwa wszystkie zestawy migawki, a poprawkę odłożono do S-12. **Nadal prawdziwe:** komentarz i kod w `importer.py:325-339`.
- `context/archive/2026-11-27-retrieval-comparison/plan.md:64`: S-04 nie zmienia chunkingu. Decyzja `hybrid` z progiem `recall_chunks@8` ≥ 0,65 dotyczy tylko `sections-v1` (`eval-report.md:9-18`).
- `docs/zalozenia-projektu.md:56,58`: założenia wymieniają cztery strategie i mówią, żeby nie zakładać zwycięzcy z góry. Opis wygenerowany przez LLM nie jest źródłem dowodowym.
- `docs/zalozenia-projektu.md:105`: według założeń wyniki na poziomie fragmentu wymagają osobnych etykiet. **Częściowo:** harness liczy `recall_chunks@k` z etykiet dokumentowych, ale żadna etykieta nie wskazuje fragmentu ani zakresu odpowiedzi.

## Related Research

- `context/archive/2026-11-26-conflicting-sources/research.md`
- `context/archive/2026-11-26-resolved-case-audit/research.md`

Obie pośrednio dotyczą fragmentów i cytatów. Żadna nie bada chunkingu.

## Open Questions

1. **Zakres kamienia milowego.** Czy S-12 wchodzi do bieżącego kamienia (Open Question 7, `roadmap.md:546`)? Owner: użytkownik.
2. **Które warianty.** Wszystkie cztery strategie z roadmapy czy podzbiór? Strategie LLM (context, topics) kosztują ok. 105 tys. wywołań albo jedno wywołanie na każdy z 28 478 dokumentów przy pełnym korpusie. Alternatywa: zbudować wariant LLM tylko dla dokumentów w zestawie pytań oraz dokumentów-rozpraszaczy, ale to zmienia warunki porównania.
3. **Reguła użycia testu.** Zamrożona decyzja S-04 blokuje test dla nowego zestawu, a plik zestawu ma już inny hash. Do rozstrzygnięcia: nowa decyzja per eksperyment, porównanie tylko na dev z jednym potwierdzeniem na teście czy nowy plik zestawu. Owner: użytkownik i plan.
4. **Metryka główna eksperymentu.** `recall_chunks@8` zależy od rozmiaru fragmentu. Do rozstrzygnięcia: `recall_docs@k`, recall przy stałym budżecie znaków lub tokenów, czy oba.
5. **Jakość cytatów.** Ewaluacja odpowiedzi ma ok. 47 pytań dev i 114 test i wymaga wywołań LLM. Czy wystarczy, czy potrzebny jest większy zestaw? Jak niezawodny jest sędzia `citation_support` (wyniki `eval-judge-agreement` nie były czytane)?
6. **Koszt.** W kodzie nie ma cennika. Skąd brać ceny modelu czatu (`gemini-3.5-flash-lite` lokalnie) i jak liczyć koszt lokalnych embeddingów (czas GPU)?
7. **Zestaw syntetyczny.** Czy każdy wariant TechQA ma mieć swój zestaw syntetyczny (24 fragmenty), czy eksperyment wyłącza zestaw syntetyczny? Ewaluacje odpowiedzi już przekazują `include_synthetic=False` (`runner.py:320`).
8. **Niezweryfikowane.** Wydajność dokładnego wyszukiwania wektorowego przy dwóch zestawach po ok. 100 tys. wierszy. Czy pg_search przy `|||` rzeczywiście filtruje po `chunk_set_id` w indeksie.
