# Eksperyment rerankingu — raport testowy

**Werdykt formalny: `keep_hybrid` — utrzymać hybrydę.**

**Rekomendacja: utrzymać hybrydę.** W przypadku `DEV_Q063` oba przebiegi rerankingu odmówiły odpowiedzi, choć oba przebiegi hybrydowe odpowiedziały na podstawie źródła obecnego w top 8 obu wariantów. Źródło zgadza się z odpowiedzią wzorcową, ale nie opisuje wprost filtrowania po statusie 20. Operator zatwierdził uzupełniony przegląd i uznanie tego przypadku za powtarzalną regresję. Przy kompletnych pomiarach zamrożona reguła nie dopuszcza takiej regresji, dlatego wskazuje `keep_hybrid` mimo wzrostu trafności i spełnienia progu opóźnienia.

Do niezależnego przeglądu przygotowano lokalny plik `data/evals/reranking/blind-review-bundle.md` z 40 pytaniami obejmującymi zmiany rodzaju wyniku, oceny względem wzorca i przypadki niewspieranego cytatu. Warianty są w nim anonimowe; mapowanie znajduje się osobno w `blind-review-key.json`. Pełne teksty wszystkich fragmentów przekazanych do grafu zawierają oryginalne artefakty `answers-test-*.json` i `blind-review-test-all.json`.

## Wyszukiwanie

Sparowane: 413/413; błędy: 0. Trafienia baseline/rerank: 271/291; zyski/straty: 31/11; netto: 20.
Rerank p50/p95: 313.0922999698669/433.6265400517731 ms; zapisane próby ostatnich podejść: 419.

Metryki recall@8, MRR i zasięg puli@20:

```json
{
  "baseline": {
    "n": 413,
    "invalid_excluded": 0,
    "recall_chunks": {
      "1": 0.39951573849878935,
      "3": 0.5569007263922519,
      "5": 0.6198547215496368,
      "8": 0.6561743341404358,
      "10": 0.6561743341404358,
      "20": 0.6561743341404358
    },
    "recall_docs": {
      "1": 0.39951573849878935,
      "3": 0.559322033898305,
      "5": 0.6295399515738499,
      "8": 0.6561743341404358,
      "10": 0.6561743341404358,
      "20": 0.6561743341404358
    },
    "mrr_docs": 0.492064452899804,
    "query_errors": 0
  },
  "reranked": {
    "n": 413,
    "invalid_excluded": 0,
    "recall_chunks": {
      "1": 0.4721549636803874,
      "3": 0.6150121065375302,
      "5": 0.6561743341404358,
      "8": 0.7046004842615012,
      "10": 0.7046004842615012,
      "20": 0.7046004842615012
    },
    "recall_docs": {
      "1": 0.4721549636803874,
      "3": 0.6198547215496368,
      "5": 0.6658595641646489,
      "8": 0.7046004842615012,
      "10": 0.7046004842615012,
      "20": 0.7046004842615012
    },
    "mrr_docs": 0.5553729966562896,
    "query_errors": 0
  },
  "pool_metrics": {
    "n": 413,
    "invalid_excluded": 0,
    "recall_chunks": {
      "1": 0.39951573849878935,
      "3": 0.5569007263922519,
      "5": 0.6198547215496368,
      "8": 0.6561743341404358,
      "10": 0.6973365617433414,
      "20": 0.7506053268765133
    },
    "recall_docs": {
      "1": 0.39951573849878935,
      "3": 0.559322033898305,
      "5": 0.6295399515738499,
      "8": 0.6707021791767555,
      "10": 0.7070217917675545,
      "20": 0.7506053268765133
    },
    "mrr_docs": 0.5007670104112919,
    "query_errors": 0
  }
}
```

## Odpowiedzi — oddzielne powtórzenia

### baseline, powtórzenie 1

```json
{
  "n_total": 114,
  "n_evaluated": 114,
  "n_failed": 0,
  "n_answered": 63,
  "n_abstained": 50,
  "n_conflicting": 1,
  "n_unanswerable_eval": 46,
  "abstention_accuracy": 0.6739130434782609,
  "n_answerable_eval": 68,
  "false_refusal_rate": 0.27941176470588236,
  "citation_invariants_pass_rate": 1.0,
  "citation_support_claim_rate": 1.0,
  "citation_support_answer_rate": 1.0,
  "reference_agreement_counts": {
    "full": 9,
    "partial": 13,
    "incorrect": 5
  },
  "reference_agreement_mean": 0.5740740740740741,
  "latency_p50_ms": 2098.2457998907194,
  "latency_p95_ms": 3196.814525034276,
  "within_latency_budget_rate": 1.0,
  "abstention_reasons": {
    "no_hits": 0,
    "no_claims": 46,
    "quote_check_rejected_all": 2,
    "verify_rejected_all": 2
  },
  "n_judge_failed": 0,
  "n_recorded": 114,
  "n_fallbacks": 0,
  "rerank_p50_ms": null,
  "rerank_p95_ms": null,
  "attempts": 0,
  "usage": {
    "chat_usage": {
      "input_tokens": 487521,
      "output_tokens": 24095,
      "total_tokens": 511616
    },
    "judge_usage": {
      "input_tokens": 111529,
      "output_tokens": 7815,
      "total_tokens": 119344
    }
  }
}
```

### baseline, powtórzenie 2

```json
{
  "n_total": 114,
  "n_evaluated": 114,
  "n_failed": 0,
  "n_answered": 63,
  "n_abstained": 49,
  "n_conflicting": 2,
  "n_unanswerable_eval": 46,
  "abstention_accuracy": 0.6739130434782609,
  "n_answerable_eval": 68,
  "false_refusal_rate": 0.2647058823529412,
  "citation_invariants_pass_rate": 1.0,
  "citation_support_claim_rate": 0.989247311827957,
  "citation_support_answer_rate": 0.9841269841269841,
  "reference_agreement_counts": {
    "full": 10,
    "partial": 11,
    "incorrect": 7
  },
  "reference_agreement_mean": 0.5535714285714286,
  "latency_p50_ms": 2055.9432500740513,
  "latency_p95_ms": 3509.396465041208,
  "within_latency_budget_rate": 1.0,
  "abstention_reasons": {
    "no_hits": 0,
    "no_claims": 45,
    "quote_check_rejected_all": 2,
    "verify_rejected_all": 2
  },
  "n_judge_failed": 0,
  "n_recorded": 114,
  "n_fallbacks": 0,
  "rerank_p50_ms": null,
  "rerank_p95_ms": null,
  "attempts": 0,
  "usage": {
    "chat_usage": {
      "input_tokens": 490463,
      "output_tokens": 25379,
      "total_tokens": 515842
    },
    "judge_usage": {
      "input_tokens": 112523,
      "output_tokens": 7806,
      "total_tokens": 120329
    }
  }
}
```

### reranked, powtórzenie 1

```json
{
  "n_total": 114,
  "n_evaluated": 114,
  "n_failed": 0,
  "n_answered": 72,
  "n_abstained": 41,
  "n_conflicting": 1,
  "n_unanswerable_eval": 46,
  "abstention_accuracy": 0.6086956521739131,
  "n_answerable_eval": 68,
  "false_refusal_rate": 0.19117647058823528,
  "citation_invariants_pass_rate": 1.0,
  "citation_support_claim_rate": 1.0,
  "citation_support_answer_rate": 1.0,
  "reference_agreement_counts": {
    "full": 7,
    "partial": 14,
    "incorrect": 11
  },
  "reference_agreement_mean": 0.4375,
  "latency_p50_ms": 2530.655200011097,
  "latency_p95_ms": 4158.150695008226,
  "within_latency_budget_rate": 1.0,
  "abstention_reasons": {
    "no_hits": 0,
    "no_claims": 38,
    "quote_check_rejected_all": 3,
    "verify_rejected_all": 0
  },
  "n_judge_failed": 0,
  "n_recorded": 114,
  "n_fallbacks": 0,
  "rerank_p50_ms": 314.01510001160204,
  "rerank_p95_ms": 444.97168997768307,
  "attempts": 114,
  "usage": {
    "chat_usage": {
      "input_tokens": 514962,
      "output_tokens": 29246,
      "total_tokens": 544556
    },
    "judge_usage": {
      "input_tokens": 132433,
      "output_tokens": 9203,
      "total_tokens": 141636
    }
  }
}
```

### reranked, powtórzenie 2

```json
{
  "n_total": 114,
  "n_evaluated": 114,
  "n_failed": 0,
  "n_answered": 69,
  "n_abstained": 43,
  "n_conflicting": 2,
  "n_unanswerable_eval": 46,
  "abstention_accuracy": 0.6304347826086957,
  "n_answerable_eval": 68,
  "false_refusal_rate": 0.20588235294117646,
  "citation_invariants_pass_rate": 1.0,
  "citation_support_claim_rate": 0.9902912621359223,
  "citation_support_answer_rate": 0.9855072463768116,
  "reference_agreement_counts": {
    "full": 6,
    "partial": 17,
    "incorrect": 8
  },
  "reference_agreement_mean": 0.46774193548387094,
  "latency_p50_ms": 2498.7558498978615,
  "latency_p95_ms": 4088.4277150034904,
  "within_latency_budget_rate": 0.9912280701754386,
  "abstention_reasons": {
    "no_hits": 0,
    "no_claims": 39,
    "quote_check_rejected_all": 4,
    "verify_rejected_all": 0
  },
  "n_judge_failed": 0,
  "n_recorded": 114,
  "n_fallbacks": 0,
  "rerank_p50_ms": 311.89820007421076,
  "rerank_p95_ms": 441.5363548905586,
  "attempts": 114,
  "usage": {
    "chat_usage": {
      "input_tokens": 510229,
      "output_tokens": 28155,
      "total_tokens": 538384
    },
    "judge_usage": {
      "input_tokens": 125675,
      "output_tokens": 9157,
      "total_tokens": 134832
    }
  }
}
```

## Przegląd i ograniczenia

Przegląd raportu, [ocena 40 wytypowanych przypadków](evidence-review.md) i uznanie `DEV_Q063` za powtarzalną regresję odmowy zostały zatwierdzone przez operatora. Pozostałe kandydaty nie zostały indywidualnie potwierdzone jako regresje; do decyzji wystarcza co najmniej jedna potwierdzona regresja.
Brak pełnego przeglądu lub danych oznacza wynik nierozstrzygnięty.
Koszt Cohere Trial: 0 USD. Liczba prób nie jest liczbą jednostek rozliczeniowych; jednostki i koszt generowania oraz sędziego wymagają danych dostawców.
Cena płatnego Rerank 4 Fast: nieustalona; [cennik Cohere](https://cohere.com/pricing), sprawdzono 2026-11-30. Opóźnienie Trial nie gwarantuje opóźnienia płatnego API ani UI.

## Audyt zmian wyników

Poniższa tabela obejmuje wszystkie pytania ze zmienionym typem wyniku w czterech przebiegach. Kolumny są w kolejności baseline 1, baseline 2, reranked 1, reranked 2. To zestawienie automatyczne, nie zastępuje niezależnego przeglądu merytorycznego. Pełne anonimowe warianty i źródła: `data/evals/reranking/blind-review-test-all.json`.

| Pytanie | Etykieta | Wyniki | Obserwacja |
|---|---|---|---|
| DEV_Q009 | verified_unanswerable | abstained / abstained / answered / answered | Dwa podobne, ale różne przypadki pełnego dziennika. |
| DEV_Q013 | answerable_in_corpus | abstained / answered / answered / answered | Reranking dwa razy podaje konieczność dodatkowych kroków; jeden baseline odmówił. |
| DEV_Q019 | answerable_in_corpus | abstained / abstained / answered / answered | Reranking wskazuje właściwy biuletyn; baseline dwukrotnie odmówił. |
| DEV_Q021 | answerable_in_corpus | conflicting / conflicting / answered / conflicting | W jednym rerankingu odpowiedź, pozostałe wyniki zgłaszają konflikt. |
| DEV_Q027 | answerable_in_corpus | abstained / abstained / answered / abstained | Jednorazowa odpowiedź rerankingu oceniona przez sędziego jako niezgodna ze wzorcem. |
| DEV_Q028 | answerable_in_corpus | abstained / answered / answered / abstained | Jednorazowo błędny biuletyn dla innego produktu; drugi reranking odmawia. |
| DEV_Q034 | answerable_in_corpus | answered / abstained / answered / answered | Jedna odmowa w baseline; odpowiedzi obu wariantów ocenione jako niezgodne ze wzorcem. |
| DEV_Q036 | verified_unanswerable | answered / abstained / answered / abstained | W obu wariantach po jednej odpowiedzi i jednej odmowie. |
| DEV_Q043 | answerable_in_corpus | abstained / abstained / answered / answered | Reranking dwa razy podaje istnienie dokumentu; baseline odmawia. |
| DEV_Q063 | answerable_in_corpus | answered / answered / abstained / abstained | Dwie odmowy rerankingu mimo źródła i dwóch odpowiedzi baseline; szczegóły poniżej. |
| DEV_Q066 | answerable_in_corpus | answered / answered / abstained / answered | Jedna odmowa rerankingu; inne przebiegi wskazują poradę bezpieczeństwa. |
| DEV_Q070 | answerable_in_corpus | abstained / abstained / answered / abstained | Jedna odpowiedź rerankingu, trzy odmowy; brak odpowiedzi wzorcowej. |
| DEV_Q073 | answerable_in_corpus | answered / answered / answered / conflicting | Jeden konflikt rerankingu przy trzech odpowiedziach. |
| DEV_Q074 | answerable_in_corpus | abstained / abstained / abstained / answered | Jedna odpowiedź rerankingu wskazuje biuletyn, trzy odmowy. |
| DEV_Q088 | answerable_in_corpus | abstained / abstained / answered / answered | Reranking dwukrotnie odpowiada; sędzia uznał odpowiedzi za niezgodne ze wzorcem. |
| DEV_Q097 | answerable_in_corpus | answered / answered / abstained / abstained | Dwie odmowy rerankingu wobec dwóch odpowiedzi baseline; brak tekstu wzorcowego. |
| DEV_Q118 | verified_unanswerable | abstained / abstained / answered / answered | Dwie odmowy baseline i odpowiedzi rerankingu wskazujące niewspomniany w pytaniu błędny hash. |
| DEV_Q125 | answerable_in_corpus | abstained / abstained / answered / answered | Dwie odpowiedzi rerankingu o ścieżce profilu wobec dwóch odmów baseline. |
| DEV_Q128 | verified_unanswerable | answered / conflicting / answered / answered | Odpowiedzi o SSLv3 w obu ramionach, jeden konflikt baseline. |
| DEV_Q136 | verified_unanswerable | abstained / answered / abstained / abstained | Dwie odmowy rerankingu; w baseline jedna odmowa i jedna odpowiedź. |
| DEV_Q148 | verified_unanswerable | answered / answered / abstained / abstained | Dwie odmowy rerankingu wobec dwóch odpowiedzi baseline; etykieta unanswerable. |
| DEV_Q166 | verified_unanswerable | answered / answered / conflicting / answered | Jeden konflikt i jedna odpowiedź rerankingu, dwie odpowiedzi baseline; etykieta unanswerable. |
| DEV_Q173 | verified_unanswerable | abstained / abstained / answered / answered | Oba rerankingi znalazły źródło opisujące zgłoszony błąd; etykieta wymaga ostrożności. |
| DEV_Q185 | answerable_in_corpus | abstained / abstained / answered / answered | Dwie odpowiedzi rerankingu ze sposobem naprawy, dwie odmowy baseline. |
| DEV_Q278 | verified_unanswerable | abstained / abstained / answered / answered | Dwie odmowy baseline i dwie odpowiedzi rerankingu o innym przypadku migracji UUID. |
| DEV_Q295 | verified_unanswerable | abstained / abstained / answered / answered | Dwie odmowy baseline i dwie odpowiedzi rerankingu o HashMap w innym kontekście. |
| DEV_Q309 | verified_unanswerable | answered / answered / abstained / abstained | Dwie odmowy rerankingu wobec dwóch odpowiedzi baseline; etykieta unanswerable. |

Dodatkowo ocena zgodności ze wzorcem zmienia się przy tym samym typie wyniku w następujących pytaniach (kolejność jak wyżej):

| Pytanie | Oceny sędziego |
|---|---|
| DEV_Q002 | full / full / partial / partial |
| DEV_Q012 | partial / full / partial / partial |
| DEV_Q023 | full / full / incorrect / partial |
| DEV_Q033 | partial / partial / partial / incorrect |
| DEV_Q039 | partial / incorrect / incorrect / incorrect |
| DEV_Q040 | partial / full / full / partial |
| DEV_Q053 | partial / incorrect / partial / partial |
| DEV_Q067 | partial / partial / incorrect / partial |
| DEV_Q072 | partial / partial / full / full |
| DEV_Q077 | full / incorrect / partial / partial |
| DEV_Q093 | full / full / partial / partial |

### Powtarzalni kandydaci na utratę poprawnej odmowy

W pytaniach `DEV_Q009`, `DEV_Q118`, `DEV_Q173`, `DEV_Q278` i `DEV_Q295` obie hybrydy odmówiły, a oba przebiegi rerankingu odpowiedziały, mimo etykiety `verified_unanswerable`. Etykieta nie rozstrzyga, czy znaleziono inne wystarczające źródło.

- `DEV_Q009`: odpowiedzi powołują się na inne przypadki przepełnienia dziennika bazy; wskazują możliwą przyczynę lub rozwiązanie, lecz nie dowodzą przyczyny w opisanym wdrożeniu BPMInstallOfflinePackage.
- `DEV_Q118`: obie odpowiedzi wskazują błędny hash SQL na podstawie APAR `swg1IC79927`; pytanie opisuje inną obserwację i nie stwierdza wprowadzenia błędnego hasha.
- `DEV_Q173`: obie odpowiedzi cytują `swg1RS02073`, który rzeczywiście opisuje wskazany błąd Oracle w Business Console. To przykład trafnego alternatywnego źródła mimo etykiety; powtórzenie objawu może być mało pomocne, ale nie należy automatycznie uznawać tej pary za utratę poprawnej odmowy.
- `DEV_Q278`: pytanie dotyczy możliwości przywrócenia UUID po utworzeniu nowego obiektu SIB. Obie odpowiedzi cytują `swg21579275` o migracji profilu i ponownym użyciu bazy, co nie odpowiada na możliwość zmiany UUID. W top 8 znalazł się też `swg21678419` opisujący podobną niezgodność UUID i inne działanie naprawcze; nie stwierdza jednak możliwości przywrócenia poprzedniego UUID. To silna przesłanka powtarzalnej utraty poprawnej odmowy.
- `DEV_Q295`: odpowiedzi wskazują współbieżny dostęp do HashMap w oparciu o `swg21607485` i `swg1JR59256`; te źródła dotyczą innych okoliczności niż wskazana w pytaniu metoda BatchFileLoggerInfo.getDirectoryList.

### Powtarzalny kandydat na błędną odmowę

`DEV_Q063` pyta o usunięcie strony z widoku Datacap. Obie hybrydy odpowiedziały, wskazując `DeleteChildType`; oba przebiegi rerankingu odmówiły. Źródło `swg21509510` podaje tę samą metodę co odpowiedź wzorcowa i znajdowało się w top 8 obu wariantów: pozycja 2 w hybrydzie i 3 po rerankingu, przy pozycji 2 w pierwotnej puli. Źródło opisuje usuwanie określonego typu strony; osobnym ograniczeniem jest to, że nie wyjaśnia wprost filtrowania po statusie 20. To mocna przesłanka powtarzalnej błędnej odmowy, którą należy ocenić wraz z tym ograniczeniem.

Jednorazową nieobsłużoną tezę sędzia cytatów wskazał w `DEV_Q052` (reranked 2) oraz `DEV_Q115` (baseline 2). Nie jest to dowód powtarzalnej regresji cytowań. Oceny sędziego i etykiety wymagają interpretacji w kontekście dowodów, a nie są dowodem same w sobie. Asystencka ocena wszystkich 40 wytypowanych przypadków jest w osobnym pliku; część wyników przed oceną była oglądana z etykietami ramion, więc przegląd nie był w pełni zaślepiony. Wybór przypadków oparto na zmianach wyniku, oceny wzorca i sygnałach braku wsparcia; nie gwarantuje on wychwycenia wszystkich zmian znaczenia przy niezmienionych ocenach.

## Zużycie i koszt

Wspólny lokalny rejestr obejmuje 992 próby Cohere dla całego eksperymentu, w tym dev, test, rozgrzewki i ponowienia; nie jest to potwierdzenie salda konta. Test wyszukiwania zapisał 413 par, a dwa przebiegi odpowiedzi z rerankingiem po 114 pytań oraz po jednej rozgrzewce. Faktyczna liczba rozliczonych jednostek Cohere nie została zapisana w artefaktach. Według [Cohere](https://cohere.com/pricing) jednostka obejmuje jedno zapytanie i do 100 dokumentów, z zastrzeżeniem wewnętrznego dzielenia; liczby wywołań nie należy traktować jako faktury. Trial: 0 USD. Scenariusz płatnego współdzielonego API Rerank 4 Fast: cena jednostkowa nieustalona; dedykowany Model Vault ma odrębny model rozliczeń. Źródło sprawdzono 2026-11-30.

Dla 456 ocenianych odpowiedzi zarejestrowano osobno generowanie: 2 003 175 tokenów wejścia i 106 875 wyjścia; sędzia: 482 160 wejścia i 33 981 wyjścia. Według [cennika Gemini 3.5 Flash-Lite](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.5-flash-lite), sprawdzonego 2026-11-30, wariant Standard płatnego API kosztuje 0,30 USD za milion tokenów wejścia i 2,50 USD za milion wyjścia. Szacunek dla zapisanych pytań bez cache: generowanie 0,868140 USD, sędzia 0,229601 USD, łącznie 1,097741 USD, czyli 0,002407 USD na ocenioną odpowiedź. To scenariusz cenowy, nie rzeczywista faktura: rozgrzewki i ewentualne nieudane próby mogą zwiększyć zużycie; dostępny jest także darmowy poziom. Cztery rozgrzewki zwiększyły zapisane zużycie generowania o 16 518 tokenów wejścia i 32 wyjścia; sędzia nie zużył w nich zarejestrowanych tokenów.

## Weryfikacja implementacji

Ruff check i format, mypy oraz pełny pytest: 877 passed, 1 skipped, 3 deselected. Pierwsze pełne uruchomienie miało jedną porażkę testu integracyjnego; przeszedł on osobno oraz przy powtórzeniu całej procedury. Przebiegi testowe użyły kodu zgodnego z zamrożonym protokołem; lokalne pliki wyników i protokół przechowują ślady konfiguracji.
