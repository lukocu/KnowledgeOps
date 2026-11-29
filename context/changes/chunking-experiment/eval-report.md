# S-12: strategie chunkingu — wyniki i decyzja

Data przebiegów: 2026-11-29.

## Decyzja

**Według zamrożonej reguły wygrywa `context-v1`** (fragmenty `sections-v1` z krótkim kontekstem dopisanym przez LLM). Punkt odniesienia to `sections-v1`.

Ta zmiana nie przełącza produkcji. Domyślnym zestawem aplikacji nadal jest `sections-v1`.

**Warunek cytatów nie rozstrzyga stabilnie** (sekcja „Niestabilność warunku cytatów”). Te dane pokazują przewagę `context-v1` w wyszukiwaniu, nie w jakości cytatów.

**Zalecenie:** jeśli przełączenie na `context-v1` ma być rozważane, to w osobnej zmianie, a jego podstawą jest przewaga w wyszukiwaniu. Przed przełączeniem powinna ona zmierzyć wyszukiwanie i odpowiedzi na pełnym korpusie i brać pod uwagę także odmowy, których reguła nie obejmuje. Decyzję o jej otwarciu i o przełączeniu podejmuje użytkownik.

## Uzasadnienie

Reguła (zamrożona 2026-11-29T22:15:46Z, przed testem): na dev przy `hybrid` wariant musi mieć więcej trafień `recall_docs@8` niż `sections-v1` i nie niższe wsparcie cytatów. Remis rozstrzyga recall przy budżecie 12 000 znaków, potem mniej tokenów odpowiedzi. Wsparcie cytatów to udział wspartych tez na pytaniach z odpowiedzią w korpusie.

| Wariant | Trafienia `docs@8`, dev (n=175) | Wsparte tezy, dev | Wynik reguły |
| --- | --- | --- | --- |
| `sections-v1` | 130 | 27/28 (96,4%) | punkt odniesienia |
| `chars-v1` | 131 | 31/31 (100%) | kwalifikuje się, mniej trafień niż `context-v1` |
| `separators-v1` | 130 | 29/29 (100%) | odpada: nie ma więcej trafień |
| `context-v1` | **136** | 30/31 (96,8%) | **wygrywa** |
| `topics-v1` | 120 | 25/25 (100%) | odpada: mniej trafień |

`context-v1` i `sections-v1` mają na dev po jednej niewspartej tezie. Różnica 96,8% do 96,4% wynika tylko z liczby tez.

### Niestabilność warunku cytatów

*Korekta po przeglądzie implementacji (F1). Pierwsza wersja raportu mówiła, że płatne ewaluacje uruchomiono raz. To było nieprawdą.*

Przy próbie z kroku 4.4 (zamrożenie próbne, `data/evals/decision-proba.json`) `sections-v1` i `chars-v1` dostały wcześniej po jednym przebiegu `eval-abstention --split dev`. Miały ten sam `config_sha256` i `state_sha256` co przebiegi użyte w decyzji.

| Dev | `sections-v1`, próba | `sections-v1`, decyzja | `chars-v1`, próba | `chars-v1`, decyzja |
| --- | --- | --- | --- | --- |
| Przebieg `abstention-dev-20261129T…` | `191637Z` | `220757Z` | `191733Z` | `220853Z` |
| Wsparte tezy (jak w regule) | 26/26 (100%) | 27/28 (96,4%) | 32/34 (94,1%) | 31/31 (100%) |
| Poprawne odmowy (n=20) | 16 | 17 | 17 | 17 |
| Błędne odmowy (n=27) | 7 | 6 | 5 | 5 |

Wynik reguły zależy od tego, który przebieg się weźmie. Trafienia wyszukiwania i przebiegi pozostałych wariantów są w każdym wierszu te same:

| Przebieg `sections-v1` | Przebieg `chars-v1` | Wynik reguły |
| --- | --- | --- |
| decyzja | decyzja | `context-v1` (zamrożona decyzja) |
| decyzja | próba | `context-v1` |
| próba | decyzja | `chars-v1` |
| próba | próba | `sections-v1` |

Zamrożona decyzja korzysta z późniejszego, kompletnego zestawu przebiegów pięciu wariantów i zostaje bez zmian. `context-v1` i pozostałe warianty mają po jednym przebiegu, więc ich zmienność nie jest znana. Wyniki wyszukiwania na dev i teście od tych przebiegów nie zależą.

## Test (jeden przebieg, `context-v1` i `sections-v1`)

Test służył tylko sprawdzeniu. Po nim nie zmieniono decyzji, reguły ani promptów.

### Wyszukiwanie (n=413, bez błędów zapytań)

| Metoda, `recall_docs@8` | `sections-v1` | `context-v1` |
| --- | --- | --- |
| `hybrid` | 294 (71,2%) | 315 (76,3%) |
| `vector` | 296 (71,7%) | 326 (78,9%) |
| `bm25` | 261 (63,2%) | 270 (65,4%) |

- Przy `hybrid` tylko `context-v1` trafił w 24 pytaniach, a tylko `sections-v1` w 3. Dokładny test McNemara: p ≈ 0,00005. Dotyczy tylko tej miary wyszukiwania, jest informacyjny i nie obejmuje odpowiedzi.
- W obu wariantach `vector` wypadł na teście nie gorzej niż `hybrid`. Metody wyszukiwania ten eksperyment nie wybierał (decyzja S-04), więc nic tu nie zmieniamy.

### Odpowiedzi (114 pytań na wariant, ocenione 114/114, bez spadków do BM25)

| Miara | `sections-v1` | `context-v1` |
| --- | --- | --- |
| Poprawne odmowy, pytania bez pokrycia (n=46) | 38 | 39 |
| Błędne odmowy, pytania z odpowiedzią w korpusie (n=68) | 13 | 12 |
| Udzielone odpowiedzi / odmowy (n=114) | 63 / 51 | 63 / 51 |
| Wsparte tezy, pytania z odpowiedzią w korpusie (jak w regule) | 74/75 (98,7%) | 95/97 (97,9%) |
| Wsparte tezy, wszystkie odpowiedzi (`citation_support_claim_rate`) | 98,8% | 98,1% |
| Zgodność ze wzorcem: pełna / częściowa / błędna (n=31) | 10 / 14 / 7 | 13 / 13 / 5 |
| Tokeny odpowiedzi na pytanie, bez sędziego | 4514,0 | 4610,9 |

**Na teście warunek cytatów z reguły nie byłby spełniony:** `context-v1` ma niższe wsparcie niż `sections-v1` (2 niewsparte tezy wobec 1). Reguła dotyczy dev i decyzja zostaje, ale przewagi `context-v1` w jakości cytatów te dane nie pokazują.

## Czego reguła nie obejmuje: odmowy

| Dev | `sections-v1` | `chars-v1` | `separators-v1` | `context-v1` | `topics-v1` |
| --- | --- | --- | --- | --- | --- |
| Poprawne odmowy (n=20) | 17 | 17 | 17 | **14** | 19 |
| Błędne odmowy (n=27) | 6 | 5 | 3 | 2 | 9 |
| Odpowiedzi / odmowy (n=47) | 24 / 23 | 25 / 22 | 27 / 20 | 31 / 16 | 19 / 28 |
| Zgodność ze wzorcem: pełna / częściowa / błędna | 5 / 4 / 3 | 8 / 5 / 1 | 6 / 6 / 2 | 6 / 6 / 3 | 3 / 3 / 4 |

Na dev `context-v1` częściej odpowiadał: mniej błędnych odmów, ale też mniej poprawnych (14/20 wobec 17/20). Na teście słabsze odmawianie się nie powtórzyło (39/46 wobec 38/46). Reguły po zobaczeniu wyników nie zmieniono.

## Tabele z `eval-report-chunking`

Recall to udział pytań: `docs@8` / `chunks@8` / budżet 12 000 znaków. Testowe przebiegi odpowiedzi nie wchodzą do tego raportu, są w sekcji „Test”.

| Wariant | Fragmenty / mediana znaków | Dev (n=175) | Test (n=413) | Cytaty, dev |
| --- | --- | --- | --- | --- |
| `sections-v1` | 22007 / 1104 | 0,743 / 0,737 / 0,754 | 0,712 / 0,697 / 0,738 | 0,964 (n=28 tez) |
| `chars-v1` | 17603 / 1491 | 0,749 / 0,749 / 0,749 | nie uruchomiono | 1,000 (n=31 tez) |
| `separators-v1` | 19405 / 1293 | 0,743 / 0,737 / 0,749 | nie uruchomiono | 1,000 (n=29 tez) |
| `context-v1` | 22007 / 1104 | 0,777 / 0,754 / 0,771 | 0,763 / 0,748 / 0,772 | 0,968 (n=31 tez) |
| `topics-v1` | 41615 / 373 | 0,686 / 0,669 / 0,737 | nie uruchomiono | 1,000 (n=25 tez) |

Tokeny (suma / średnia / mediana) i średni koszt na pytanie, przebiegi dev (n=47, 0 nieudanych pytań):

| Wariant | Tokeny: odpowiedź | Tokeny: sędzia | USD/pytanie: odpowiedź | USD/pytanie: sędzia |
| --- | --- | --- | --- | --- |
| `sections-v1` | 214127 / 4555,9 / 4380 | 43112 / 917,3 / 1097 | 0,001755 | 0,000404 |
| `chars-v1` | 239907 / 5104,4 / 4978 | 49889 / 1061,5 / 1234 | 0,001976 | 0,000461 |
| `separators-v1` | 221443 / 4711,6 / 4629 | 49289 / 1048,7 / 1295 | 0,001816 | 0,000458 |
| `context-v1` | 211404 / 4498,0 / 4428 | 53878 / 1146,3 / 1286 | 0,001762 | 0,000493 |
| `topics-v1` | 169987 / 3616,7 / 3460 | 35489 / 755,1 / 0 | 0,001405 | 0,000330 |

Mediana sędziego 0 przy `topics-v1`: sędzia nie jest wołany po odmowie, a odmów było ponad połowę.

Budowa wariantów:

| Wariant | Koszt budowy (LLM) | Wywołania | Czas chunkingu LLM | Embeddingi (GPU) | Fallbacki |
| --- | --- | --- | --- | --- | --- |
| `sections-v1` | 0 | 0 | — | 494,4 s | nie dotyczy |
| `chars-v1` | 0 | 0 | — | 355,0 s | nie dotyczy |
| `separators-v1` | 0 | 0 | — | 461,7 s | nie dotyczy |
| `context-v1` | **brak danych** | 22044 | 2495 s | 536,1 s | 0 fragmentów |
| `topics-v1` | 0,8476 USD | 5985 | 911 s | 705,6 s | 18 dokumentów |

- **`context-v1`:** 11 wywołań nie zwróciło zużycia, więc pełny koszt jest nieznany. Ze znanych tokenów (42 843 149 wejścia, 1 217 825 wyjścia) wychodzi co najmniej 3,10 USD. Brakujących wywołań nie doszacowano.
- **`topics-v1`:** wszystkie 18 fallbacków to dokumenty dłuższe niż 24 000 znaków.
- **Czasy embeddingów nie są wprost porównywalne.** Część wektorów użyto ponownie po zgodnym hashu tekstu: `topics-v1` 8151, świeży `sections-v1` 919, `separators-v1` 472, `context-v1` 6.
- Kontekst `context-v1` ma medianę 247 znaków i maksimum 397.

Przeliczenie na pełny korpus (szacunek z proporcji, nie pomiar): przy około 105 tys. fragmentów zamiast 22 tys. budowa `context-v1` na tym samym modelu to rząd 15 USD.

## Koszt przebiegów odpowiedzi

| Przebiegi | Tokeny wejścia / wyjścia | USD |
| --- | --- | --- |
| Dev użyte w decyzji, 5 wariantów po 47 pytań | 1 232 184 / 56 341 | ok. 0,51 |
| Dev z próby 4.4, 2 warianty po 47 pytań | 528 920 / 25 033 | ok. 0,22 |
| Test, 2 warianty po 114 pytań | 1 224 020 / 64 015 | ok. 0,53 (`sections-v1` 0,26, `context-v1` 0,27) |
| **Razem** | 2 985 124 / 145 389 | **ok. 1,26** |

To wyliczenie z tokenów zapisanych w przebiegach (odpowiedź i sędzia) i cennika, nie rachunek dostawcy. Nie obejmuje niezapisanych ponowień.

## Ceny

Sprawdzone 2026-11-29, zapisane w `backend/evals/chunking/prices.json`.

| Model | Rola | USD / 1M wejście | USD / 1M wyjście | Źródło |
| --- | --- | --- | --- | --- |
| `gemini-3.5-flash-lite` | odpowiedzi i sędzia | 0,30 | 2,50 | https://aistudio.google.com/docs/pricing (płatny Standard) |
| `qwen/qwen3.5-flash-02-23` | budowa wariantów LLM | 0,065 | 0,26 | https://openrouter.ai/qwen/qwen3.5-flash-02-23 (dostawca Alibaba Cloud Int.) |

## Ograniczenia

- **Podkorpus:** 6000 z 28 481 dokumentów (wzorcowe, trudne rozpraszacze BM25 i losowe). Wyniki nie dotyczą pełnej migawki i nie są porównywalne z S-04.
- **Modele budowy:** `context-v1` i `topics-v1` zbudował Qwen (`CHAT_REASONING_EFFORT=none`), nie Gemini. Wnioski o tych wariantach dotyczą tylko tej budowy z obecnymi promptami (`chunk_context.md` 6cd0e1ded50e, `topic_boundaries.md` 2509361b7176). Do obu promptów dodano zdanie z kształtem odpowiedzi JSON, bo bez słowa „JSON” dostawca zwracał błąd 400.
- **`topics-v1`:** podział wyszedł dużo drobniejszy (mediana 373 znaki wobec 1104; 34% fragmentów poniżej 200 znaków wobec 6%). Przy stałym `k=8` model mógł więc dostawać mniej tekstu. To możliwe wyjaśnienie, którego nie sprawdzono.
- **Nasze implementacje:** wynik dotyczy naszych wersji strategii na TechQA. Nic nie mówi o kodzie z kursu AI Devs 4.
- **Splitter LangChain nie był testowany.** Zostało pięć wariantów, bez nowej zależności.
- **Sędzia:** wsparcie cytatów i zgodność ze wzorcem ocenia ten sam model, który odpowiada.
- **Mało przebiegów odpowiedzi:** test uruchomiono raz. Na dev `sections-v1` i `chars-v1` mają po dwa przebiegi, pozostałe warianty po jednym. Dla miar odpowiedzi nie liczono istotności ani rozkładu zmienności, a różnice o jedno czy dwa pytania lub tezy nie pozwalają wskazać lepszego wariantu.
- **Dev przy pięciu wariantach:** przewaga zwycięzcy na dev to 6 trafień nad punktem odniesienia i 5 nad `chars-v1`.
- **BM25:** statystyki są wspólne dla zestawów w jednym indeksie, więc każdy wariant ma osobną bazę. Po przebudowie indeksu `bm25` i `hybrid` nie muszą być identyczne bit w bit (runbook, pomiar migracji 0009).
- **Pochodzenie przebiegów testowych:** pliki wyników wyszukiwania i odpowiedzi, w których szukano, nie zawierają commita. Według zapisu sesji test uruchomiono na commicie `7935cf2` z jednym nieśledzonym plikiem, `backend/evals/chunking/decision.json`.

## Sprawdzenia

- **Druga próba zamrożenia:** odrzucona („Decyzja jest już zamrożona”), plik bez zmian.
- **Test spoza decyzji:** `eval-retrieval --split test` dla `chars-v1` z `--decision` odrzucony przez bramkę, bez nowego pliku przebiegu.
- **Powtarzalność:** drugi przebieg `eval-retrieval --split dev` dla każdego z pięciu wariantów dał identyczną część deterministyczną (`eval-compare-retrieval`).
- **Pokrycie:** wszystkie pięć wariantów ma pełne embeddingi, przebieg dev wyszukiwania i odpowiedzi.
- **Odtworzenie `sections-v1`:** świeża budowa dała ten sam `state_sha256` co wcześniejsza (`120b1f519fc3…`).
- **Bramka testowa odpowiedzi:** w `eval-abstention` nie znaleziono bramki w kodzie. Jednorazowość testu odpowiedzi opiera się na procedurze.

## Przebiegi

Surowe pliki są w `data/evals/` (poza repozytorium). Ścieżki przebiegów dev są zapisane w `backend/evals/chunking/decision.json`.

| Wariant | `state_sha256` | Test: wyszukiwanie | Test: odpowiedzi |
| --- | --- | --- | --- |
| `sections-v1` | `120b1f519fc3…` | `retrieval-test-944cabd3-20261129T221826Z` | `abstention-test-20261129T223330Z` |
| `chars-v1` | `80fc8132…` | — | — |
| `separators-v1` | `5a34d2da…` | — | — |
| `context-v1` | `2c804554cb01…` | `retrieval-test-968a6075-20261129T222533Z` | `abstention-test-20261129T223540Z` |
| `topics-v1` | `a877b2d3…` | — | — |
