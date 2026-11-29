# Raport ewaluacji audytu (S-11)

Treść tez, notatek i cytatów oraz komunikaty błędów są tylko w lokalnych zapisach `data/evals/<nazwa przebiegu>.json` (`cases[].execution`; tezy systemu wskazuje `claim_index`). Treść tez wzorcowych jest w zestawie, pod identyfikatorem przypadku i tezy.

## Progi i wynik

| Pole | Wartość |
| --- | --- |
| Próg zgodności tez | 0.85 |
| Próg zgodności notatek | 0.9 |
| Przebieg dev decyzji | `audit-dev-assigned-docs-20261129T000029Z` |
| Hash zestawu dev | `09690b5daa7ac30047ae3072e43b171fc1d18c188a288d5ee2296bebafcc7312` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Zamrożono (UTC) | `2026-11-29T11:52:43.821858+00:00` |
| Rozstrzygający przebieg testowy | `audit-test-assigned-docs-20261129T120302Z` |
| Hash zestawu testowego | `5a0a66e94b157a73241778c766503b2d309fe26505111237be404e21c122f8d3` |

Progi są spełnione, gdy w rozstrzygającym przebiegu testowym zgodność tez jest co najmniej równa progowi tez **i** zgodność notatek co najmniej równa progowi notatek.

Zgodność tez: 42/50 (84.0%), zgodność notatek: 20/24 (83.3%).

**Wynik reguły progowej: niespełnione.**

## Dev

Pochodzenie etykiet: z opisów pilotażu, zatwierdzone przez właściciela projektu.

### Rozrzut między przebiegami

| Przebieg | Zakres | Ważność | Zgodność tez | Zgodność notatek | Mediana | p95 |
| --- | --- | --- | --- | --- | --- | --- |
| `audit-dev-assigned-docs-20261128T235921Z` | `assigned-docs` | ważny | 15/16 (93.8%) | 11/12 (91.7%) | 2131 ms | 3320 ms |
| `audit-dev-assigned-docs-20261128T235957Z` | `assigned-docs` | ważny | 15/16 (93.8%) | 11/12 (91.7%) | 2126 ms | 2301 ms |
| `audit-dev-assigned-docs-20261129T000029Z` | `assigned-docs` | ważny | 14/16 (87.5%) | 11/12 (91.7%) | 1910 ms | 2134 ms |
| `audit-dev-full-corpus-20261129T000101Z` | `full-corpus` | ważny | 15/16 (93.8%) | 11/12 (91.7%) | 2727 ms | 3300 ms |
| `audit-dev-full-corpus-20261129T000138Z` | `full-corpus` | ważny | 14/16 (87.5%) | 10/12 (83.3%) | 2526 ms | 2743 ms |
| `audit-dev-full-corpus-20261129T000216Z` | `full-corpus` | ważny | 13/16 (81.2%) | 9/12 (75.0%) | 2588 ms | 2854 ms |

### Zestawienie zakresów

Najmniejsza i największa wartość z ważnych przebiegów.

| Miara | `assigned-docs` | `full-corpus` |
| --- | --- | --- |
| Ważne przebiegi | 3 | 3 |
| Zgodność tez | 14/16 (87.5%) – 15/16 (93.8%) | 13/16 (81.2%) – 15/16 (93.8%) |
| Zgodność notatek | 11/12 (91.7%) | 9/12 (75.0%) – 11/12 (91.7%) |
| Tezy `supported` | 6/7 (85.7%) – 7/7 (100.0%) | 6/7 (85.7%) – 7/7 (100.0%) |
| Tezy `contradicted` | 3/3 (100.0%) | 2/3 (66.7%) – 3/3 (100.0%) |
| Tezy `insufficient` | 5/6 (83.3%) | 4/6 (66.7%) – 5/6 (83.3%) |
| Notatki `full` | 3/3 (100.0%) | 2/3 (66.7%) – 3/3 (100.0%) |
| Notatki `partial` | 2/3 (66.7%) – 3/3 (100.0%) | 1/3 (33.3%) – 2/3 (66.7%) |
| Notatki `contradiction` | 3/3 (100.0%) | 2/3 (66.7%) – 3/3 (100.0%) |
| Notatki `insufficient` | 2/3 (66.7%) – 3/3 (100.0%) | 3/3 (100.0%) |
| Tezy: brak dowodu → sprzeczność | 0 – 1 | 0 |
| Tezy: sprzeczność → brak dowodu | 0 | 0 |
| Notatki: brak dowodu → sprzeczność | 0 – 1 | 0 |
| Notatki: sprzeczność → brak dowodu | 0 | 0 |
| Niedopasowane tezy wzorcowe | 0 – 2 | 1 – 2 |
| Nadmiarowe tezy | 0 | 0 |
| Nieudane audyty | 0 | 0 |
| Notatki jako `błąd` | 0 | 0 |
| Czas: mediana | 1910 ms – 2131 ms | 2526 ms – 2727 ms |
| Czas: p95 | 2134 ms – 3320 ms | 2743 ms – 3300 ms |

### Przebiegi

#### `audit-dev-assigned-docs-20261128T235921Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `assigned-docs` |
| Start (UTC) | `2026-11-28T23:59:21.778051+00:00` |
| Przypadki (n) | 12 z 12 |
| Tezy wzorcowe (n) | 16 |
| Zgodność tez | 15/16 (93.8%) |
| Zgodność notatek | 11/12 (91.7%) |
| Niedopasowane tezy wzorcowe (`brak`) | 0 |
| Nadmiarowe tezy systemu | 0 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 2131 ms |
| Czas: p95 | 3320 ms |
| Hash zestawu | `09690b5daa7ac30047ae3072e43b171fc1d18c188a288d5ee2296bebafcc7312` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-dev-assigned-docs-20261128T235921Z`, ID `36f09951e3b432e8`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=36f09951e3b432e8 |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 7/7 (100.0%) | 7/7 (100.0%) |
| tezy | `contradicted` | 3/3 (100.0%) | 3/4 (75.0%) |
| tezy | `insufficient` | 5/6 (83.3%) | 5/5 (100.0%) |
| notatki | `full` | 3/3 (100.0%) | 3/3 (100.0%) |
| notatki | `partial` | 3/3 (100.0%) | 3/3 (100.0%) |
| notatki | `contradiction` | 3/3 (100.0%) | 3/4 (75.0%) |
| notatki | `insufficient` | 2/3 (66.7%) | 2/2 (100.0%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 7 | 0 | 0 | 0 | 0 |
| `contradicted` | 0 | 3 | 0 | 0 | 0 |
| `insufficient` | 0 | 1 | 5 | 0 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 3 | 0 | 0 | 0 | 0 |
| `partial` | 0 | 3 | 0 | 0 | 0 |
| `contradiction` | 0 | 0 | 3 | 0 | 0 |
| `insufficient` | 0 | 0 | 1 | 2 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 1 | 0 |
| notatki | 1 | 0 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `P11` | `insufficient` | `contradiction` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `P11` | `P11-C1` | `insufficient` | `contradicted` | 0 |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: brak
- Tezy z błędem: brak

#### `audit-dev-assigned-docs-20261128T235957Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `assigned-docs` |
| Start (UTC) | `2026-11-28T23:59:57.001083+00:00` |
| Przypadki (n) | 12 z 12 |
| Tezy wzorcowe (n) | 16 |
| Zgodność tez | 15/16 (93.8%) |
| Zgodność notatek | 11/12 (91.7%) |
| Niedopasowane tezy wzorcowe (`brak`) | 1 |
| Nadmiarowe tezy systemu | 0 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 2126 ms |
| Czas: p95 | 2301 ms |
| Hash zestawu | `09690b5daa7ac30047ae3072e43b171fc1d18c188a288d5ee2296bebafcc7312` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-dev-assigned-docs-20261128T235957Z`, ID `25d8bdb85399f65b`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=25d8bdb85399f65b |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 7/7 (100.0%) | 7/7 (100.0%) |
| tezy | `contradicted` | 3/3 (100.0%) | 3/3 (100.0%) |
| tezy | `insufficient` | 5/6 (83.3%) | 5/5 (100.0%) |
| notatki | `full` | 3/3 (100.0%) | 3/4 (75.0%) |
| notatki | `partial` | 2/3 (66.7%) | 2/2 (100.0%) |
| notatki | `contradiction` | 3/3 (100.0%) | 3/3 (100.0%) |
| notatki | `insufficient` | 3/3 (100.0%) | 3/3 (100.0%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 7 | 0 | 0 | 0 | 0 |
| `contradicted` | 0 | 3 | 0 | 0 | 0 |
| `insufficient` | 0 | 0 | 5 | 1 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 3 | 0 | 0 | 0 | 0 |
| `partial` | 1 | 2 | 0 | 0 | 0 |
| `contradiction` | 0 | 0 | 3 | 0 | 0 |
| `insufficient` | 0 | 0 | 0 | 3 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 0 | 0 |
| notatki | 0 | 0 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `P05` | `partial` | `full` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `P05` | `P05-C2` | `insufficient` | `brak` | — |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: brak
- Tezy z błędem: brak

#### `audit-dev-assigned-docs-20261129T000029Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `assigned-docs` |
| Start (UTC) | `2026-11-29T00:00:29.507937+00:00` |
| Przypadki (n) | 12 z 12 |
| Tezy wzorcowe (n) | 16 |
| Zgodność tez | 14/16 (87.5%) |
| Zgodność notatek | 11/12 (91.7%) |
| Niedopasowane tezy wzorcowe (`brak`) | 2 |
| Nadmiarowe tezy systemu | 0 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 1910 ms |
| Czas: p95 | 2134 ms |
| Hash zestawu | `09690b5daa7ac30047ae3072e43b171fc1d18c188a288d5ee2296bebafcc7312` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-dev-assigned-docs-20261129T000029Z`, ID `9825c31bf3f2a750`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=9825c31bf3f2a750 |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 6/7 (85.7%) | 6/6 (100.0%) |
| tezy | `contradicted` | 3/3 (100.0%) | 3/3 (100.0%) |
| tezy | `insufficient` | 5/6 (83.3%) | 5/5 (100.0%) |
| notatki | `full` | 3/3 (100.0%) | 3/4 (75.0%) |
| notatki | `partial` | 2/3 (66.7%) | 2/2 (100.0%) |
| notatki | `contradiction` | 3/3 (100.0%) | 3/3 (100.0%) |
| notatki | `insufficient` | 3/3 (100.0%) | 3/3 (100.0%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 6 | 0 | 0 | 1 | 0 |
| `contradicted` | 0 | 3 | 0 | 0 | 0 |
| `insufficient` | 0 | 0 | 5 | 1 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 3 | 0 | 0 | 0 | 0 |
| `partial` | 1 | 2 | 0 | 0 | 0 |
| `contradiction` | 0 | 0 | 3 | 0 | 0 |
| `insufficient` | 0 | 0 | 0 | 3 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 0 | 0 |
| notatki | 0 | 0 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `P06` | `partial` | `full` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `P02` | `P02-C1` | `supported` | `brak` | — |
| `P06` | `P06-C2` | `insufficient` | `brak` | — |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: brak
- Tezy z błędem: brak

#### `audit-dev-full-corpus-20261129T000101Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `full-corpus` |
| Start (UTC) | `2026-11-29T00:01:01.063637+00:00` |
| Przypadki (n) | 12 z 12 |
| Tezy wzorcowe (n) | 16 |
| Zgodność tez | 15/16 (93.8%) |
| Zgodność notatek | 11/12 (91.7%) |
| Niedopasowane tezy wzorcowe (`brak`) | 1 |
| Nadmiarowe tezy systemu | 0 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 2727 ms |
| Czas: p95 | 3300 ms |
| Hash zestawu | `09690b5daa7ac30047ae3072e43b171fc1d18c188a288d5ee2296bebafcc7312` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-dev-full-corpus-20261129T000101Z`, ID `4c8393b572a01725`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=4c8393b572a01725 |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 7/7 (100.0%) | 7/7 (100.0%) |
| tezy | `contradicted` | 3/3 (100.0%) | 3/3 (100.0%) |
| tezy | `insufficient` | 5/6 (83.3%) | 5/5 (100.0%) |
| notatki | `full` | 3/3 (100.0%) | 3/4 (75.0%) |
| notatki | `partial` | 2/3 (66.7%) | 2/2 (100.0%) |
| notatki | `contradiction` | 3/3 (100.0%) | 3/3 (100.0%) |
| notatki | `insufficient` | 3/3 (100.0%) | 3/3 (100.0%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 7 | 0 | 0 | 0 | 0 |
| `contradicted` | 0 | 3 | 0 | 0 | 0 |
| `insufficient` | 0 | 0 | 5 | 1 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 3 | 0 | 0 | 0 | 0 |
| `partial` | 1 | 2 | 0 | 0 | 0 |
| `contradiction` | 0 | 0 | 3 | 0 | 0 |
| `insufficient` | 0 | 0 | 0 | 3 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 0 | 0 |
| notatki | 0 | 0 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `P05` | `partial` | `full` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `P05` | `P05-C2` | `insufficient` | `brak` | — |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: brak
- Tezy z błędem: brak

#### `audit-dev-full-corpus-20261129T000138Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `full-corpus` |
| Start (UTC) | `2026-11-29T00:01:38.494100+00:00` |
| Przypadki (n) | 12 z 12 |
| Tezy wzorcowe (n) | 16 |
| Zgodność tez | 14/16 (87.5%) |
| Zgodność notatek | 10/12 (83.3%) |
| Niedopasowane tezy wzorcowe (`brak`) | 2 |
| Nadmiarowe tezy systemu | 0 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 2526 ms |
| Czas: p95 | 2743 ms |
| Hash zestawu | `09690b5daa7ac30047ae3072e43b171fc1d18c188a288d5ee2296bebafcc7312` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-dev-full-corpus-20261129T000138Z`, ID `3db586e385d79b32`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=3db586e385d79b32 |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 7/7 (100.0%) | 7/7 (100.0%) |
| tezy | `contradicted` | 3/3 (100.0%) | 3/3 (100.0%) |
| tezy | `insufficient` | 4/6 (66.7%) | 4/4 (100.0%) |
| notatki | `full` | 3/3 (100.0%) | 3/5 (60.0%) |
| notatki | `partial` | 1/3 (33.3%) | 1/1 (100.0%) |
| notatki | `contradiction` | 3/3 (100.0%) | 3/3 (100.0%) |
| notatki | `insufficient` | 3/3 (100.0%) | 3/3 (100.0%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 7 | 0 | 0 | 0 | 0 |
| `contradicted` | 0 | 3 | 0 | 0 | 0 |
| `insufficient` | 0 | 0 | 4 | 2 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 3 | 0 | 0 | 0 | 0 |
| `partial` | 2 | 1 | 0 | 0 | 0 |
| `contradiction` | 0 | 0 | 3 | 0 | 0 |
| `insufficient` | 0 | 0 | 0 | 3 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 0 | 0 |
| notatki | 0 | 0 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `P05` | `partial` | `full` |
| `P06` | `partial` | `full` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `P05` | `P05-C2` | `insufficient` | `brak` | — |
| `P06` | `P06-C2` | `insufficient` | `brak` | — |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: brak
- Tezy z błędem: brak

#### `audit-dev-full-corpus-20261129T000216Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `full-corpus` |
| Start (UTC) | `2026-11-29T00:02:16.502441+00:00` |
| Przypadki (n) | 12 z 12 |
| Tezy wzorcowe (n) | 16 |
| Zgodność tez | 13/16 (81.2%) |
| Zgodność notatek | 9/12 (75.0%) |
| Niedopasowane tezy wzorcowe (`brak`) | 1 |
| Nadmiarowe tezy systemu | 0 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 2588 ms |
| Czas: p95 | 2854 ms |
| Hash zestawu | `09690b5daa7ac30047ae3072e43b171fc1d18c188a288d5ee2296bebafcc7312` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-dev-full-corpus-20261129T000216Z`, ID `d2be0945fd698ee7`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=d2be0945fd698ee7 |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 6/7 (85.7%) | 6/7 (85.7%) |
| tezy | `contradicted` | 2/3 (66.7%) | 2/2 (100.0%) |
| tezy | `insufficient` | 5/6 (83.3%) | 5/6 (83.3%) |
| notatki | `full` | 2/3 (66.7%) | 2/4 (50.0%) |
| notatki | `partial` | 2/3 (66.7%) | 2/3 (66.7%) |
| notatki | `contradiction` | 2/3 (66.7%) | 2/2 (100.0%) |
| notatki | `insufficient` | 3/3 (100.0%) | 3/3 (100.0%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 6 | 0 | 1 | 0 | 0 |
| `contradicted` | 1 | 2 | 0 | 0 | 0 |
| `insufficient` | 0 | 0 | 5 | 1 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 2 | 1 | 0 | 0 | 0 |
| `partial` | 1 | 2 | 0 | 0 | 0 |
| `contradiction` | 1 | 0 | 2 | 0 | 0 |
| `insufficient` | 0 | 0 | 0 | 3 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 0 | 0 |
| notatki | 0 | 0 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `P02` | `full` | `partial` |
| `P06` | `partial` | `full` |
| `P09` | `contradiction` | `full` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `P02` | `P02-C2` | `supported` | `insufficient` | 1 |
| `P06` | `P06-C2` | `insufficient` | `brak` | — |
| `P09` | `P09-C1` | `contradicted` | `supported` | 0 |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: brak
- Tezy z błędem: brak

## Test

Pochodzenie etykiet (zestaw `5a0a66e94b15`): źródła są sprzeczne. Według `label_origin` zestawu sprawy, tezy i etykiety napisał asystent AI na prośbę użytkownika i człowiek nie oznaczył ich niezależnie. Według oświadczenia użytkownika z 2026-11-29, złożonego po testach, napisał je człowiek bez AI. Pochodzenia zdania w `label_origin` nie wyjaśniono, a oświadczenia nie zweryfikowano.

### Rozrzut między przebiegami

| Przebieg | Zakres | Ważność | Zgodność tez | Zgodność notatek | Mediana | p95 |
| --- | --- | --- | --- | --- | --- | --- |
| `audit-test-assigned-docs-20261129T120302Z` | `assigned-docs` | ważny | 42/50 (84.0%) | 20/24 (83.3%) | 2403 ms | 2657 ms |
| `audit-test-assigned-docs-20261129T120420Z` | `assigned-docs` | ważny | 44/50 (88.0%) | 20/24 (83.3%) | 2403 ms | 2673 ms |
| `audit-test-assigned-docs-20261129T120521Z` | `assigned-docs` | ważny | 46/50 (92.0%) | 20/24 (83.3%) | 2429 ms | 2810 ms |
| `audit-test-full-corpus-20261129T120627Z` | `full-corpus` | ważny | 45/50 (90.0%) | 21/24 (87.5%) | 3047 ms | 3850 ms |
| `audit-test-full-corpus-20261129T120747Z` | `full-corpus` | ważny | 42/50 (84.0%) | 19/24 (79.2%) | 3108 ms | 3390 ms |
| `audit-test-full-corpus-20261129T120905Z` | `full-corpus` | ważny | 41/50 (82.0%) | 19/24 (79.2%) | 2957 ms | 3702 ms |

### Zestawienie zakresów

Najmniejsza i największa wartość z ważnych przebiegów.

| Miara | `assigned-docs` | `full-corpus` |
| --- | --- | --- |
| Ważne przebiegi | 3 | 3 |
| Zgodność tez | 42/50 (84.0%) – 46/50 (92.0%) | 41/50 (82.0%) – 45/50 (90.0%) |
| Zgodność notatek | 20/24 (83.3%) | 19/24 (79.2%) – 21/24 (87.5%) |
| Tezy `supported` | 21/25 (84.0%) – 23/25 (92.0%) | 20/25 (80.0%) – 22/25 (88.0%) |
| Tezy `contradicted` | 4/6 (66.7%) – 5/6 (83.3%) | 4/6 (66.7%) – 5/6 (83.3%) |
| Tezy `insufficient` | 16/19 (84.2%) – 18/19 (94.7%) | 17/19 (89.5%) – 18/19 (94.7%) |
| Notatki `full` | 6/6 (100.0%) | 4/6 (66.7%) – 5/6 (83.3%) |
| Notatki `partial` | 4/6 (66.7%) – 5/6 (83.3%) | 4/6 (66.7%) – 6/6 (100.0%) |
| Notatki `contradiction` | 4/6 (66.7%) – 5/6 (83.3%) | 4/6 (66.7%) – 5/6 (83.3%) |
| Notatki `insufficient` | 5/6 (83.3%) | 6/6 (100.0%) |
| Tezy: brak dowodu → sprzeczność | 1 | 0 |
| Tezy: sprzeczność → brak dowodu | 0 | 0 |
| Notatki: brak dowodu → sprzeczność | 1 | 0 |
| Notatki: sprzeczność → brak dowodu | 0 | 0 – 1 |
| Niedopasowane tezy wzorcowe | 1 – 5 | 2 – 5 |
| Nadmiarowe tezy | 0 | 0 – 1 |
| Nieudane audyty | 0 | 0 |
| Notatki jako `błąd` | 0 | 0 |
| Czas: mediana | 2403 ms – 2429 ms | 2957 ms – 3108 ms |
| Czas: p95 | 2657 ms – 2810 ms | 3390 ms – 3850 ms |

### Przebiegi

#### `audit-test-assigned-docs-20261129T120302Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `assigned-docs` |
| Start (UTC) | `2026-11-29T12:03:02.007173+00:00` |
| Przypadki (n) | 24 z 24 |
| Tezy wzorcowe (n) | 50 |
| Zgodność tez | 42/50 (84.0%) |
| Zgodność notatek | 20/24 (83.3%) |
| Niedopasowane tezy wzorcowe (`brak`) | 5 |
| Nadmiarowe tezy systemu | 0 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 2403 ms |
| Czas: p95 | 2657 ms |
| Hash zestawu | `5a0a66e94b157a73241778c766503b2d309fe26505111237be404e21c122f8d3` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-test-assigned-docs-20261129T120302Z`, ID `78a25117e22e6279`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=78a25117e22e6279 |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 21/25 (84.0%) | 21/21 (100.0%) |
| tezy | `contradicted` | 5/6 (83.3%) | 5/6 (83.3%) |
| tezy | `insufficient` | 16/19 (84.2%) | 16/18 (88.9%) |
| notatki | `full` | 6/6 (100.0%) | 6/8 (75.0%) |
| notatki | `partial` | 4/6 (66.7%) | 4/4 (100.0%) |
| notatki | `contradiction` | 5/6 (83.3%) | 5/6 (83.3%) |
| notatki | `insufficient` | 5/6 (83.3%) | 5/6 (83.3%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 21 | 0 | 2 | 2 | 0 |
| `contradicted` | 0 | 5 | 0 | 1 | 0 |
| `insufficient` | 0 | 1 | 16 | 2 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 6 | 0 | 0 | 0 | 0 |
| `partial` | 1 | 4 | 0 | 1 | 0 |
| `contradiction` | 1 | 0 | 5 | 0 | 0 |
| `insufficient` | 0 | 0 | 1 | 5 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 1 | 0 |
| notatki | 1 | 0 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `T02` | `partial` | `insufficient` |
| `T10` | `partial` | `full` |
| `T12` | `insufficient` | `contradiction` |
| `T15` | `contradiction` | `full` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `T01` | `T01-C2` | `supported` | `brak` | — |
| `T02` | `T02-C1` | `supported` | `insufficient` | 0 |
| `T10` | `T10-C2` | `insufficient` | `brak` | — |
| `T12` | `T12-C1` | `insufficient` | `contradicted` | 0 |
| `T15` | `T15-C1` | `contradicted` | `brak` | — |
| `T18` | `T18-C1` | `supported` | `brak` | — |
| `T22` | `T22-C2` | `supported` | `insufficient` | 1 |
| `T23` | `T23-C3` | `insufficient` | `brak` | — |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: brak
- Tezy z błędem: brak

#### `audit-test-assigned-docs-20261129T120420Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `assigned-docs` |
| Start (UTC) | `2026-11-29T12:04:20.109694+00:00` |
| Przypadki (n) | 24 z 24 |
| Tezy wzorcowe (n) | 50 |
| Zgodność tez | 44/50 (88.0%) |
| Zgodność notatek | 20/24 (83.3%) |
| Niedopasowane tezy wzorcowe (`brak`) | 4 |
| Nadmiarowe tezy systemu | 0 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 2403 ms |
| Czas: p95 | 2673 ms |
| Hash zestawu | `5a0a66e94b157a73241778c766503b2d309fe26505111237be404e21c122f8d3` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-test-assigned-docs-20261129T120420Z`, ID `23669ea414a6fd4f`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=23669ea414a6fd4f |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 23/25 (92.0%) | 23/23 (100.0%) |
| tezy | `contradicted` | 4/6 (66.7%) | 4/5 (80.0%) |
| tezy | `insufficient` | 17/19 (89.5%) | 17/18 (94.4%) |
| notatki | `full` | 6/6 (100.0%) | 6/8 (75.0%) |
| notatki | `partial` | 5/6 (83.3%) | 5/6 (83.3%) |
| notatki | `contradiction` | 4/6 (66.7%) | 4/5 (80.0%) |
| notatki | `insufficient` | 5/6 (83.3%) | 5/5 (100.0%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 23 | 0 | 1 | 1 | 0 |
| `contradicted` | 0 | 4 | 0 | 2 | 0 |
| `insufficient` | 0 | 1 | 17 | 1 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 6 | 0 | 0 | 0 | 0 |
| `partial` | 1 | 5 | 0 | 0 | 0 |
| `contradiction` | 1 | 1 | 4 | 0 | 0 |
| `insufficient` | 0 | 0 | 1 | 5 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 1 | 0 |
| notatki | 1 | 0 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `T10` | `partial` | `full` |
| `T12` | `insufficient` | `contradiction` |
| `T15` | `contradiction` | `full` |
| `T23` | `contradiction` | `partial` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `T10` | `T10-C2` | `insufficient` | `brak` | — |
| `T12` | `T12-C1` | `insufficient` | `contradicted` | 0 |
| `T15` | `T15-C1` | `contradicted` | `brak` | — |
| `T18` | `T18-C1` | `supported` | `brak` | — |
| `T22` | `T22-C2` | `supported` | `insufficient` | 1 |
| `T23` | `T23-C1` | `contradicted` | `brak` | — |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: brak
- Tezy z błędem: brak

#### `audit-test-assigned-docs-20261129T120521Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `assigned-docs` |
| Start (UTC) | `2026-11-29T12:05:21.507922+00:00` |
| Przypadki (n) | 24 z 24 |
| Tezy wzorcowe (n) | 50 |
| Zgodność tez | 46/50 (92.0%) |
| Zgodność notatek | 20/24 (83.3%) |
| Niedopasowane tezy wzorcowe (`brak`) | 1 |
| Nadmiarowe tezy systemu | 0 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 2429 ms |
| Czas: p95 | 2810 ms |
| Hash zestawu | `5a0a66e94b157a73241778c766503b2d309fe26505111237be404e21c122f8d3` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-test-assigned-docs-20261129T120521Z`, ID `3a1bc852e351c4b5`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=3a1bc852e351c4b5 |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 23/25 (92.0%) | 23/23 (100.0%) |
| tezy | `contradicted` | 5/6 (83.3%) | 5/6 (83.3%) |
| tezy | `insufficient` | 18/19 (94.7%) | 18/20 (90.0%) |
| notatki | `full` | 6/6 (100.0%) | 6/6 (100.0%) |
| notatki | `partial` | 4/6 (66.7%) | 4/5 (80.0%) |
| notatki | `contradiction` | 5/6 (83.3%) | 5/6 (83.3%) |
| notatki | `insufficient` | 5/6 (83.3%) | 5/7 (71.4%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 23 | 0 | 2 | 0 | 0 |
| `contradicted` | 0 | 5 | 0 | 1 | 0 |
| `insufficient` | 0 | 1 | 18 | 0 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 6 | 0 | 0 | 0 | 0 |
| `partial` | 0 | 4 | 0 | 2 | 0 |
| `contradiction` | 0 | 1 | 5 | 0 | 0 |
| `insufficient` | 0 | 0 | 1 | 5 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 1 | 0 |
| notatki | 1 | 0 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `T02` | `partial` | `insufficient` |
| `T10` | `partial` | `insufficient` |
| `T12` | `insufficient` | `contradiction` |
| `T23` | `contradiction` | `partial` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `T02` | `T02-C1` | `supported` | `insufficient` | 0 |
| `T10` | `T10-C1` | `supported` | `insufficient` | 0 |
| `T12` | `T12-C1` | `insufficient` | `contradicted` | 0 |
| `T23` | `T23-C1` | `contradicted` | `brak` | — |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: brak
- Tezy z błędem: brak

#### `audit-test-full-corpus-20261129T120627Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `full-corpus` |
| Start (UTC) | `2026-11-29T12:06:27.045064+00:00` |
| Przypadki (n) | 24 z 24 |
| Tezy wzorcowe (n) | 50 |
| Zgodność tez | 45/50 (90.0%) |
| Zgodność notatek | 21/24 (87.5%) |
| Niedopasowane tezy wzorcowe (`brak`) | 2 |
| Nadmiarowe tezy systemu | 1 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 3047 ms |
| Czas: p95 | 3850 ms |
| Hash zestawu | `5a0a66e94b157a73241778c766503b2d309fe26505111237be404e21c122f8d3` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-test-full-corpus-20261129T120627Z`, ID `b4340918270a2502`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=b4340918270a2502 |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 22/25 (88.0%) | 22/22 (100.0%) |
| tezy | `contradicted` | 5/6 (83.3%) | 5/5 (100.0%) |
| tezy | `insufficient` | 18/19 (94.7%) | 18/21 (85.7%) |
| notatki | `full` | 4/6 (66.7%) | 4/4 (100.0%) |
| notatki | `partial` | 6/6 (100.0%) | 6/8 (75.0%) |
| notatki | `contradiction` | 5/6 (83.3%) | 5/5 (100.0%) |
| notatki | `insufficient` | 6/6 (100.0%) | 6/7 (85.7%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 22 | 0 | 3 | 0 | 0 |
| `contradicted` | 0 | 5 | 0 | 1 | 0 |
| `insufficient` | 0 | 0 | 18 | 1 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 4 | 2 | 0 | 0 | 0 |
| `partial` | 0 | 6 | 0 | 0 | 0 |
| `contradiction` | 0 | 0 | 5 | 1 | 0 |
| `insufficient` | 0 | 0 | 0 | 6 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 0 | 0 |
| notatki | 0 | 1 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `T01` | `full` | `partial` |
| `T09` | `full` | `partial` |
| `T15` | `contradiction` | `insufficient` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `T01` | `T01-C2` | `supported` | `insufficient` | 1 |
| `T09` | `T09-C2` | `supported` | `insufficient` | 1 |
| `T15` | `T15-C1` | `contradicted` | `brak` | — |
| `T15` | `T15-C2` | `supported` | `insufficient` | 0 |
| `T23` | `T23-C3` | `insufficient` | `brak` | — |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: `T22` (claim_index 0)
- Tezy z błędem: brak

#### `audit-test-full-corpus-20261129T120747Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `full-corpus` |
| Start (UTC) | `2026-11-29T12:07:47.567226+00:00` |
| Przypadki (n) | 24 z 24 |
| Tezy wzorcowe (n) | 50 |
| Zgodność tez | 42/50 (84.0%) |
| Zgodność notatek | 19/24 (79.2%) |
| Niedopasowane tezy wzorcowe (`brak`) | 4 |
| Nadmiarowe tezy systemu | 0 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 3108 ms |
| Czas: p95 | 3390 ms |
| Hash zestawu | `5a0a66e94b157a73241778c766503b2d309fe26505111237be404e21c122f8d3` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-test-full-corpus-20261129T120747Z`, ID `be615fb0f7d66207`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=be615fb0f7d66207 |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 21/25 (84.0%) | 21/22 (95.5%) |
| tezy | `contradicted` | 4/6 (66.7%) | 4/4 (100.0%) |
| tezy | `insufficient` | 17/19 (89.5%) | 17/20 (85.0%) |
| notatki | `full` | 5/6 (83.3%) | 5/8 (62.5%) |
| notatki | `partial` | 4/6 (66.7%) | 4/5 (80.0%) |
| notatki | `contradiction` | 4/6 (66.7%) | 4/4 (100.0%) |
| notatki | `insufficient` | 6/6 (100.0%) | 6/7 (85.7%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 21 | 0 | 3 | 1 | 0 |
| `contradicted` | 1 | 4 | 0 | 1 | 0 |
| `insufficient` | 0 | 0 | 17 | 2 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 5 | 1 | 0 | 0 | 0 |
| `partial` | 1 | 4 | 0 | 1 | 0 |
| `contradiction` | 2 | 0 | 4 | 0 | 0 |
| `insufficient` | 0 | 0 | 0 | 6 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 0 | 0 |
| notatki | 0 | 0 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `T01` | `full` | `partial` |
| `T10` | `partial` | `full` |
| `T15` | `contradiction` | `full` |
| `T22` | `partial` | `insufficient` |
| `T23` | `contradiction` | `full` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `T01` | `T01-C2` | `supported` | `insufficient` | 1 |
| `T10` | `T10-C2` | `insufficient` | `brak` | — |
| `T15` | `T15-C1` | `contradicted` | `brak` | — |
| `T18` | `T18-C1` | `supported` | `brak` | — |
| `T22` | `T22-C1` | `supported` | `insufficient` | 0 |
| `T22` | `T22-C2` | `supported` | `insufficient` | 1 |
| `T23` | `T23-C1` | `contradicted` | `supported` | 0 |
| `T23` | `T23-C3` | `insufficient` | `brak` | — |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: brak
- Tezy z błędem: brak

#### `audit-test-full-corpus-20261129T120905Z`

| Pole | Wartość |
| --- | --- |
| Ważność | ważny |
| Zakres | `full-corpus` |
| Start (UTC) | `2026-11-29T12:09:05.403750+00:00` |
| Przypadki (n) | 24 z 24 |
| Tezy wzorcowe (n) | 50 |
| Zgodność tez | 41/50 (82.0%) |
| Zgodność notatek | 19/24 (79.2%) |
| Niedopasowane tezy wzorcowe (`brak`) | 5 |
| Nadmiarowe tezy systemu | 0 |
| Audyty bez tez | 0 |
| Nieudane audyty | 0 |
| Audyty z błędem tezy | 0 |
| Tezy systemu z błędem (także nadmiarowe) | 0 |
| Tezy wzorcowe jako `błąd` | 0 |
| Notatki jako `błąd` | 0 |
| Spadki do BM25 | 0 |
| Brakujące wektory | brak danych |
| Commit git | `brak danych` |
| Niezatwierdzone zmiany | brak danych |
| Czas: mediana | 2957 ms |
| Czas: p95 | 3702 ms |
| Hash zestawu | `5a0a66e94b157a73241778c766503b2d309fe26505111237be404e21c122f8d3` |
| Hash konfiguracji | `489cd1d2df0f5820cab66965b33df6b73ae7be808ee3c60a87db27f5c6fdd6e5` |
| Reguły oceny | `audit-scoring@v1` |
| Langfuse | `audit-test-full-corpus-20261129T120905Z`, ID `3466eab3de25a8e7`, https://cloud.langfuse.com/project/cmwvw8e6b005sad0j1e1fcunw/experiments/results?baseline=3466eab3de25a8e7 |

##### Kategorie

| Poziom | Kategoria | Zgodność (trafne / wzorcowe) | Precyzja (trafne / przewidziane) |
| --- | --- | --- | --- |
| tezy | `supported` | 20/25 (80.0%) | 20/20 (100.0%) |
| tezy | `contradicted` | 4/6 (66.7%) | 4/4 (100.0%) |
| tezy | `insufficient` | 17/19 (89.5%) | 17/21 (81.0%) |
| notatki | `full` | 5/6 (83.3%) | 5/7 (71.4%) |
| notatki | `partial` | 4/6 (66.7%) | 4/4 (100.0%) |
| notatki | `contradiction` | 4/6 (66.7%) | 4/4 (100.0%) |
| notatki | `insufficient` | 6/6 (100.0%) | 6/9 (66.7%) |

Precyzja tez liczy tylko tezy dopasowane (bez nadmiarowych).

##### Macierz tez (wiersze: wzorzec)

| Wzorzec | `supported` | `contradicted` | `insufficient` | `brak` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `supported` | 20 | 0 | 4 | 1 | 0 |
| `contradicted` | 0 | 4 | 0 | 2 | 0 |
| `insufficient` | 0 | 0 | 17 | 2 | 0 |

##### Macierz notatek (wiersze: wzorzec)

| Wzorzec | `full` | `partial` | `contradiction` | `insufficient` | `błąd` |
| --- | --- | --- | --- | --- | --- |
| `full` | 5 | 0 | 0 | 1 | 0 |
| `partial` | 1 | 4 | 0 | 1 | 0 |
| `contradiction` | 1 | 0 | 4 | 1 | 0 |
| `insufficient` | 0 | 0 | 0 | 6 | 0 |

##### Pomylenie braku dowodu ze sprzecznością

| Poziom | brak dowodu → sprzeczność | sprzeczność → brak dowodu |
| --- | --- | --- |
| tezy | 0 | 0 |
| notatki | 0 | 1 |

##### Błędne wyniki: notatki

| Przypadek | Wzorzec | Wynik |
| --- | --- | --- |
| `T01` | `full` | `insufficient` |
| `T02` | `partial` | `insufficient` |
| `T10` | `partial` | `full` |
| `T15` | `contradiction` | `insufficient` |
| `T23` | `contradiction` | `full` |

##### Błędne wyniki: tezy

| Przypadek | Teza | Wzorzec | Wynik | claim_index systemu |
| --- | --- | --- | --- | --- |
| `T01` | `T01-C1` | `supported` | `brak` | — |
| `T01` | `T01-C2` | `supported` | `insufficient` | 0 |
| `T02` | `T02-C1` | `supported` | `insufficient` | 0 |
| `T10` | `T10-C2` | `insufficient` | `brak` | — |
| `T15` | `T15-C1` | `contradicted` | `brak` | — |
| `T15` | `T15-C2` | `supported` | `insufficient` | 0 |
| `T18` | `T18-C2` | `supported` | `insufficient` | 1 |
| `T23` | `T23-C1` | `contradicted` | `brak` | — |
| `T23` | `T23-C3` | `insufficient` | `brak` | — |

- Nieudane audyty: brak
- Audyty bez tez: brak
- Nadmiarowe tezy: brak
- Tezy z błędem: brak

## Ograniczenia

- Autorstwo etykiet testowych jest sporne, więc wyniku testu nie należy traktować jako potwierdzonej zgodności z niezależnymi ludzkimi etykietami.
- Pilotaż (dev) to tylko 3 sprawy źródłowe w skorelowanych wariantach, więc przypadki dev nie są niezależne.
- Próba jest mała, więc p95 czasu jest bliskie maksimum.
- Zakres `assigned-docs` nie mierzy błędów wyszukiwania w korpusie.
- W zakresie `full-corpus` etykiety mogą nie obowiązywać, bo przygotowano je względem przypisanych dokumentów. Ten tryb jest tylko informacyjny.
- Czas obejmuje wykonanie grafu audytu, bez API i bez zapisu postępu.
