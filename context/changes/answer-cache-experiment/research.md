---
topic: Eksperyment cache odpowiedzi S-14
researcher: Codex
date: 2026-11-30
---

# Stan wyjściowy i wymagania

Roadmapa S-14 wymaga porównania trzech wariantów: bez cache, z cache dokładnym i semantycznym. Należy zmierzyć trafienia, błędne ponowne użycia, jakość, czas i koszt; sprawdzić zmianę źródeł i wersji indeksu oraz podobne pytania o różnych odpowiedziach. W razie niepewności następuje powrót do zwykłego RAG. Cache odpowiedzi jest odrębny od cache embeddingów. Nie przesądzono wdrożenia do produktu.

## Istniejąca architektura

- `backend/app/answering/graph.py` wykonuje pobranie fragmentów, generowanie, sprawdzenie cytatów i tez, wykrycie konfliktu oraz złożenie odpowiedzi lub odmowę. Brak cache odpowiedzi; istniejące cache promptów i chunkingu służą innym celom.
- `backend/app/api/answers.py` tworzy nowy identyfikator odpowiedzi i zapisuje wynik w kontekście anonimowej sesji. Historia dostępu jest ograniczona do sesji; ewentualne przyszłe wdrożenie cache nie może zwracać cudzego rekordu lub identyfikatora.
- `backend/app/answering/schemas.py` przechowuje wynik i cytaty z identyfikatorami, migawką oraz offsetami. Ponowne użycie musi zachować możliwość sprawdzenia cytatów w aktualnych źródłach.
- `backend/migrations/0002_answers.sql` celowo nie wiąże historii odpowiedzi kluczami obcymi z chunkami. Sam identyfikator migawki nie potwierdza aktualności tekstu po reimportowaniu. `backend/app/evals/runner.py` dostarcza odtwarzalne informacje o stanie zbioru, w tym hash stanu fragmentów.
- `backend/app/embeddings.py` udostępnia embedding pytania. Izolowany eksperyment może mierzyć podobieństwo bez migracji i bez zmiany produktu; czas embeddingu, wyszukiwania i walidacji musi być uwzględniony w opóźnieniu trafienia.

## Dane i pomiar

- Loader S-06 (`backend/app/evals/dataset.py`) dostarcza 47 pytań dev i 114 test po wykluczeniu etykiet ambiguous. Nie zawiera zweryfikowanych par parafraz, par o różnych odpowiedziach ani sekwencji zmian źródeł. Potrzebny jest dodatkowy, wersjonowany zestaw z oznaczeniem i przeglądem dowodów.
- Podział dev/test powinien grupować warianty tego samego pytania i dokumentu, by zapobiec przeciekowi. Próg podobieństwa należy ustalić na dev i zamrozić przed testem. Zestaw powinien obejmować m.in. różnice produktu, wersji, liczb i negacji oraz odświeżenie źródła i indeksu.
- `backend/app/evals/runner.py` mierzy czas grafu i oddziela użycie modelu oraz sędziego. Pomiar cache musi mieć wspólną granicę czasu dla wszystkich ramion, obejmującą lookup, embedding i walidację, a sędziego raportować osobno. Cache semantyczny należy oceniać względem nowego pytania i faktycznych źródeł, nie odziedziczonej oceny zapisanej odpowiedzi.
- W raporcie podać liczniki i mianowniki: trafienia, błędne użycia na trafienia oraz niebezpieczne trafienia na niezgodne pary, fallbacki i błędy; jakość i cytaty; p50/p95 trafień oraz nietrafień; osobno koszt generowania, sędziego, embeddingów i samego cache. Syntetyczny rozkład pytań nie dowodzi produkcyjnego hit rate.
- `backend/app/evals/reranking_answers.py` oraz `backend/app/evals/reranking_protocol.py` pokazują wzorce wznawiania i zamrożenia konfiguracji; `context/changes/reranking-experiment/eval-report.md` dokumentuje, dlaczego potrzebny jest przegląd faktycznych dowodów i nie można opierać decyzji wyłącznie na etykiecie lub sędzim.
- Raport bazowy S-06 (`context/archive/2026-11-25-abstention-evaluation/eval-report.md`) obejmuje 114 pytań testowych bez błędów wykonania. Mierzy czas grafu BM25 oraz wskazuje użycie modelu odpowiedzi jako sędziego. S-14 powinien odtworzyć własny wariant bez cache na tych samych sekwencjach co ramiona cache, aby porównać je przy wspólnej konfiguracji i granicy pomiaru.

## Przykład z AI Devs 4

W `01_01_grounding` moduł `src/pipeline/extract.js` używa hasha źródła i akapitów do wznawiania ekstrakcji, a `src/pipeline/dedupe.js` sprawdza hash źródła oraz wyników poprzedniego etapu przed odczytem zapisanego wyniku. S-14 może zastosować tę zasadę do przypięcia artefaktów do stanu wejść. Przykład kursowy zapisuje wyniki etapów potoku i nie weryfikuje przydatności zapisanej odpowiedzi dla nowego pytania.

## Ryzyka do rozstrzygnięcia w planie

- Odizolować dane i klucze według sesji, rzeczywistego stanu wszystkich aktywnych źródeł, indeksu, retrieval, modelu, promptów i pozostałego kontekstu wpływającego na odpowiedź. Zmiana któregokolwiek wymagającego elementu ma wymusić miss.
- Nie traktować podobieństwa pytań jako dowodu zgodności odpowiedzi; negacja, numer, wersja lub produkt mogą odwrócić wynik. Awaria embeddingu albo niepewna walidacja mają prowadzić do zwykłego RAG.
- Zdefiniować zasady przechowywania odmów, konfliktów, błędów i odpowiedzi niekompletnych oraz ograniczyć użycie wyników do izolowanego eksperymentu, dopóki plan nie stanowi inaczej.
- Brak dostatecznej liczby sprawdzonych par, niepełne przebiegi i brak danych kosztowych należy jawnie pokazać zamiast wyciągać zbyt pewny wniosek.
