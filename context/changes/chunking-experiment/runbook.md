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
