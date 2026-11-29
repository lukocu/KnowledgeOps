# S-12: baza eksperymentu z chunkingiem

Polecenia są dla PowerShella w katalogu głównym repozytorium. Ścieżki w argumentach CLI podaje się względem `backend/`, więc plik `backend/evals/chunking/subset.json` to `evals/chunking/subset.json`.

## Wynik sprawdzenia BM25 (faza 2)

**Statystyki BM25 są wspólne dla zestawów fragmentów w jednym indeksie.** Filtr po `chunk_set_id` zawęża wyniki, ale nie izoluje wartości `pdb.score`. Dlatego obowiązuje procedura **jedna świeża baza na wariant**.

Test `backend/tests/techqa/test_bm25_isolation.py` (2026-11-29, obraz `paradedb/paradedb:0.27.0-pg18`, mini-migawka testowa) dokumentuje to zachowanie:

- Zestaw A to `sections-v1` (19 fragmentów), zestaw B to `chars-v1` z `max_chars=200` i `overlap_chars=40` (83 fragmenty). Oba trafiają do `chunks_search_idx`, razem 102 wiersze.
- Po imporcie B każdy wynik A w trzech zapytaniach testu ma inną wartość `pdb.score`. Przykład dla `error server database installation`: 4,584 przed i 5,364 po; 4,265 przed i 5,037 po.
- Zmienia się też kolejność. Dla `server below build connector` trzy trafienia A zmieniają kolejność z `dup_a`, `multiline_title`, `code_block` na `code_block`, `multiline_title`, `dup_a`.
- Przyczyną jest zawartość indeksu: bez zmian w bazie wynik się powtarza, a po usunięciu B, `VACUUM` i `REINDEX` wartości i kolejność wracają dokładnie do początkowych.
- Usunięte wiersze też się liczą. Ponowny import tego samego zestawu daje ten sam `state_sha256`, ale inne wartości `pdb.score`, dopóki indeks nie zostanie posprzątany.

Jednorazowa próba poza testem (600 losowych zapytań po 4 słowa z mini-migawki): po dodaniu B wartości zmieniły się we wszystkich zapytaniach, a kolejność w 348.

Czego nie sprawdzono:

- skali zmian na dużym indeksie;
- czy na dużym indeksie sam `VACUUM` wystarcza;
- czy wiersze z wycofanego (przerwanego) importu wpływają na statystyki;
- który składnik (liczba wierszy, częstość słów, średnia długość) odpowiada za zmianę.

Zasady, które z tego wynikają:

1. Jeden wariant to jedna nowa baza i **jeden** udany import.
2. Po przerwanym albo powtórzonym imporcie usuń bazę wariantu i utwórz ją od nowa.
3. Liczby BM25 i `hybrid` z baz eksperymentu nie są porównywalne wprost z liczbami z głównej bazy. Raport z fazy 4 ma to zaznaczyć.
4. Sąsiedzi BM25 z kroku 1 zależą od całego indeksu głównej bazy, także od innych zestawów i usuniętych wierszy. `subset.json` zapisuje `state_sha256` zestawu źródłowego, ale nie stan reszty indeksu. Dlatego plik jest zamrożony i po zacommitowaniu nie generuje się go ponownie.

## Bazy

| Wariant | Baza (w kontenerze `db`) |
| --- | --- |
| `sections-v1` | `knowledgeops_chunking_sections_v1` |
| `chars-v1` | `knowledgeops_chunking_chars_v1` |
| `separators-v1` | `knowledgeops_chunking_separators_v1` |
| `context-v1` (od fazy 3) | `knowledgeops_chunking_context_v1` |
| `topics-v1` (od fazy 3) | `knowledgeops_chunking_topics_v1` |

Główna baza służy tylko do wyznaczenia podkorpusu (krok 1). Żadne polecenie z kroków 2 i 3 nie może na niej działać.

Wektory są ponownie używane tylko w obrębie jednej bazy, więc każdy wariant koduje wszystkie swoje fragmenty od zera. Czasy `build-embeddings` nie zależą wtedy od kolejności wariantów.

## Przygotowanie sesji

`uv run` na hoście obecnie nie działa, więc polecenia uruchamia się w kontenerze uv: funkcją `Invoke-EvalCli` z `backend/README.md` (sekcja „Uruchamianie w kontenerze uv”). Obraz `backend` z Compose się do tego nie nadaje, bo nie zawiera katalogu `evals/`.

Funkcja bierze `DATABASE_URL` z `.env` (adres `127.0.0.1`, w kontenerze zamieniany na `host.docker.internal`). Przed wklejeniem funkcji dopisz w niej, bezpośrednio po bloku `if ($name -cin 'DATABASE_URL', 'EMBEDDING_BASE_URL') { ... }`, podmianę nazwy bazy na czas eksperymentu:

```powershell
            if ($name -ceq 'DATABASE_URL' -and $env:EXPERIMENT_DB) {
                $value = $value -replace '/[^/?]+(\?.*)?$', "/$($env:EXPERIMENT_DB)`$1"
            }
```

`DATABASE_URL` wskazuje wtedy bazę z `$env:EXPERIMENT_DB`, a pliku `.env` nie trzeba zmieniać. Bez zmiennej działa główna baza.

```powershell
docker compose up -d db
docker compose --profile embeddings up -d ollama ollama-init
```

## Krok 1: podkorpus (główna baza, raz)

Wymaga zaimportowanego `sections-v1` na pełnej migawce. Polecenie tylko czyta bazę.

```powershell
Remove-Item Env:EXPERIMENT_DB -ErrorAction SilentlyContinue
Invoke-EvalCli eval-prepare-chunking-subset --neighbors 12 --out evals/chunking/subset.json
```

- Domyślnie: `--size 6000 --neighbors 20 --seed 1201`. Zamrożony plik powstał z `--neighbors 12` (decyzja użytkownika z 2026-11-29): 6000 dokumentów, w tym 488 wzorcowych (z poprawną odpowiedzią), 5431 sąsiadów i 81 losowych; `subset_sha256` zaczyna się od `ec20abe6d0b0`. Dwa przebiegi dały identyczne pliki.
- Wzorcowe dokumenty i sąsiedzi BM25 wchodzą zawsze. Losowe dokumenty tylko dopełniają do `--size`, więc gdy dwie pierwsze grupy są większe, podkorpus przekracza `--size` i polecenie wypisuje ostrzeżenie.
- Odpowiadalne pytanie abstynencji bez `canonical_doc_id` nie ma wzorcowego dokumentu, ale dostaje sąsiadów BM25.
- Istniejącego pliku polecenie nie zastąpi bez `--force`.
- Dla sprawdzenia powtarzalności zapisz drugi plik pod inną ścieżką (np. `--out ../data/evals/subset-check.json`) i porównaj `subset_sha256`.

Pomiar z 2026-11-29 z domyślnymi parametrami (wynik zapisany poza repozytorium, dwa przebiegi identyczne, ok. 70 s każdy): 623 pytania, 9163 dokumenty (488 wzorcowych, 8675 sąsiadów, 0 losowych). To więcej niż ok. 6000 zakładane w planie. Liczba dokumentów wzorcowych razem z sąsiadami dla innych `--neighbors`:

| `--neighbors` | dokumenty | fragmenty `sections-v1` |
| --- | --- | --- |
| 5 | 2745 | 10 328 |
| 8 | 4146 | 15 284 |
| 10 | 5035 | 18 541 |
| 11 | 5480 | 20 131 |
| 12 | 5919 | 21 697 |
| 15 | 7196 | 26 382 |
| 20 | 9163 | 33 588 |

Przy domyślnych 20 sąsiadach nie ma miejsca na dokumenty losowe, dlatego zamrożono 12.

## Krok 2: baza, import i wektory (dla każdego wariantu)

Przykład dla `sections-v1`. Dla innego wariantu zmień `$variant`.

```powershell
$variant = 'sections-v1'
$db = "knowledgeops_chunking_$($variant -replace '-', '_')"
docker compose exec db sh -c "createdb -U `$POSTGRES_USER $db"
$env:EXPERIMENT_DB = $db
Invoke-EvalCli migrate
```

**Kontrola przed importem:** w świeżej bazie `migrate` wypisuje wszystkie migracje od `0001_techqa_schema`. Jeśli wypisuje „Schemat aktualny” albo tylko najnowsze migracje, przerwij: baza nie jest świeża albo polecenie działa na innej bazie (sprawdź dopisaną podmianę w funkcji).

```powershell
Invoke-EvalCli import-techqa --subset evals/chunking/subset.json --chunker $variant
```

Import weryfikuje całe `corpus.zip` i `train.json`, a zapisuje tylko dokumenty podkorpusu. Migawka ma id `techqa@<rewizja>~sub-<12 znaków subset_sha256>`, a polecenie wypisuje pełne id zestawu w wierszu „Zestaw fragmentów”. Zestawu syntetycznego nie importuje się do baz eksperymentu.

```powershell
$chunkSet = '<id z wiersza „Zestaw fragmentów”>'
Invoke-EvalCli build-embeddings --chunk-set-id $chunkSet
```

Zawsze podawaj `--chunk-set-id`: bez niego polecenie szuka zestawu domyślnego, którego w tej bazie nie ma. Zapisz czas z wyniku. Przerwaną budowę wektorów można wznowić tym samym poleceniem, bo nie zmienia ona tabeli `chunks`.

Pomiar dla `sections-v1` z 2026-11-29: 6000 dokumentów, 22007 fragmentów; `build-embeddings` 458,6 s (21088 zakodowanych, 919 ponownie użytych), pokrycie 22007/22007. `state_sha256` zaczyna się od `120b1f519fc3`. Przebieg dev `retrieval-dev-944cabd3-20261129T150705Z` (z `--no-langfuse`) zakończył się powodzeniem.

### Warianty z LLM (`context-v1`, `topics-v1`)

Budowa woła model `CHAT_MODEL` z `.env` (z `OPENAI_API_KEY`, `OPENAI_BASE_URL` i `CHAT_REASONING_EFFORT`), więc kosztuje. `context-v1` to jedno wywołanie na fragment (rząd 20 tys. na podkorpusie), a `topics-v1` jedno na dokument kanoniczny do 24 000 znaków (rząd 6 tys.); ponowienia dochodzą do tego. Przed startem sprawdź limity dostawcy i dobierz `--llm-concurrency`. `CHUNK_SET_ID` nie ma tu znaczenia.

`context-v1`:

```powershell
$variant = 'context-v1'
$db = "knowledgeops_chunking_$($variant -replace '-', '_')"
docker compose exec db sh -c "createdb -U `$POSTGRES_USER $db"
$env:EXPERIMENT_DB = $db
Invoke-EvalCli migrate
Invoke-EvalCli import-techqa --subset evals/chunking/subset.json --chunker context-v1 --llm-concurrency 4 --llm-timeout 60
$chunkSet = '<id z wiersza „Zestaw fragmentów”>'
Invoke-EvalCli build-embeddings --chunk-set-id $chunkSet
```

`topics-v1`:

```powershell
$variant = 'topics-v1'
$db = "knowledgeops_chunking_$($variant -replace '-', '_')"
docker compose exec db sh -c "createdb -U `$POSTGRES_USER $db"
$env:EXPERIMENT_DB = $db
Invoke-EvalCli migrate
Invoke-EvalCli import-techqa --subset evals/chunking/subset.json --chunker topics-v1 --llm-concurrency 4 --llm-timeout 60
$chunkSet = '<id z wiersza „Zestaw fragmentów”>'
Invoke-EvalCli build-embeddings --chunk-set-id $chunkSet
```

Obowiązuje ta sama kontrola świeżej bazy po `migrate` co wyżej.

#### Budowa na Qwenie przez OpenRouter (decyzja użytkownika, 2026-11-29)

Pełną budowę obu wariantów wykonuje `qwen/qwen3.5-flash-02-23`, żeby obniżyć koszt. Odpowiedzi i sędzia zostają na modelu z `.env`. Pliku `.env` się nie zmienia: te cztery zmienne nadpisuje się **tylko dla `import-techqa`** (w `Invoke-EvalCli` trzeba je przekazać do kontenera zamiast wartości z `.env`):

| Zmienna | Wartość |
| --- | --- |
| `OPENAI_BASE_URL` | `https://openrouter.ai/api/v1` |
| `OPENAI_API_KEY` | wartość `OPENROUTER_API_KEY` z `.env` (nie wypisuj jej) |
| `CHAT_MODEL` | `qwen/qwen3.5-flash-02-23` |
| `CHAT_REASONING_EFFORT` | `none` |

Dostawca tego modelu (Alibaba) odrzuca `response_format`, gdy w wiadomościach nie ma słowa „JSON” (błąd 400). Dlatego oba prompty opisują kształt odpowiedzi. Ta zmiana dała nowe wersje promptów, więc pamięć podręczna z próbki Gemini poniżej nie pasuje już do bieżącego kodu.

- Pamięć podręczna i zużycie są w `data/chunking-cache/<wariant>/` (w kontenerze `/repo/data/chunking-cache`; domyślna wartość `--llm-cache-dir` to `../data/chunking-cache` względem `backend/`). Katalog `/data/` jest poza repozytorium. Nie usuwaj go przed raportem: bez niego wariantu nie da się odbudować z tym samym `state_sha256`.
- Model jest wołany przed otwarciem transakcji zapisu. Przed pierwszym wywołaniem polecenie sprawdza tylko, czy baza odpowiada i ma migrację 0009.
- Przerwaną budowę (błąd API, `Ctrl+C`) wznawia to samo polecenie: gotowe odpowiedzi są brane z pamięci podręcznej. Jeśli przerwanie nastąpiło w trakcie wywołań modelu (przed wierszem „Model: …”), baza nie ma fragmentów i nie trzeba jej odtwarzać. Po przerwanym zapisie obowiązuje zasada 2 (nowa baza); modelu nie woła to ponownie.
- Błąd sieci albo limitu jest ponawiany do 3 prób (odstępy 5 s i 20 s), a potem przerywa budowę. Inny błąd API przerywa ją od razu. Żaden z nich nie tworzy fallbacku.
- Fallback powstaje po 3 niepoprawnych odpowiedziach (`context-v1`: fragment bez kontekstu; `topics-v1`: dokument dzielony przez `sections-v1`) i dla dokumentu dłuższego niż 24 000 znaków w `topics-v1`. Fallback po odpowiedziach modelu jest zapisany w pamięci podręcznej (`"output": null`). Żeby zapytać o niego ponownie, usuń jego wiersz i zbuduj wariant w nowej bazie.
- `build-usage.json` ma dla każdego `config_sha256` sumy wszystkich uruchomień (`totals`: wywołania, tokeny, czas) i listę `runs` z trafieniami pamięci podręcznej i fallbackami. Fallbacki zestawu to wartość z ostatniego ukończonego uruchomienia. Uruchomienie zabite bez możliwości sprzątania (np. `docker kill`) nie trafia do pliku.
- Inny `CHAT_MODEL`, prompt albo parametr chunkera daje inny `config_sha256` i osobny plik pamięci podręcznej. `CHAT_REASONING_EFFORT` i `OPENAI_BASE_URL` nie wchodzą do konfiguracji ani klucza, więc nie zmieniaj ich w trakcie budowy wariantu.

## Krok 3: ewaluacje (dev)

`$env:EXPERIMENT_DB` musi wskazywać bazę wariantu, do którego należy `$chunkSet`.

```powershell
Invoke-EvalCli eval-retrieval --split dev --chunk-set $chunkSet
Invoke-EvalCli eval-abstention --split dev --chunk-set $chunkSet
```

- `--chunk-set` ma pierwszeństwo przed `CHUNK_SET_ID`.
- Obie ewaluacje przyjmują zestaw podkorpusu tylko wtedy, gdy `snapshots.parent_snapshot_id` to migawka zestawu pytań i w podkorpusie są wszystkie wzorcowe dokumenty pytań splitu.
- `eval-retrieval --split test` na podkorpusie odrzuca bramka S-04, bo hash konfiguracji jest inny. Decyzja S-12 i jej bramka powstają w fazie 4.
- Powtarzalność sprawdza `eval-compare-retrieval` na dwóch surowych zapisach z `../data/evals/`.

## Faza 4: decyzja i raport

### `databases.json`

Każdy wariant ma osobną bazę, więc oba polecenia dostają `--databases`: JSON, który mapuje pełne id zestawu na adres jego bazy. Plik zawiera hasło, dlatego trzymaj go w `data/evals/` (poza repozytorium). Polecenia działają w kontenerze, więc adres hosta to `host.docker.internal`:

```json
{
  "<id zestawu sections-v1>": "postgresql://<użytkownik>:<hasło>@host.docker.internal:5433/knowledgeops_chunking_sections_v1",
  "<id zestawu chars-v1>": "postgresql://<użytkownik>:<hasło>@host.docker.internal:5433/knowledgeops_chunking_chars_v1"
}
```

### Zamrożenie decyzji i raport

`--dev-run` i `--answer-run` powtarza się raz na wariant, w tej samej kolejności. Oba przyjmują ścieżki do surowych plików JSON.

```powershell
Invoke-EvalCli eval-freeze-chunking-decision --dev-run ../data/evals/<retrieval sections>.json --answer-run ../data/evals/<abstention sections>.json --dev-run ../data/evals/<retrieval chars>.json --answer-run ../data/evals/<abstention chars>.json --databases ../data/evals/databases.json
```

```powershell
Invoke-EvalCli eval-report-chunking --decision evals/chunking/decision.json --databases ../data/evals/databases.json --build-facts ../data/evals/build-facts.json --out ../data/evals/chunking-report.md
```

- Decyzję zamraża się raz. **Przy próbie (krok 4.4) dodaj do obu poleceń inną ścieżkę:** `--out ../data/evals/decision-proba.json` przy zamrażaniu i `--decision ../data/evals/decision-proba.json` przy raporcie. Domyślny plik `evals/chunking/decision.json` powstaje dopiero w fazie 5, z przebiegów wszystkich wariantów.
- Zamrożenie odrzuca przebiegi odpowiedzi z `--limit`, ze spadkiem do BM25, z inną konfiguracją niż pozostałe oraz bez ocen cytatów. Potrzebne są przebiegi `eval-abstention` wykonane kodem fazy 4: starsze nie rozdzielają tokenów odpowiedzi i sędziego.
- Tokeny w regule wyboru (ostatnie rozstrzygnięcie remisu) to średnia tokenów odpowiedzi na pytanie, bez sędziego. Pytanie bez trafień nie woła modelu i liczy się jako 0; pytanie bez danych o tokenach nie wchodzi do średniej.
- Koszt na pytanie jest podany osobno dla odpowiedzi i sędziego. Choć jedno pytanie bez danych o tokenach daje „brak danych”, a model spoza `prices.json` daje „brak ceny”.
- W `evals/chunking/prices.json` operator wpisuje dla każdego modelu `input_usd_per_1m`, `output_usd_per_1m`, `source_url` i `checked_at` (także dla modelu sędziego). Teraz plik jest pusty (`{}`).
- Opcjonalny `--build-facts` mapuje pełne id zestawu na `usage_path` (tylko warianty z LLM, np. `../data/chunking-cache/context-v1/build-usage.json`) i `embedding_seconds` (czas z `build-embeddings`). Model i fallbacki są czytane z `build-usage.json`. Bez tych danych raport pokazuje „brak danych”.
- Raport zapisuje obok Markdown plik JSON z długościami fragmentów. Czyta pliki przebiegów ze ścieżek zapisanych w decyzji, więc nie przenoś ich po zamrożeniu.

### Test

```powershell
Invoke-EvalCli eval-retrieval --split test --chunk-set $chunkSet --decision evals/chunking/decision.json
```

Z `--decision` bramka przepuszcza tylko hash zwycięzcy i punktu odniesienia; bez flagi działa bramka S-04. Przebiegi testowe do raportu przekazuje się przez powtarzane `--test-run <plik JSON>`. Raport nie czyta testowych przebiegów `eval-abstention`: ich wyniki dopisuje się do `eval-report.md` osobno.

## Po eksperymencie

Wróć do głównej bazy:

```powershell
Remove-Item Env:EXPERIMENT_DB
```

Bazy eksperymentu są jednorazowe. Usuwaj je dopiero po zapisaniu raportu albo po przerwanym imporcie. Operacji nie da się cofnąć, więc przed uruchomieniem sprawdź nazwę:

```powershell
docker compose exec db sh -c "dropdb -U `$POSTGRES_USER --force knowledgeops_chunking_sections_v1"
```

Artefakty przebiegów zostają w `data/evals/`.

Migracja `0008_snapshot_subsets` dotyczy też głównej bazy: nowy kod importu wymaga jej także przy pełnej migawce (`migrate` bez `EXPERIMENT_DB`).

To samo dotyczy `0009_chunk_search_text`: wyszukiwanie, embeddingi i importy nie działają bez niej. Przepisuje tabelę `chunks` i przebudowuje indeks BM25, więc uruchom ją bez ruchu (backend zatrzymany). Wektory zostają ważne. Bazy eksperymentu zbudowane przed tą migracją też wymagają `migrate` albo budowy od nowa.

## Pomiar: migracja 0009 na kopii bazy `sections-v1` (2026-11-29)

Kopia `knowledgeops_chunking_sections_v1` (`CREATE DATABASE ... TEMPLATE`) po migracji 0009, w porównaniu z bazą przed migracją, te same 175 pytań dev:

- `vector`, `fts_and`, `fts_or`: identyczne wyniki. Metryki zbiorcze wszystkich metod, także `bm25` i `hybrid`: bez zmian.
- `bm25`: inna kolejność w 18 pytaniach, `hybrid` w 8 (`eval-compare-retrieval`: sekcje `result` różne).
- Surowe zapytanie BM25: w każdym pytaniu te same 100 fragmentów. `pdb.score` różni się w 4079 z 17500 par, maksymalnie o 0,000183. W obejrzanych przykładach prawie remisowe wyniki zamieniają się miejscami.
- Obie bazy mają po 22007 wierszy w indeksie, ale inną liczbę segmentów (2 przed, 4 po). Przypuszczalnie to powód innego zaokrąglenia sum; nie zostało to sprawdzone osobno.
- Ponowny import `sections-v1` na zmigrowanej kopii dał ten sam `state_sha256` (`120b1f519fc3…`).

Wniosek: po przebudowie indeksu BM25 identyczność bit w bit przebiegu `bm25` i `hybrid` nie jest gwarantowana. Wszystkie warianty porównywane w eksperymencie buduj w świeżych bazach ze wszystkimi migracjami, także `sections-v1`.

## Pomiar: migracje 0008 i 0009 na kopii głównej bazy (krok 3.6, 2026-11-29)

Kopia przez `pg_dump` i `pg_restore` (te same liczby dokumentów, fragmentów i wektorów), potem `migrate` i `eval-retrieval --split dev` dla `sections-v1`, w porównaniu z `retrieval-dev-bca18e93-20261128T134301Z`. Główna baza nie była migrowana.

- Ścisła identyczność: **nie**. Różni się też `result.dataset` (`dataset_sha256` i pola metadanych zbioru zmienione po przebiegu referencyjnym), a więc i hash konfiguracji. Liczba pytań (175, invalid 2, unclear 8) jest ta sama; wektory zapytań są identyczne.
- `vector`, `fts_and`, `fts_or`: te same miary i te same pozycje wzorcowych dokumentów; `eval-compare-retrieval` nie zgłasza różnic.
- `bm25`: różne listy wyników w 95 pytaniach, miary identyczne.
- `hybrid`: różne listy w 40 pytaniach; wszystkie `recall_docs@k` i `recall_chunks@k` identyczne, `mrr_docs` 0,5805 → 0,5807.
- `bm25` i `hybrid`: zbiór pierwszych 8 fragmentów ten sam w 175/175 pytaniach, zbiór pierwszych 100 różny w 4. Pozycja wzorcowego dokumentu lub fragmentu zmieniła się w 1 pytaniu na metodę.

Nie rozdzielono wpływu odtworzenia kopii i samej migracji: obie operacje budują indeks BM25 od nowa. Wartości `pdb.score` na tej kopii nie były porównywane.

## Pomiar: próbka wariantów z LLM (kroki 3.7 i 3.8, 2026-11-29)

20 dokumentów z podkorpusu (po 4–8 fragmentów `sections-v1`, do 24 000 znaków, wybór według hasha `doc_id`), po jednej jednorazowej bazie na wariant, `gemini-3.5-flash-lite`. Pamięć podręczna w `data/chunking-cache/`, przegląd w `data/evals/s12-pilot-review.md` (poza repozytorium).

| Wariant | Fragmenty | Wywołania | Fallbacki | Tokeny wejścia | Tokeny wyjścia | Czas chunkingu |
| --- | --- | --- | --- | --- | --- | --- |
| `context-v1` | 98 | 98 | 0 | 195 377 | 5 294 | 19,6 s |
| `topics-v1` | 109 | 20 | 0 | 40 107 | 2 002 | 4,9 s |

Przeliczenie `context-v1` na 22 007 wywołań daje około 44 mln tokenów wejścia i 1,2 mln wyjścia. To szacunek z małej próbki, bez limitów dostawcy.

Skrypt przekazujący do kontenera tylko `DATABASE_URL` nie wystarcza do wariantów z LLM: potrzebne są też `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `CHAT_MODEL` i `CHAT_REASONING_EFFORT`. Funkcja `Invoke-EvalCli` je przekazuje.

## Zaliczenie kroków ręcznych fazy 3 (decyzja użytkownika, 2026-11-29)

- **3.6 zaliczone z odstępstwem:** warunek ścisłej identyczności nie jest spełniony, a sprawdzenie wykonano na kopii głównej bazy, nie na zmigrowanej głównej (pomiar wyżej).
- **3.7 i 3.8 zaliczone na próbce** 20 dokumentów, nie na pełnym podkorpusie.
- Główna baza nie ma jeszcze migracji 0008 i 0009. Przed użyciem z nowym kodem uruchom `migrate` i przebuduj obraz backendu.
