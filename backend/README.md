# Backend

FastAPI, Python 3.14, zależności przez `uv`. Ogólny opis i uruchomienie: `../README.md`.

## Import TechQA

Import wczytuje migawkę TechQA do bazy: dokumenty, deduplikację i fragmenty (`sections-v1`) z indeksami BM25 i tsvector. Dane nie należą do repozytorium (`/data/` jest w `.gitignore`).

Wymagany układ `data/raw/techqa/`:

```text
data/raw/techqa/
  README.md
  train.json
  corpus.zip
  revision.txt
```

Manifest w kodzie (`backend/app/techqa/manifest.json`) sprawdza SHA-256 plików `README.md`, `train.json` i `corpus.zip` oraz zgodność rewizji z `revision.txt`. Przy niezgodności import kończy się błędem, a baza zostaje bez zmian.

Polecenia w Compose (baza musi działać: `docker compose up -d db`):

```powershell
docker compose run --rm backend python -m app.cli migrate
docker compose run --rm backend python -m app.cli import-techqa
docker compose run --rm backend python -m app.cli search "restarting the server" --method bm25
docker compose run --rm backend python -m app.cli search "restarting the server" --method fts --k 5
```

Po zmianie kodu backendu przebuduj obraz: `docker compose build backend`.

Import jest idempotentny: ponowne uruchomienie zastępuje poprzedni stan w jednej transakcji i porównuje hash stanu z poprzednim importem.

Wynik pierwszego pełnego importu:

- 28 481 dokumentów, w tym 28 478 kanonicznych (dwie grupy duplikatów);
- 105 450 fragmentów (mediana 3 na dokument, maksimum 159);
- etap zapisu ok. 22 s, cały import ok. 27 s;
- `state_sha256`: `3981ae29e8406ad9fbb59591d77f5babee768f733d76ca0ac35b26f0414b8eb9`.

## Ewaluacja audytu

Ewaluacja uruchamia prawdziwy graf audytu na oznaczonym zestawie, przypadek po przypadku, bez API i bez zapisu audytów w bazie. Mierzy zgodność ocen tez i notatek z etykietami oraz czas analizy.

### Uruchamianie w kontenerze uv

`uv run` na hoście obecnie nie działa, więc polecenia ewaluacji uruchamiamy w kontenerze z obrazem uv. Wymagane: Docker Desktop (kontener łączy się z hostem przez `host.docker.internal`), `.env` w katalogu głównym i zaimportowane TechQA. `eval-audit` przy wyszukiwaniu `hybrid` (domyślne) lub `vector` wymaga też Ollamy i zbudowanych wektorów.

```powershell
docker compose up -d db
docker compose --profile embeddings up -d ollama ollama-init
```

Wklej funkcję do sesji PowerShell otwartej w katalogu głównym repozytorium:

```powershell
function Invoke-EvalCli {
    $previous = @{}
    $passed = @()
    try {
        foreach ($line in Get-Content .env) {
            if ($line -cnotmatch '^([A-Z0-9_]+)=(.*)$') { continue }
            $name = $Matches[1]
            $value = $Matches[2].Trim().Trim('"')
            if ($name -cmatch '^(POSTGRES_.*|GEMINI_API_KEY|OPENROUTER_API_KEY|TECHQA_DIR)$') { continue }
            if ($name -cin 'DATABASE_URL', 'EMBEDDING_BASE_URL') {
                $value = $value -replace '127\.0\.0\.1|localhost', 'host.docker.internal'
            }
            if (-not $previous.ContainsKey($name)) {
                $previous[$name] = [Environment]::GetEnvironmentVariable($name)
                $passed += '-e', $name
            }
            [Environment]::SetEnvironmentVariable($name, $value)
        }
        # W obrazie uv nie ma gita, więc commit i stan drzewa podaje host.
        $gitState = @{
            EVAL_GIT_COMMIT = "$(git rev-parse HEAD)"
            EVAL_GIT_DIRTY = if (git status --porcelain) { 'true' } else { 'false' }
        }
        foreach ($name in $gitState.Keys) {
            $previous[$name] = [Environment]::GetEnvironmentVariable($name)
            [Environment]::SetEnvironmentVariable($name, $gitState[$name])
            $passed += '-e', $name
        }
        docker run --rm -it `
            -v "${PWD}:/repo" -w /repo/backend `
            -v knowledgeops-uv-cache:/root/.cache/uv `
            -e UV_PROJECT_ENVIRONMENT=/tmp/venv `
            -e PYTHONDONTWRITEBYTECODE=1 `
            -e PYTHONUNBUFFERED=1 `
            -e TECHQA_DIR=/repo/data/raw/techqa `
            @passed `
            ghcr.io/astral-sh/uv:0.9.30-python3.14-bookworm-slim `
            uv run --frozen python -m app.cli @args
    }
    finally {
        foreach ($name in @($previous.Keys)) {
            [Environment]::SetEnvironmentVariable($name, $previous[$name])
        }
    }
}
```

- Funkcja przekazuje zmienne z `.env` po nazwie, więc ich wartości nie trafiają do wiersza poleceń. Pomija `POSTGRES_*`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` i `TECHQA_DIR` (ustawia własny). W `DATABASE_URL` i `EMBEDDING_BASE_URL` zamienia adres hosta na `host.docker.internal`; obie zmienne muszą być w `.env`. Zmienne zapisuj jako `NAZWA=wartość`, bez komentarza w tym samym wierszu.
- Repozytorium jest zamontowane w całości, a polecenia działają w `backend/`. Ścieżki w argumentach podawaj względem tego katalogu, z ukośnikami `/` (np. `../data/evals/...`). Kod pochodzi z drzewa roboczego, więc obrazu nie trzeba przebudowywać.
- Nie zastępuj tej funkcji poleceniem `docker compose run backend` dla `eval-audit`: usługa `backend` dostaje tylko zmienne wymienione w `docker-compose.yml` (nie ma tam np. `AUDIT_*`), więc konfiguracja i jej hash mogą być inne. Obraz nie zawiera też katalogu `evals/`.

### Kolejność kroków

1. Zestaw dev (`evals/audit-dev-dataset.json`): zamrożenie po zatwierdzeniu etykiet.
2. `eval-prepare-audit-test`, potem ręczne oznaczenie spraw testowych, przed obejrzeniem wyników dev.
3. Przebiegi dev w obu zakresach (`eval-audit --split dev`).
4. Wybór i zamrożenie progów (`eval-freeze-audit-thresholds`).
5. Zamrożenie zestawu testowego (`eval-freeze-audit-dataset`). Musi nastąpić przed testem; same polecenia nie wymagają, żeby było po krokach 3 i 4.
6. Przebiegi testowe: najpierw `assigned-docs`, potem `full-corpus`.
7. Raport (`eval-report-audit`).

W ramach S-11 wykonujemy po 3 przebiegi dla każdej pary splitu i zakresu. Po przebiegu testowym nie zmieniamy w tej zmianie konfiguracji, etykiet ani progów.

### Przygotowanie zestawu testowego

```powershell
Invoke-EvalCli eval-prepare-audit-test
```

Polecenie nie używa modelu, grafu audytu ani wyszukiwania. Ze stałym seedem losuje 60 kandydatów, każdego z innym dokumentem, spośród pytań z odpowiedzią spoza pilotażu. Zapisuje trzy pliki:

- `audit-test-candidates.md`: arkusz z pytaniami, odpowiedziami referencyjnymi i treścią dokumentów;
- `audit-test-instructions.md`: zasady oceny i opis pól;
- `audit-test-template.json`: 24 puste pozycje. Sprawy, tezy i etykiety wpisuje wyłącznie człowiek.

| Flaga | Domyślnie | Znaczenie |
| --- | --- | --- |
| `--out-dir` | `../data/evals` | katalog wyjściowy |
| `--data-dir` | `TECHQA_DIR` | katalog z danymi TechQA |
| `--force` | wyłączona | zastępuje zmienione pliki po zrobieniu kopii zapasowych |

Bez `--force` polecenie nie zapisuje niczego, gdy któryś istniejący plik różni się od nowo przygotowanego (np. wypełniony szablon).

### Zamrożenie zestawu

```powershell
Invoke-EvalCli eval-freeze-audit-dataset --input ../data/evals/audit-test-template.json --approved-at RRRR-MM-DD
```

**Pierwsze udane uruchomienie od razu zamraża zestaw**, a istniejącego pliku polecenie nie nadpisuje. Nie ma trybu samej walidacji, więc sprawdź wszystkie etykiety, zanim poprawisz ostatni błąd. Przy błędzie nic nie powstaje.

| Flaga | Domyślnie | Znaczenie |
| --- | --- | --- |
| `--input` | wymagana | plik roboczy (JSON) |
| `--approved-at` | wymagana | data zatwierdzenia etykiet przez właściciela projektu |
| `--output` | `evals/audit-<split>-dataset.json` | plik docelowy; `eval-audit` czyta tylko ścieżkę domyślną |

Poza `approved_at` treść pliku się nie zmienia (jeśli plik roboczy ma już inną datę, polecenie kończy się błędem). Walidacja obejmuje:

- schemat, zgodność `snapshot_id` z manifestem, niepuste `label_origin` i unikalne ID przypadków oraz tez;
- teksty zgodne z limitami API, bez białych znaków na brzegach; w przypadku nie powtarza się `doc_id`;
- co najmniej jedną tezę w przypadku; `excerpt` występuje w notatce dokładnie raz, nie ma białych znaków na brzegach i nie nakłada się na inny;
- ocenę notatki wynikającą z ocen tez;
- obecność dokumentów w korpusie migawki w bazie;
- dla testu: dokładnie 24 przypadki, po 6 na ocenę notatki, różne `source_question_id` i dokumenty (identyczne kopie to ten sam dokument), bez pytań i dokumentów pilotażu.

W zestawie testowym `label_origin` ma opisywać etykiety ręczne. Polecenie sprawdza tylko, że pole nie jest puste. Zamrożony plik trafia do repozytorium, więc nie może zawierać treści TechQA; walidator tego nie sprawdza.

### Przebiegi: `eval-audit`

**Przebieg kosztuje**, bo wywołuje płatny model czatu: jedno wywołanie kontroli przed startem, a dla każdego przypadku ekstrakcję tez i po jednym wywołaniu na tezę. Domyślnie **publikuje też wyniki w Langfuse Cloud** (dataset `knowledgeops/audit-eval-<split>`, eksperyment i ślady). Trafiają tam teksty spraw, etykiety i pełne zapisy przypadków z cytatami z dokumentów.

```powershell
Invoke-EvalCli eval-audit --split dev --scope assigned-docs
Invoke-EvalCli eval-audit --split dev --scope full-corpus
Invoke-EvalCli eval-audit --split test --scope assigned-docs
Invoke-EvalCli eval-audit --split test --scope full-corpus
```

| Flaga | Domyślnie | Znaczenie |
| --- | --- | --- |
| `--split dev\|test` | wymagana | zestaw `evals/audit-<split>-dataset.json` |
| `--scope assigned-docs\|full-corpus` | wymagana | wyszukiwanie w dokumentach przypadku albo w całej migawki TechQA; oba bez zestawu syntetycznego |
| `--limit N` | brak | tylko dev: pierwsze N przypadków (N co najmniej 1); przebieg jest nieważny |
| `--no-langfuse` | wyłączona | bez zapisu w Langfuse; model nadal kosztuje. Bez tej flagi wymagane są klucze `LANGFUSE_*` |
| `--yes` | wyłączona | pomija potwierdzenie kosztu |

Progi i zgodność ocenia się na `assigned-docs`; `full-corpus` jest informacyjny. Przed startem polecenie pokazuje szacowaną liczbę wywołań i pyta o zgodę (domyślnie nie). Po zgodzie, a przed pierwszym audytem, sprawdza przypisane dokumenty (`assigned-docs`), dostępność modelu czatu i, poza `bm25`, embeddingów. Gdy kontrola zawiedzie, przebieg się nie zaczyna. Audyty biegną po jednym.

**Ważność.** Przebieg jest ważny, gdy obejmuje wszystkie przypadki, nie ma `--limit`, żadne wyszukiwanie nie spadło do BM25, żadnemu fragmentowi zestawu nie brakuje wektora i żaden audyt nie przerwał błąd bazy. Powody nieważności to `limit`, `bm25_fallback`, `incomplete`, `missing_vectors` i `infrastructure`; poza `limit` dają kod wyjścia 1. Spadek do BM25 liczy się także wtedy, gdy sam BM25 potem zawiedzie. Jeśli pokrycia wektorów nie da się sprawdzić, przebieg się nie zaczyna. Błędy modelu i przekroczenia czasu audytu nie unieważniają przebiegu: liczą się jako wyniki `błąd`.

Zapis i raport podają commit git oraz to, czy były niezatwierdzone zmiany (w kontenerze ze zmiennych `EVAL_GIT_COMMIT` i `EVAL_GIT_DIRTY`). Hash konfiguracji nie obejmuje kodu, więc te pola pokazują jego zmianę, ale jej nie blokują.

**Surowy zapis** `data/evals/audit-<split>-<scope>-<UTC>.json` powstaje i jest uzupełniany po każdym przypadku, zanim wynik trafi do eksperymentu Langfuse. Zawiera cytaty z dokumentów TechQA, więc zostaje w `data/evals/` i nie trafia do repozytorium. To samo dotyczy arkusza kandydatów. Nie usuwaj zapisów testowych: korzystają z nich blokada testu i raport.

### Zamrożenie progów

Progi wybiera człowiek; polecenia ich nie wyznaczają ani nie proponują.

```powershell
Invoke-EvalCli eval-freeze-audit-thresholds --claim-threshold <PRÓG_TEZ> --note-threshold <PRÓG_NOTATEK> --dev-run <NAZWA_PRZEBIEGU_DEV>
```

| Flaga | Domyślnie | Znaczenie |
| --- | --- | --- |
| `--claim-threshold` | wymagana | próg zgodności tez, ułamek od 0 do 1 |
| `--note-threshold` | wymagana | próg zgodności notatek, ułamek od 0 do 1 |
| `--dev-run` | wymagana | nazwa przebiegu bez `.json` |
| `--runs-dir` | `../data/evals` | katalog surowych zapisów |

Wskazany przebieg musi być ważnym przebiegiem dev `assigned-docs` na aktualnej wersji zestawu dev, a w `--runs-dir` i `data/evals/` nie może być żadnego zapisu testowego, także nieważnego. Polecenie zapisuje `evals/audit-decision.json` (progi, hash konfiguracji, przebieg dev, hash zestawu dev, datę) i **nigdy nie nadpisuje tego pliku**.

### Przebieg testowy i rozstrzygnięcie

- Bez `evals/audit-decision.json` test jest odrzucany przed wczytaniem ustawień i utworzeniem modelu.
- Hash konfiguracji musi być taki jak w decyzji; inny odrzuca test przed pierwszym wywołaniem modelu. Obejmuje m.in. migawkę i stan zestawu fragmentów, model czatu, `reasoning_effort`, host dostawcy, wersje promptów audytu, ustawienia wyszukiwania i embeddingów, limity audytu i czasu oraz wersję reguł oceny. Nie obejmuje splitu, zakresu ani zestawu.
- Jest **jeden rozstrzygający przebieg**: pierwszy ważny przebieg testowy `assigned-docs`. Polecenie samo wpisuje do decyzji `official_test_run` i `test_dataset_sha256`, tylko raz, także z `--no-langfuse` i także wtedy, gdy publikacja zawiedzie po wykonaniu wszystkich przypadków. Kolejne przebiegi pokazują tylko rozrzut.
- Jeśli taki przebieg nie został zapisany w decyzji (np. przerwany proces), następne `eval-audit --split test` najpierw wpisuje najwcześniejszy pasujący zapis z `data/evals/`. Dzieje się to jeszcze przed pytaniem o koszt.
- Test `full-corpus` wymaga zapisanego rozstrzygającego przebiegu. Potem każdy test na zmienionym zestawie jest odrzucany.
- Gdy dowolny wcześniejszy zapis testowy, także nieważny, ma inny hash zestawu, `eval-audit --split test` odmawia startu.
- Naraz może działać jeden przebieg testowy; pilnuje tego `data/evals/audit-test.lock`. Po awaryjnym przerwaniu procesu usuń ten plik ręcznie, upewniwszy się, że żaden test nie działa.
- Po zapisaniu rozstrzygającego przebiegu commituj zmieniony `backend/evals/audit-decision.json`.

Progi są spełnione, gdy w rozstrzygającym przebiegu zgodność tez jest co najmniej równa progowi tez i zgodność notatek co najmniej równa progowi notatek. Wynik „niespełnione” też jest poprawnym zakończeniem ewaluacji.

### Raport

Raport końcowy S-11 jest w [archiwum zmiany](../context/archive/2026-11-28-audit-evaluation/eval-report.md); nie nadpisuj go. Przykład zapisuje nowy raport w domyślnym pliku lokalnym (zastąp nazwy przebiegami z `data/evals/`, powtarzając `--run`):

```powershell
Invoke-EvalCli eval-report-audit --run <PRZEBIEG_DEV_1> --run <PRZEBIEG_DEV_2> --run <PRZEBIEG_TEST> --note "Uwaga użytkownika"
```

| Flaga | Domyślnie | Znaczenie |
| --- | --- | --- |
| `--run` | wymagana | nazwa przebiegu bez `.json`; można powtórzyć |
| `--runs-dir` | `../data/evals` | katalog surowych zapisów |
| `--out` | `../data/evals/audit-eval-report.md` | plik raportu; istniejący jest nadpisywany |
| `--note` | brak | uwaga użytkownika, dosłownie w raporcie; można powtórzyć |

Polecenie nie wywołuje modelu; liczy raport z surowych zapisów i pliku decyzji. Wszystkie przebiegi testowe z `--runs-dir`, także nieważne, trafiają do raportu zawsze; przebiegi dev trzeba wymienić. Uszkodzony zapis testowy zatrzymuje raport, podobnie jak brak lub niezgodność rozstrzygającego przebiegu wskazanego w decyzji. Dev i test mają osobne sekcje.

Raport można commitować: z zapisów bierze identyfikatory, hashe, liczby, metadane przebiegów i odnośniki Langfuse, bez treści TechQA. Tekstu `--note` nic nie filtruje, więc nie wklejaj do niego treści TechQA. W Windows PowerShell 5.1 nie używaj w uwadze znaku `"`.
