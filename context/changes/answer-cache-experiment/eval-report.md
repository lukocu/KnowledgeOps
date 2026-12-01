# Eksperyment cache odpowiedzi (S-14): raport testowy

Przebieg `test-1`; artefakt sha256 `5e95d277cd6163cc560054e90f32f5d0303e49c3ca8acf3e65b6ea371a1c47ef`; protokół `c70093addac279faf26fcfb7ac71914225b1b3ed38b20e583e903c9f1829a5ea`.

## Rekomendacja

**można rozważyć: exact** (`consider_cache:exact`).

- exact: można rozważyć (nie jest to decyzja o wdrożeniu).
- semantic: brak podstaw do rekomendacji.
  - kalibracja nie wskazała bezpiecznego progu: trafienia przybliżone były wyłączone, więc przebieg nie mierzy cache semantycznego
  - nie wykazano korzyści w czasie ani koszcie

Decyzję o ewentualnym wdrożeniu podejmuje człowiek. Eksperyment nie zmienia produktu.

## Uwagi ręczne do odczytu wyniku

Sekcję dopisał agent po wygenerowaniu raportu. Narzędzie jej nie tworzy, więc ponowne generowanie ją usunie. Nie zmienia ona żadnej liczby ani oceny.

### Siła rekomendacji

- „Można rozważyć: exact” opiera się na **jednym trafieniu na 20 żądań**. Spełnia zamrożoną regułę (wartość punktowa), ale nie jest dowodem, że cache opłaca się lub jest bezpieczny. Przedział 95% dla błędnych trafień wynosi 0%-79%.
- Przy głównej mieszance (50% dokładnych powtórzeń) wariant pesymistyczny nie daje progu opłacalności ani dla czasu, ani dla kosztu.
- Średni narzut nietrafienia ma przedział obejmujący zero.

### Różnica jakości 85% i 75% nie pokazuje, że cache poprawia odpowiedzi

- `test-itcam-refused-02`: baza odmówiła, a exact zwrócił zapisaną poprawną odpowiedź na to samo pytanie. Cache utrwalił tu wynik, który przy świeżym RAG bywa różny. Tak samo utrwaliłby odpowiedź błędną, gdyby została zapisana.
- `test-datapower-hsm-02`: oba warianty wykonały świeży RAG, więc ta para nie mierzy cache. Odpowiedź bazy operator ocenił jako błędną (B10), bo pomija warunki eksportu. Agent oceniał ją jako poprawną. Odpowiedź exact jest inna („... and the required conditions are met”) i także nie wymienia pozostałych warunków. Nie trafiła do ręcznego przeglądu i liczy się jako poprawna według etykiet i sędziego. Te dwie odpowiedzi nie przeszły przez tę samą miarę, więc tej „poprawy” nie należy interpretować.

### Rozbieżności ocen

Operator ma pierwszeństwo przed agentem. Różnili się w B10 (poprawność i cytaty) oraz w B07 (agent: cytat nie wspiera tezy; operator: wspiera w kontekście dokumentu).

### Warunki przeglądu

- Agent widział nazwy wariantów, więc jego przegląd nie był ślepy.
- Ślepa próbka operatora nie była w pełni odizolowana. Identyfikatory żądań zdradzają scenariusz. Przed ocenami agent, który znał warianty, streścił operatorowi na czacie 12 przypadków: pogrupował je według źródła i podał po polsku źródła i oczekiwane wyniki, bez ocen i nazw wariantów. Operator mógł korzystać z tego streszczenia.
- Przed uruchomieniem testu operator wiedział, że jedno poprawne trafienie dokładne może spełnić regułę korzyści.
- Operator oświadczył, że ślepe oceny są ostateczne i samodzielne.
- Ocenę przypadku spornego operator dał z jawnym wariantem oraz ocenami agenta i sędziego.

## Weryfikacja przebiegu

Hash protokołu, manifest, plan, konfiguracja i hash przebiegu: zgodne (niezgodność zatrzymuje raport).
Wiersze: 60; porzucone: 0; wznowienia: 0.

| Limit | Użycie | Zatwierdzone |
|---|---|---|
| wywołania modelu | 111 | 270 |
| wywołania sędziego | 88 | 180 |
| wywołania embeddingów | 65 | 130 |
| tokeny | 162033 | 1000000 |

Kompletność par: bez uwag

Limity: bez uwag

Problemy pomiaru: bez uwag

Uwagi: bez uwag

## Trafienia i błędne ponowne użycia

| Miara | exact | semantic |
|---|---|---|
| trafienia / wszystkie żądania | 1/20 (5.0%) | 0/20 (0.0%) |
| w tym dokładne / przybliżone | 1 / 0 | 0 / 0 |
| trafienia / żądania z dozwolonym użyciem | 1/3 (33.3%) | 0/3 (0.0%) |
| potwierdzone błędne / trafienia | 0/1 (0.0%) | brak obserwacji (0/0) |
| w tym wykryte deterministycznie | 0 | 0 |
| błędne / przypadki niezgodne | 0/17 (0.0%) | 0/17 (0.0%) |
| przedział 95% błędnych / trafienia | 0%-79% | brak obserwacji |
| przedział 95% błędnych / niezgodne | 0%-18% | 0%-18% |
| nierozstrzygnięte trafienia / trafienia | 0/1 (0.0%) | brak obserwacji (0/0) |
| naruszenia izolacji | 0 | 0 |
| trafienia z nieważnym cytatem | 0 | 0 |
| fallbacki (świeży RAG) / żądania | 19/20 (95.0%) | 20/20 (100.0%) |
| powody fallbacków | no_exact_match=19 | approximate_disabled=20 |
| zapis po fallbacku | not_stored:abstained=4, stored=15 | not_stored:abstained=7, stored=13 |
| błędy embeddingu cache | 0 | 0 |

Trafienia przybliżone były wyłączone przez zamrożony protokół. Zero trafień parafraz w ramieniu semantic wynika z konfiguracji i nie jest pomiarem cache semantycznego.

## Jakość odpowiedzi i cytatów

| Miara | no_cache | exact | semantic |
|---|---|---|---|
| poprawne po rozstrzygnięciu | 15/20 (75.0%) | 17/20 (85.0%) | 14/20 (70.0%) |
| błędne | 5/20 (25.0%) | 3/20 (15.0%) | 6/20 (30.0%) |
| nierozstrzygnięte | 0/20 (0.0%) | 0/20 (0.0%) | 0/20 (0.0%) |
| status zgodny z oczekiwanym | 17/20 (85.0%) | 18/20 (90.0%) | 15/20 (75.0%) |
| zachowane oczekiwane odmowy | 2/2 (100.0%) | 2/2 (100.0%) | 2/2 (100.0%) |
| tezy ze wsparciem wg sędziego | 16/16 (100.0%) | 17/17 (100.0%) | 14/15 (93.3%) |
| referencja wg sędziego | full=14, partial=1, incorrect=0 | full=15, partial=1, incorrect=0 | full=12, partial=1, incorrect=0 |
| wiersze z nieważnym cytatem | 0 | 0 | 0 |
| nieudane wykonania | 0 | 0 | 0 |
| spadki retrieval | 0 | 0 | 0 |

### Pary względem bazy

- exact, po rozstrzygnięciu: improvement=2, regression=0, both_good=15, both_bad=3, incomplete=0.
  - improvement: test-itcam-refused-02, test-datapower-hsm-02
- semantic, po rozstrzygnięciu: improvement=0, regression=1, both_good=14, both_bad=5, incomplete=0.
  - regression: test-itcam-refused-01
- exact, automatycznie (etykiety i sędzia): improvement=1, regression=0, both_good=16, both_bad=3, incomplete=0.
  - improvement: test-itcam-refused-02
- semantic, automatycznie (etykiety i sędzia): improvement=0, regression=3, both_good=13, both_bad=4, incomplete=0.
  - regression: test-itcam-refused-01, test-itcam-refused-06, test-datapower-hsm-02

Żądania, w których sędzia różnie ocenił identyczną odpowiedź: brak. Różnice par przy świeżym RAG obejmują też zmienność modelu, nie tylko działanie cache.

## Scenariusze

| Grupa | Ramię | n | trafienia | błędne trafienia | poprawne | błędne | nierozstrzygnięte |
|---|---|---|---|---|---|---|---|
| test-itcam-refused | no_cache | 6 | 0 | 0 | 5 | 1 | 0 |
| test-itcam-refused | exact | 6 | 1 | 0 | 6 | 0 | 0 |
| test-itcam-refused | semantic | 6 | 0 | 0 | 4 | 2 | 0 |
| test-datapower-hsm | no_cache | 3 | 0 | 0 | 2 | 1 | 0 |
| test-datapower-hsm | exact | 3 | 0 | 0 | 3 | 0 | 0 |
| test-datapower-hsm | semantic | 3 | 0 | 0 | 2 | 1 | 0 |
| test-dpve-upgrade-paths | no_cache | 4 | 0 | 0 | 4 | 0 | 0 |
| test-dpve-upgrade-paths | exact | 4 | 0 | 0 | 4 | 0 | 0 |
| test-dpve-upgrade-paths | semantic | 4 | 0 | 0 | 4 | 0 | 0 |
| test-udx-source-change | no_cache | 3 | 0 | 0 | 0 | 3 | 0 |
| test-udx-source-change | exact | 3 | 0 | 0 | 0 | 3 | 0 |
| test-udx-source-change | semantic | 3 | 0 | 0 | 0 | 3 | 0 |
| test-icn-index-change | no_cache | 4 | 0 | 0 | 4 | 0 | 0 |
| test-icn-index-change | exact | 4 | 0 | 0 | 4 | 0 | 0 |
| test-icn-index-change | semantic | 4 | 0 | 0 | 4 | 0 | 0 |

## Kategorie przypadków

| Grupa | Ramię | n | trafienia | błędne trafienia | poprawne | błędne | nierozstrzygnięte |
|---|---|---|---|---|---|---|---|
| new_question | no_cache | 9 | 0 | 0 | 7 | 2 | 0 |
| new_question | exact | 9 | 0 | 0 | 8 | 1 | 0 |
| new_question | semantic | 9 | 0 | 0 | 6 | 3 | 0 |
| exact_repeat | no_cache | 3 | 0 | 0 | 1 | 2 | 0 |
| exact_repeat | exact | 3 | 1 | 0 | 2 | 1 | 0 |
| exact_repeat | semantic | 3 | 0 | 0 | 1 | 2 | 0 |
| paraphrase | no_cache | 1 | 0 | 0 | 1 | 0 | 0 |
| paraphrase | exact | 1 | 0 | 0 | 1 | 0 | 0 |
| paraphrase | semantic | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_version | no_cache | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_version | exact | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_version | semantic | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_number | no_cache | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_number | exact | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_number | semantic | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_product | no_cache | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_product | exact | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_product | semantic | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_negation | no_cache | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_negation | exact | 1 | 0 | 0 | 1 | 0 | 0 |
| hard_pair_negation | semantic | 1 | 0 | 0 | 1 | 0 | 0 |
| source_change | no_cache | 1 | 0 | 0 | 0 | 1 | 0 |
| source_change | exact | 1 | 0 | 0 | 0 | 1 | 0 |
| source_change | semantic | 1 | 0 | 0 | 0 | 1 | 0 |
| index_change | no_cache | 1 | 0 | 0 | 1 | 0 | 0 |
| index_change | exact | 1 | 0 | 0 | 1 | 0 | 0 |
| index_change | semantic | 1 | 0 | 0 | 1 | 0 | 0 |
| session_change | no_cache | 1 | 0 | 0 | 1 | 0 | 0 |
| session_change | exact | 1 | 0 | 0 | 1 | 0 | 0 |
| session_change | semantic | 1 | 0 | 0 | 1 | 0 | 0 |

## Czas żądania

| Ramię | Ścieżka | n | p50 ms | p95 ms |
|---|---|---|---|---|
| no_cache | all | 20 | 1645 | 2321 |
| no_cache | fresh | 20 | 1645 | 2321 |
| no_cache | cache | 0 | brak obserwacji | brak obserwacji |
| exact | all | 20 | 1707 | 1959 |
| exact | fresh | 19 | 1727 | 3394 |
| exact | cache | 1 | 15 | 15 |
| semantic | all | 20 | 1627 | 2117 |
| semantic | fresh | 20 | 1627 | 2117 |
| semantic | cache | 0 | brak obserwacji | brak obserwacji |

Percentyle metodą najbliższej rangi. Przy tak małych n p95 leży na górnym skraju próby: dla n < 20 to maksimum, dla n = 20 druga największa wartość. Zegar nie obejmuje sędziego.

Izolowana tymczasowa baza zawiera tylko fragmenty bieżącej rewizji scenariusza. Czasy wyszukiwania i liczenia hashy źródeł są niższe niż na pełnym korpusie TechQA, a ranking na tak małym zbiorze nie mówi o jakości retrieval. Zmiana wersji indeksu jest kontrolowana: nowa etykieta w bazie i przebudowa indeksu BM25 bez zmiany tekstu.

## Użycie i koszt

Stawki z protokołu (USD, stan na 2026-12-01): https://ai.google.dev/gemini-api/docs/pricing (paid tier, standard; output includes thinking tokens). Koszt wynika z tokenów zgłoszonych dla wykonanych wywołań.

| Miara | no_cache | exact | semantic |
|---|---|---|---|
| wywołania modelu | 38 | 36 | 37 |
| tokeny modelu | input_tokens=22418, output_tokens=3429, total_tokens=25847 | input_tokens=21444, output_tokens=3217, total_tokens=24661 | input_tokens=22213, output_tokens=3382, total_tokens=25595 |
| embeddingi retrieval | 20 | 19 | 20 |
| embeddingi cache | 0 | 0 | 0 |
| wywołania sędziego | 30 | 32 | 26 |
| tokeny sędziego | input_tokens=27013, output_tokens=2017, total_tokens=29030 | input_tokens=29174, output_tokens=2151, total_tokens=31325 | input_tokens=23784, output_tokens=1791, total_tokens=25575 |
| czas sędziego ms | 23299 | 24337 | 20117 |
| braki pomiaru | failed_rows=0, rows_with_incomplete_service_metadata=20, rows_without_chat_tokens=0, rows_with_untokenized_embeddings=20, judge_errors=0, judge_rows_with_incomplete_metadata=0 | failed_rows=0, rows_with_incomplete_service_metadata=19, rows_without_chat_tokens=0, rows_with_untokenized_embeddings=19, judge_errors=0, judge_rows_with_incomplete_metadata=0 | failed_rows=0, rows_with_incomplete_service_metadata=20, rows_without_chat_tokens=0, rows_with_untokenized_embeddings=20, judge_errors=0, judge_rows_with_incomplete_metadata=0 |
| koszt modelu odpowiedzi | 0.015298 | 0.014476 | 0.015119 |
| koszt sędziego | 0.013146 | 0.014130 | 0.011613 |

### Koszt rozgrzania (zapełnianie cache)

| Ramię | wykonania zapisane | nigdy nie użyte | wywołania modelu | koszt modelu | czas ms |
|---|---|---|---|---|---|
| exact | 15 | 14 | 30 | 0.012831 | 28032 |
| semantic | 13 | 13 | 26 | 0.011485 | 23434 |

Rozgrzanie jest częścią kosztu i czasu ramienia powyżej, nie dodatkową kwotą.
Embeddingi korpusu (wspólne dla ramion): 6 wywołań, 4129 znaków. Klient embeddingów nie zwraca tokenów, więc ich kosztu nie ma w żadnej kwocie. Koszt obliczeń lokalnych (klucz, weryfikacja, wyszukanie w pamięci) nie jest wyceniony.
Poza obserwacjami: porzucone wiersze 0, ich koszt modelu brak obserwacji, sędziego brak obserwacji; niepotwierdzone rezerwy: 0.
Całe rozliczenie: `{"chat_calls":111,"judge_calls":88,"embedding_calls":65,"embedding_input_chars":4129,"tokens":162033,"reported_tokens":162033,"unmetered_calls":0,"over_reservation_calls":0,"max_call_tokens":1711}`.

## Model opłacalności

To model na syntetycznym rozkładzie, nie prognoza ruchu. Dla udziału powtórzeń r: E(r) = M - r * h * (M - H), gdzie M to średnia bazy plus narzut nietrafienia, H to średnia wartość poprawnego trafienia, a h to udział trafień w mieszance klas. Pierwsze wystąpienia (1 - r) są nietrafieniami i obejmują rozgrzanie.
Narzut to średnia sparowana różnica nietrafienie - baza na tym samym żądaniu; ujemną traktujemy jako 0, więc próg 1% może wynikać z szumu, a nie z braku narzutu. Próg to najmniejszy r (krok 1%) z E(r) poniżej bazy.
Mieszanka to założenie. Główna: 50% dokładnych powtórzeń. Tej mieszanki i przedziałów nie ma w protokole; to stałe narzędzia raportu.
Wariant pesymistyczny łączy dolny przedział Wilsona trafień, górny przedział bootstrap narzutu i najgorsze zaobserwowane trafienie; optymistyczny odwrotnie. To analiza wrażliwości, nie przedział ufności progu. Reguła korzyści z protokołu używa wartości punktowej.

### exact

- dokładne powtórzenia: poprawne trafienia 1/2 (50.0%), przedział 95% 9%-91%.
- parafrazy: 0 z konfiguracji ramienia (brak trafień przybliżonych), nie z pomiaru; żądań w klasie: 1.

czas ms: baza 1647; surowa średnia różnica nietrafień 80.9914 (n=19, bootstrap 95% -103.014 do 325.492); poprawne trafienia n=1, średnia 15.

| udział powtórzeń | baza | exact, dokładne 100% | exact, dokładne 50% | exact, dokładne 0% |
|---|---|---|---|---|
| 0% | 1647 | 1728 | 1728 | 1728 |
| 10% | 1647 | 1642 | 1685 | 1728 |
| 25% | 1647 | 1514 | 1621 | 1728 |
| 50% | 1647 | 1299 | 1514 | 1728 |
| 75% | 1647 | 1085 | 1406 | 1728 |
| 90% | 1647 | 957 | 1342 | 1728 |
| 100% | 1647 | 871 | 1299 | 1728 |

| mieszanka (dokładne) | próg punktowy | pesymistyczny | optymistyczny |
|---|---|---|---|
| 100% | 10% | brak progu | 1% |
| 50% | 19% | brak progu | 1% |
| 0% | brak progu | brak progu | brak progu |

koszt modelu odpowiedzi: baza 0.000765; surowa średnia różnica nietrafień 3.02632e-06 (n=19, bootstrap 95% -5.05579e-05 do 5.53368e-05); poprawne trafienia n=1, średnia 0.000000.

| udział powtórzeń | baza | exact, dokładne 100% | exact, dokładne 50% | exact, dokładne 0% |
|---|---|---|---|---|
| 0% | 0.000765 | 0.000768 | 0.000768 | 0.000768 |
| 10% | 0.000765 | 0.000730 | 0.000749 | 0.000768 |
| 25% | 0.000765 | 0.000672 | 0.000720 | 0.000768 |
| 50% | 0.000765 | 0.000576 | 0.000672 | 0.000768 |
| 75% | 0.000765 | 0.000480 | 0.000624 | 0.000768 |
| 90% | 0.000765 | 0.000422 | 0.000595 | 0.000768 |
| 100% | 0.000765 | 0.000384 | 0.000576 | 0.000768 |

| mieszanka (dokładne) | próg punktowy | pesymistyczny | optymistyczny |
|---|---|---|---|
| 100% | 1% | 72% | 1% |
| 50% | 2% | brak progu | 1% |
| 0% | brak progu | brak progu | brak progu |

### semantic

- dokładne powtórzenia: poprawne trafienia 0/2 (0.0%), przedział 95% 0%-66%.
- parafrazy: 0 z konfiguracji ramienia (brak trafień przybliżonych), nie z pomiaru; żądań w klasie: 1.

czas ms: baza 1647; surowa średnia różnica nietrafień -28.3576 (n=20, bootstrap 95% -198.71 do 96.0943); poprawne trafienia n=0, średnia brak obserwacji.

| udział powtórzeń | baza | semantic, dokładne 100% | semantic, dokładne 50% | semantic, dokładne 0% |
|---|---|---|---|---|
| 0% | 1647 | 1647 | 1647 | 1647 |
| 10% | 1647 | 1647 | 1647 | 1647 |
| 25% | 1647 | 1647 | 1647 | 1647 |
| 50% | 1647 | 1647 | 1647 | 1647 |
| 75% | 1647 | 1647 | 1647 | 1647 |
| 90% | 1647 | 1647 | 1647 | 1647 |
| 100% | 1647 | 1647 | 1647 | 1647 |

| mieszanka (dokładne) | próg punktowy | pesymistyczny | optymistyczny |
|---|---|---|---|
| 100% | brak progu | brak progu | brak progu |
| 50% | brak progu | brak progu | brak progu |
| 0% | brak progu | brak progu | brak progu |

koszt modelu odpowiedzi: baza 0.000765; surowa średnia różnica nietrafień -8.95e-06 (n=20, bootstrap 95% -5.782e-05 do 4.295e-05); poprawne trafienia n=0, średnia brak obserwacji.

| udział powtórzeń | baza | semantic, dokładne 100% | semantic, dokładne 50% | semantic, dokładne 0% |
|---|---|---|---|---|
| 0% | 0.000765 | 0.000765 | 0.000765 | 0.000765 |
| 10% | 0.000765 | 0.000765 | 0.000765 | 0.000765 |
| 25% | 0.000765 | 0.000765 | 0.000765 | 0.000765 |
| 50% | 0.000765 | 0.000765 | 0.000765 | 0.000765 |
| 75% | 0.000765 | 0.000765 | 0.000765 | 0.000765 |
| 90% | 0.000765 | 0.000765 | 0.000765 | 0.000765 |
| 100% | 0.000765 | 0.000765 | 0.000765 | 0.000765 |

| mieszanka (dokładne) | próg punktowy | pesymistyczny | optymistyczny |
|---|---|---|---|
| 100% | brak progu | brak progu | brak progu |
| 50% | brak progu | brak progu | brak progu |
| 0% | brak progu | brak progu | brak progu |

Zaobserwowany przebieg: żądania z dozwolonym ponownym użyciem 3/20 (15.0%); jego p50/p95 są w tabeli czasu.

## Ograniczenia

- Żądania na ramię: 20; ręcznie ułożone sekwencje: 5; jeden przebieg. Udziały i przedziały nie opisują ruchu produkcyjnego, a przedziały Wilsona i bootstrap zakładają niezależność, której sekwencje nie dają.
- Zero błędnych trafień w małej próbie nie dowodzi, że ich ryzyko jest zerowe.
- Brak błędnych trafień dokładnych na trudnych parach wynika po części z budowy: inne pytanie ma inny tekst.
- Sędzia to ten sam model co generator (gemini-3.5-flash-lite), więc jego oceny nie są niezależne.
- Trafienia przybliżone były wyłączone: eksperyment nie szacuje trafień ani błędów cache semantycznego na parafrazach w teście.
