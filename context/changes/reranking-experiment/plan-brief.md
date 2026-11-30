# Eksperyment z rerankingiem — brief S-13

> [Pełny plan](plan.md)

## What & Why

Sprawdzamy, czy Cohere poprawia dobór fragmentów dla odpowiedzi na pytania TechQA i ile czasu oraz kosztu do tego dokłada. Przegląd odmów pozwoli też stwierdzić, czy w zmienionych przypadkach graf dostał materiał potrzebny do udzielenia odpowiedzi.

## Starting Point

Aplikacja używa hybrydy na `sections-v1` i przekazuje do ośmiu fragmentów. Na pełnej migawce S-04 hybryda uzyskała 271 trafień na 413 pytań przy k=8 i 310 przy k=20. S-06 dostarcza pytania z etykietami pokrycia oraz ocenę cytatów.

## Desired End State

Operator może uruchomić porównanie i prześledzić, jak przesunięcie fragmentu zmieniło dostępny dowód, odpowiedź lub odmowę. Raport zestawia wyniki z zamrożoną regułą i pozwala podjąć decyzję o osobnym wdrożeniu.

## Key Decisions Made

| Decyzja | Wybór | Uzasadnienie |
| --- | --- | --- |
| Reranker | Cohere Rerank 4 Fast na kluczu Trial | Lokalna ewaluacja mieści się w darmowej puli przy wolnym limicie konta. |
| Kandydaci | Jedna pula do 20 po RRF, do 8 fragmentów na ramię | Oba rankingi mają dostęp do tego samego materiału przy porównaniu trafności. |
| Odpowiedzi | Dwa przebiegi każdego ramienia na każdym splicie S-06 i przegląd zmienionych przypadków | Powtórzenia pozwalają ocenić trwałość pogorszenia. |
| Reguła | Co najmniej +2 p.p. `recall_chunks@8` na teście, brak potwierdzonej regresji cytatów i odmów, p95 grafu < 10 s w obu powtórzeniach testowych | Rekomendacja wymaga korzyści i zachowania jakości oraz czasu. |
| Włączenie | Osobna zmiana | Operator rozpatrzy także koszt i warunki wdrożenia. |

## Scope

**W zakresie**

- Ranking S-04 na pełnej migawce oraz jakość odpowiedzi na zestawie S-06.
- Czas, koszt, błędy, przegląd dowodów i rekomendacja.

**Poza zakresem**

- Przełączenie konfiguracji aplikacji, zmiana chunkingu, audytu, interfejsu i API oraz cache.

## Architecture / Approach

Te same pierwsze 20 fragmentów po hybrydzie trafia do porównania. Baseline zachowuje kolejność RRF, Cohere ocenia pulę i zmienia kolejność, a oba ramiona przekazują do ośmiu oryginalnych fragmentów. Graf odpowiedzi mierzymy z rzeczywistym wywołaniem Cohere, osobno od oceny sędziego. Protokół testu zamrażamy po dev.

## Phases at a Glance

| Faza | Rezultat | Główne ryzyko |
| --- | --- | --- |
| 1. Adapter i pomiar rankingu | Porównanie na wspólnej puli z wynikami per pytanie | Błędy lub ucięcie odpowiedzi dostawcy |
| 2. Ewaluacja odpowiedzi na dev i zamrożenie protokołu | Dwa powtórzenia obu ramion i sprawdzalna konfiguracja testu | Zmienność odpowiedzi i ocen |
| 3. Test i raport z rekomendacją | Jakość, czas, koszt oraz dowody dla zmienionych odpowiedzi | Niepełna para wyników po błędach albo wyczerpaniu limitu |

**Warunki uruchomienia:** Pełna migawka TechQA i embeddingi, zestawy S-04 i S-06, środowisko odpowiedzi i sędziego oraz dostępna pula Cohere Trial.

**Szacunek:** Trzy etapy pracy. Sam limit 10 żądań na minutę oznacza około 91 minut na 910 podstawowych wywołań Cohere. Dochodzi czas grafu, sędziego i przeglądu.

## Open Risks & Assumptions

- 910 wywołań to 588 dla S-04 i 322 dla S-06. S-06 ma 47 aktywnych pytań dev i 114 test po odfiltrowaniu `ambiguous`. Rozgrzewka, błędy i ponowienia zużywają część pozostałej puli. Koszt generowania i sędziego jest osobny.
- Etykieta TechQA wskazuje dokument. Przegląd sprawdza, czy tekst faktycznie daje odpowiedź. Za potwierdzone pogorszenie uznajemy przypadek, który powtórzył się w obu przebiegach i został potwierdzony podczas przeglądu.
- Latencja grafu z kluczem Trial nie obejmuje czasu interfejsu. Raport podaje koszt Trial oraz koszt płatnego użycia według dostępnego cennika.

## Success Criteria (Summary)

- Raport pozwala odtworzyć sparowane przebiegi i pokazuje jakość, czas, koszt oraz liczebności.
- Rekomendacja opiera się na zapisanych kryteriach. Przy 413 pytaniach +2 p.p. wymaga co najmniej 9 dodatkowych trafień netto. Niepełne dane potrzebne do oceny warunków dają wynik nierozstrzygnięty.

## References

- [S-13](../../foundation/roadmap.md#s-13-eksperyment--reranking), [S-04](../../archive/2026-11-27-retrieval-comparison/eval-report.md), [S-12](../../archive/2026-11-29-chunking-experiment/eval-report.md)
- [Cohere Rerank API](https://docs.cohere.com/v2/reference/rerank), [limity Trial](https://docs.cohere.com/docs/rate-limits), [cennik](https://cohere.com/pricing)
