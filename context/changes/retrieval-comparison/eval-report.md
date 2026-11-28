# Raport porównania metod wyszukiwania (S-04)

## Decyzja i wynik reguły z testu

Kandydat to metoda z najwyższym `recall_chunks@8` na dev spośród `bm25`, `vector`, `hybrid` (remis w tej kolejności). Metody FTS to tylko punkt odniesienia. Reguła na teście: domyślna metoda zmienia się na kandydata tylko wtedy, gdy kandydat to nie `bm25`, jego `recall_chunks@8` jest wyższe niż `bm25` i co najmniej równe progowi.

| Pole | Wartość |
| --- | --- |
| Kandydat (`candidate_method`) | `hybrid` |
| Próg (`threshold`) | 0.65 |
| Przebieg dev decyzji | `retrieval-dev-bca18e93-20261128T134301Z` |
| Zamrożono (UTC) | `2026-11-28T13:59:49.283279+00:00` |
| Test `recall_chunks@8`: kandydat | 65.6% (n = 413) |
| Test `recall_chunks@8`: `bm25` | 62.2% (n = 413) |
| Kandydat potwierdzony | tak |
| Domyślna metoda według reguły | `hybrid` |

recall_chunks@8 kandydata hybrid na teście (0.6562) jest wyższy niż bm25 (0.6223) i osiąga próg 0.6500.

## Wyniki: test

Pytania splitu: 413, wykluczone `invalid`: 0, w metrykach n = 413 (w tym `unclear`: 0).

Zapytania niewykonane (`tsquery is too complex`), liczone jako brak trafienia: `fts_and`: 1 z 413.

### `recall_chunks@k` (miara główna)

| Metoda | n | @1 | @3 | @5 | @8 | @10 | @20 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `bm25` | 413 | 39.7% | 52.3% | 58.1% | 62.2% | 64.4% | 70.2% |
| `vector` | 413 | 36.6% | 54.7% | 62.0% | 66.3% | 67.8% | 71.7% |
| `hybrid` | 413 | 40.0% | 55.7% | 62.0% | 65.6% | 69.7% | 75.1% |
| `fts_and` | 413 | 7.0% | 8.0% | 8.5% | 8.5% | 8.5% | 9.2% |
| `fts_or` | 413 | 6.3% | 12.3% | 14.5% | 17.4% | 19.1% | 28.8% |

### `recall_docs@k` (miara dodatkowa)

| Metoda | n | @1 | @3 | @5 | @8 | @10 | @20 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `bm25` | 413 | 39.7% | 53.3% | 58.1% | 62.7% | 64.9% | 71.4% |
| `vector` | 413 | 36.6% | 55.2% | 62.5% | 66.8% | 68.0% | 72.6% |
| `hybrid` | 413 | 40.0% | 55.9% | 63.0% | 67.1% | 70.7% | 75.8% |
| `fts_and` | 413 | 7.0% | 8.0% | 8.5% | 8.5% | 8.5% | 9.2% |
| `fts_or` | 413 | 6.3% | 12.6% | 15.0% | 18.9% | 20.3% | 29.5% |

### `mrr_docs`

| Metoda | n | `mrr_docs` |
| --- | --- | --- |
| `bm25` | 413 | 0.482 |
| `vector` | 413 | 0.479 |
| `hybrid` | 413 | 0.504 |
| `fts_and` | 413 | 0.076 |
| `fts_or` | 413 | 0.113 |

## Wyniki: dev (wybór kandydata)

Pytania splitu: 177, wykluczone `invalid`: 2, w metrykach n = 175 (w tym `unclear`: 8).

Zapytania niewykonane (`tsquery is too complex`), liczone jako brak trafienia: `fts_and`: 1 z 175.

### `recall_chunks@k` (miara główna)

| Metoda | n | @1 | @3 | @5 | @8 | @10 | @20 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `bm25` | 175 | 44.6% | 54.9% | 61.7% | 65.1% | 65.7% | 69.7% |
| `vector` | 175 | 47.4% | 60.0% | 63.4% | 66.3% | 66.9% | 72.6% |
| `hybrid` | 175 | 50.3% | 62.9% | 65.7% | 69.1% | 70.3% | 76.0% |
| `fts_and` | 175 | 6.3% | 6.3% | 6.3% | 6.3% | 6.9% | 6.9% |
| `fts_or` | 175 | 10.3% | 15.4% | 18.3% | 22.3% | 27.4% | 31.4% |

### `recall_docs@k` (miara dodatkowa)

| Metoda | n | @1 | @3 | @5 | @8 | @10 | @20 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `bm25` | 175 | 44.6% | 56.0% | 61.7% | 65.7% | 67.4% | 72.0% |
| `vector` | 175 | 47.4% | 60.0% | 63.4% | 66.9% | 68.0% | 73.1% |
| `hybrid` | 175 | 50.3% | 64.0% | 65.7% | 69.1% | 70.9% | 77.7% |
| `fts_and` | 175 | 6.3% | 6.3% | 6.3% | 6.9% | 6.9% | 6.9% |
| `fts_or` | 175 | 10.3% | 15.4% | 18.9% | 24.6% | 27.4% | 33.1% |

### `mrr_docs`

| Metoda | n | `mrr_docs` |
| --- | --- | --- |
| `bm25` | 175 | 0.522 |
| `vector` | 175 | 0.553 |
| `hybrid` | 175 | 0.580 |
| `fts_and` | 175 | 0.064 |
| `fts_or` | 175 | 0.153 |

## Czas wyszukiwania (przebieg testowy)

Zapytania po kolei, po 100 fragmentów. Czas metody obejmuje SQL (w `hybrid` dwa zapytania i fuzję), bez embeddingu pytania, który jest mierzony osobno i liczony raz dla `vector` i `hybrid`. To nie jest czas odpowiedzi aplikacji (tam k jest mniejsze).

| Etap | n | p50 | p95 |
| --- | --- | --- | --- |
| `bm25` | 413 | 204 ms | 260 ms |
| `vector` | 413 | 355 ms | 450 ms |
| `hybrid` | 413 | 541 ms | 628 ms |
| `fts_and` | 413 | 11 ms | 39 ms |
| `fts_or` | 413 | 3409 ms | 10331 ms |
| embedding pytania | 413 | 50 ms | 68 ms |

## Odtwarzalność

| Parametr | Wartość |
| --- | --- |
| Hash konfiguracji przebiegu | `bca18e9312fa17dcb1caad17e1209d2790d6ba9b4a152f3e24cd1998ac02c9fd` |
| Migawka | `techqa@0b5bbc84b7f07d6d09d063130e90b716d8d4a32a` |
| Hash `train.json` | `69d97231509482ed6bd5ec1c4bc0607acb82a88d11169eb8383592d0ca8b93c7` |
| Hash zestawu pytań (bez `decision`) | `906ce1a734551c1c3488f6a181f09eca0da55317d24e11c1143d6fc2970e2f81` |
| Zestaw fragmentów | `techqa@0b5bbc84b7f07d6d09d063130e90b716d8d4a32a/sections-v1` |
| Hash konfiguracji chunkera | `27e96744ecf5e7175087a662ee175a601333b23e2dcd9c2fda41704595fa5b7c` |
| Hash stanu fragmentów | `3981ae29e8406ad9fbb59591d77f5babee768f733d76ca0ac35b26f0414b8eb9` |
| Konfiguracja embeddingów | `bge-m3@1024` |
| Hash konfiguracji embeddingów | `b7dfa7e2d7fb875395d102a2c7e606fc3ac72315f0a147e3b852c0ff152b94f2` |
| Wyszukiwanie wektorowe | `exact` |
| `candidate_depth` / `rrf_k` | 100 / 60 |
| Metody | `bm25`, `vector`, `hybrid`, `fts_and`, `fts_or` |
| `ks` | 1, 3, 5, 8, 10, 20 |
| Przebieg dev | `retrieval-dev-bca18e93-20261128T134301Z` (2026-11-28T13:43:01.148933+00:00) |
| Przebieg testowy | `retrieval-test-bca18e93-20261128T151337Z` (2026-11-28T15:13:37.578815+00:00) |
| Budowa wektorów: fragmenty | 105474 |
| Budowa wektorów: czas | 2024.9 s |
| Budowa wektorów: paczka | 64 |
| Sprzęt | GPU NVIDIA RTX 5070 Ti |

### Eksperymenty Langfuse

| Split | Metoda | Nazwa | ID | URL |
| --- | --- | --- | --- | --- |
| dev | `bm25` | `retrieval-bm25-dev-bca18e93` | `63efb7547795bd92` | https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=63efb7547795bd92 |
| dev | `vector` | `retrieval-vector-dev-bca18e93` | `e3378c73ce679d12` | https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=e3378c73ce679d12 |
| dev | `hybrid` | `retrieval-hybrid-dev-bca18e93` | `f25ae70bbda5ca21` | https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=f25ae70bbda5ca21 |
| dev | `fts_and` | `retrieval-fts_and-dev-bca18e93` | `4d8572c127f9d08f` | https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=4d8572c127f9d08f |
| dev | `fts_or` | `retrieval-fts_or-dev-bca18e93` | `64ffcdf9a9a2bcd9` | https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=64ffcdf9a9a2bcd9 |
| test | `bm25` | `retrieval-bm25-test-bca18e93` | `f34ed70eecbe4e63` | https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=f34ed70eecbe4e63 |
| test | `vector` | `retrieval-vector-test-bca18e93` | `96840629ff273b6f` | https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=96840629ff273b6f |
| test | `hybrid` | `retrieval-hybrid-test-bca18e93` | `1e4eb3f47475dc18` | https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=1e4eb3f47475dc18 |
| test | `fts_and` | `retrieval-fts_and-test-bca18e93` | `913d6a9def0caec1` | https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=913d6a9def0caec1 |
| test | `fts_or` | `retrieval-fts_or-test-bca18e93` | `0279cddb70e77c0b` | https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=0279cddb70e77c0b |

### Powtórzenie przebiegu testowego

Drugi przebieg testowy `retrieval-test-bca18e93-20261128T144036Z`: sekcje `result` obu surowych zapisów są identyczne. Pytania o różnym wektorze zapytania między przebiegami: 0.

## Ograniczenia

- Złoty dokument pochodzi z pola `contexts` TechQA. Poza próbką przeglądu nikt nie sprawdzał, czy ten dokument odpowiada na pytanie.
- Etykiety próbki dodano automatycznie.
- Przegląd próbki dev (n = 40): `valid` 30/40 (75.0%), `invalid` 2/40 (5.0%), `unclear` 8/40 (20.0%). Pozycje `invalid` wypadają z metryk, a `unclear` w nich zostają.
- Fragment pokazany przy przeglądzie wybrano z użyciem odpowiedzi referencyjnej, co może zawyżać udział etykiet `valid`.
- Część testowa (n = 413) nie przeszła żadnej weryfikacji powiązań: przegląd obejmował tylko dev.
- Każde pytanie ma jeden złoty dokument, więc „co najmniej jedno źródło” i „wszystkie źródła” dają ten sam wynik. Inny dokument z poprawną odpowiedzią liczy się jako chybienie.
- Deduplikacja w kodzie znajduje 20 grup identycznych pytań, a profil danych (`docs/raport-techqa.md`) podaje 19. Rozbieżność nie została wyjaśniona. Wykluczono 12 rekordów ze sprzecznymi flagami `is_impossible`.
- `recall_docs@k` i `mrr_docs` liczą się z listy 100 fragmentów; dokument spoza niej liczy się jako nieznaleziony.
- Przeszukiwany jest tylko zestaw `techqa@0b5bbc84b7f07d6d09d063130e90b716d8d4a32a/sections-v1`, bez dokumentów syntetycznych.
- `vector` i `hybrid` używają dokładnego wyszukiwania wektorowego. Indeks HNSW z migracji `0007` zostaje w bazie, ale zapytania go nie używają.
- Hash konfiguracji nie obejmuje wag modelu w Ollamie ani zawartości tabeli wektorów. Zmianę jednego z nich widać dopiero w wynikach.

## Uwagi operatora

- Budowa wektorów: zakodowane 97 810, ponownie użyte 7 664.
- Pomiar z fazy 2 dla jednego pytania (k=10, z embeddingiem): 444-565 ms; cel ok. 200 ms nie jest spełniony. Pomiar pochodzi sprzed ostatecznej zmiany SQL wymuszającej wyszukiwanie dokładne.
- Na teście `vector` ma wyższe `recall_chunks@8` niż kandydat `hybrid` (274 wobec 271 trafień na 413), a `hybrid` ma wyższe `recall_docs@8` i `mrr_docs`. Kandydata ustalono przed testem i nie zmieniono go po wynikach.
- Próg przekroczony nieznacznie: `hybrid` ma 271 trafień na 413, a próg 0,65 wymaga co najmniej 269.
- Dokładny test McNemara na trafieniach fragmentów @8, test (policzony z surowych zapisów osobnym skryptem, którego nie ma w repozytorium, więc tych liczb nie da się stąd odtworzyć; nie jest częścią reguły; bez poprawki na wielokrotne porównania), liczby to pytania trafione tylko przez pierwszą i tylko przez drugą metodę: `hybrid`/`bm25` 39:25, p=0,103; `hybrid`/`vector` 24:27, p=0,780; `vector`/`bm25` 62:45, p=0,122. Żadna z tych różnic nie jest istotna na poziomie 0,05.
- Pierwsze uruchomienie testu przerwał błąd HTTP 429 przy zapisie do Langfuse: surowy zapis nie powstał i nie wyświetlono wyników testu. Po zamrożeniu decyzji dodano ponawianie synchronizacji datasetu po 429 w `retrieval_langfuse.py`; kodu wyszukiwania i metryk nie zmieniono. Nie sprawdzono, czy część datasetu testowego trafiła do Langfuse przed błędem.
- Po przebiegach testowych zmieniono w `retrieval_report.py` tylko układ raportu: uwaga o niewykonanych zapytaniach trafia pod właściwą sekcję i zmienił się opis pochodzenia etykiet.
- Hash konfiguracji nie obejmuje kodu SQL ani wersji ParadeDB.
- Po przebiegach z zestawu pytań usunięto część opisowych metadanych przeglądu próbki. Identyfikatory pytań, podział, złote dokumenty i etykiety są bez zmian. Hash zestawu i hash konfiguracji w tym raporcie dotyczą wersji sprzed tej zmiany. Przebiegów nie powtarzano, więc nowy przebieg testowy na obecnym pliku nie przejdzie porównania hasha z `decision`.
