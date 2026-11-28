---
change_id: retrieval-comparison
title: Retrieval comparison
status: archived
created: 2026-11-27
updated: 2026-11-28
archived_at: 2026-11-28T20:05:13Z
---

## Notes

<!-- Free-form notes for this change: links, ad-hoc context, decisions that don't belong in research/frame/plan. -->

- 2026-11-28, przegląd próbki (3.4), odstępstwo od planu: etykiety próbki dodano automatycznie. Wynik: 30 `valid`, 8 `unclear`, 2 `invalid`.
- 2026-11-28, pełny `build-embeddings` (2.6): pokrycie 105 474/105 474, `missing = 0`; zakodowane 97 810, ponownie użyte 7 664; czas 2024,9 s (0:33:45); GPU RTX 5070 Ti, paczka 64.
- 2026-11-28, `vector` dla `TRAIN_Q000` (2.8, otwarte): złoty dokument na 1. miejscu; po rozgrzaniu 444–565 ms z embeddingiem (cel ok. 200 ms; k=10). Domyślny planner nie używa HNSW i liczy dokładnie (SQL przy k=100: ok. 370 ms). Z `enable_seqscan` i `enable_sort` ustawionymi na `off` używa HNSW: ok. 150 ms, zgodność z dokładnym wynikiem 93/100, w top 10 10/10. Jedno zapytanie. Decyzja potrzebna przed fazą 4.
- 2026-11-28, decyzja użytkownika przed fazą 4 (odstępstwo od planu): `vector` i `hybrid` używają dokładnego wyszukiwania, nie HNSW. Kod ma je wymuszać, a hash konfiguracji przebiegu to zapisywać. Indeks z migracji 0007 zostaje w bazie, ale zapytania go nie używają. Cel czasowy z 2.8 (ok. 200 ms) nie jest spełniony.
- 2026-11-28, pierwszy przebieg dev przerwany: `fts_and` nie wykonuje `DEV_Q239` (`tsquery is too complex`, długi stos wywołań). Takie pytanie zostaje w próbie jako brak trafienia `fts_and`, z licznikiem w surowym wyniku i raporcie. Inne błędy i inne metody nadal przerywają przebieg. `fts_or` wykonuje wszystkie pytania dev; najwolniejsze trwało 20,6 s.
- Pierwszy przebieg testowy (2026-11-28) przerwał się na publikacji w Langfuse (HTTP 429, limit zapytań). Surowy JSON powstaje po publikacji, więc nie został zapisany i żadnych wyników testu nie wyświetlono. Po zamrożeniu decyzji zmienił się tylko `retrieval_langfuse.py` (ponawianie synchronizacji zbioru po 429); kod wyszukiwania i metryk jest bez zmian. Czy część zbioru testowego trafiła do Langfuse przed błędem, nie sprawdzono. Ponownie uruchomiono oba przebiegi: najpierw bez Langfuse, potem z Langfuse.
- 2026-11-28, wynik testu (n=413), `recall_chunks@8`: `vector` 66,3%, `hybrid` 65,6%, `bm25` 62,2%. Reguła potwierdza kandydata `hybrid` (więcej niż `bm25` i co najmniej 0,65; 271 trafień przy wymaganych 269). `vector` wypadł nieco wyżej niż `hybrid`; kandydata nie zmieniono po teście. Dwa przebiegi (`…T144036Z` bez Langfuse, `…T151337Z` z Langfuse) mają identyczne sekcje `result`. Po nich poprawiono w `retrieval_report.py` położenie uwagi o niewykonanych zapytaniach (bez osobnego testu). Raport: `eval-report.md`.
- 2026-11-28, na prośbę użytkownika usunięto ramkę ostrzegawczą z początku raportu. Sekcja „Ograniczenia” mówi, że etykiety próbki dodano automatycznie.
- 2026-11-28, Langfuse sprawdzony przez API (tylko odczyt): 10 eksperymentów (5 dev po 175 pozycji, 5 test po 413), `recall_chunks@8` każdego zgodne z lokalnym zapisem.
- 2026-11-28, faza 5: przy limicie 5 s `hybrid` spadał do BM25 po wyładowaniu modelu. Zimny start `bge-m3` trwał ok. 14 s (jeden pomiar), a zerwane połączenie przerywało ładowanie w Ollamie. Decyzja użytkownika: dłuższy limit, `embedding_timeout_s` = 20 s. Skutek: pierwsze pytanie po przerwie może przekroczyć cel p95 < 10 s, a z `answer_deadline_s` = 25 s zostaje mało czasu na model czatu.
- 2026-11-28, przegląd implementacji, zestaw pytań a raport: po przebiegach z `retrieval-dataset.json` usunięto część opisowych metadanych przeglądu próbki, więc hash zestawu i `decision.config_sha256` dotyczą wersji sprzed tej zmiany, a nowy przebieg `--split test` na obecnym pliku nie przejdzie bramki. Identyfikatory pytań, podział, złote dokumenty i etykiety są bez zmian. Przebiegów nie powtarzano.
- 2026-11-28, zmiany spoza planu: (1) ewaluacje S-06 i S-07 zapisują metodę wyszukiwania i spadki do BM25, a dla metod innych niż BM25 dokładają pola do hasha (76ebd27); (2) naprawa `frontend/package-lock.json`, bo `npm ci` w CI nie przechodził (3340081); (3) backend w Compose bierze adres embeddingów z `EMBEDDING_DOCKER_BASE_URL`, żeby adres hosta z `.env` nie trafiał do kontenera.
- 2026-11-28, poprawki po przeglądzie: ostrzeżenia o brakujących wektorach (start backendu, importy, `eval-abstention`, `eval-conflicts`); te dwie ewaluacje kończą się kodem 1, gdy choć jeden przypadek spadł do BM25, a liczba spadków trafia do Langfuse jako ocena przebiegu `retrieval_fallback_count` (metadane powstają przed wykonaniem); `eval-retrieval` zapisuje surowy wynik przed publikacją, a nazwa eksperymentu ma dodatkowo czas UTC (zmiana względem planu).
