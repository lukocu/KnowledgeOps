# S-12: eksperyment ze strategiami chunkingu — Plan Brief

> Full plan: `context/changes/chunking-experiment/plan.md`
> Research: `context/changes/chunking-experiment/research.md`

## What & Why

Operator porównuje pięć strategii chunkingu na tym samym zestawie pytań. Porównanie obejmuje recall, jakość cytatów, tokeny i koszt, a na końcu zapisuje uzasadnioną decyzję o strategii domyślnej. To kryterium Secondary z PRD i element S-12 kamienia M-1. Dziś jedyną strategią jest `sections-v1`, wybrana w S-01 bez porównania.

## Starting Point

- **Co już działa:** schemat i wyszukiwanie obsługują wiele zestawów fragmentów, a etykiety złote są dokumentowe, więc przetrwają zmianę chunkingu.
- **Co blokuje:**
  - import kasuje całą migawkę i wymaga pełnego korpusu;
  - wariantu nie da się wybrać;
  - zamrożona decyzja S-04 blokuje test dla nowego zestawu;
  - BM25 i embeddingi działają na `chunks.text`, czyli na tym samym tekście, z którego pochodzą cytaty.

## Desired End State

- W osobnej bazie eksperymentu jest pięć zestawów na wspólnym podkorpusie około 6000 dokumentów: `sections-v1`, `chars-v1`, `separators-v1`, `context-v1` i `topics-v1`.
- Każdy da się odbudować z hasha konfiguracji.
- Raport `eval-report.md` zawiera tabelę z n, decyzję S-12 zamrożoną przed testem i uzasadnienie. Produkcja zostaje bez zmian.

## Key Decisions Made

| Decision | Choice | Why (1 sentence) | Source |
| --- | --- | --- | --- |
| Kamień milowy | S-12 zostaje w M-1 | Zgodne z roadmapą i kryteriami Secondary PRD. | Plan |
| Warianty | Wszystkie cztery strategie z roadmapy i `sections-v1` jako punkt odniesienia | Wynik ma odpowiadać na pełne pytanie z roadmapy. | Plan |
| Korpus | Wspólny podkorpus: złote dokumenty, 20 sąsiadów BM25 na pytanie i dokumenty losowe do 6000 | Uczciwe porównanie za ułamek kosztu LLM; liczby nieporównywalne wprost z S-04. | Plan |
| Test | Wybór na dev, zamrożona decyzja S-12, jeden test zwycięzcy i punktu odniesienia | Ta sama dyscyplina co w S-04; test nie służy do wyboru. | Research OQ3 + Plan |
| Metryka główna | `recall_docs@8` (hybrid); dodatkowo recall przy budżecie 12 000 znaków i `recall_chunks@8` | `recall_chunks@8` faworyzuje duże fragmenty. | Research OQ4 + Plan |
| Cytaty i tokeny | Ewaluacja odpowiedzi na odpowiadalnych pytaniach dev dla każdego wariantu; na teście tylko zwycięzca i punkt odniesienia | Istniejący harness, rzeczywiste tokeny. | Research OQ5 + Plan |
| Koszt | Śledzony cennik `prices.json` ze źródłem i datą; koszt budowy osobno od kosztu na pytanie; embeddingi jako czas GPU | Kwoty są możliwe do sprawdzenia, a brak ceny jest jawny. | Research OQ6 + Plan |
| Splittery | Własny kod w `chunking.py`, bez `langchain-text-splitters` | Bez nowej zależności, niezmiennik offsetów zostaje. | Plan |
| Decyzja domyślna | Tylko zapis; przełączenie produkcji to osobna zmiana | Eksperyment nie rusza produkcji. | Plan |
| Reguła zwycięzcy | Więcej trafień `recall_docs@8` niż `sections-v1` i nie niższy `citation_support_claim_rate`; remis rozstrzyga budżet, potem tokeny; inaczej zostaje `sections-v1` | Chroni przed wyborem szumu. | Plan |
| Kontekst LLM | Kolumna `context` i `search_text` tylko dla BM25, FTS i embeddingu; prompt i cytaty na `text` | Kontekst z LLM nie jest dowodem. | Research §5 + Plan |
| Tematy LLM | LLM zwraca numery linii, nie tekst; niepoprawna odpowiedź albo za długi dokument wraca do `sections-v1` | Tekst fragmentu zawsze jest wycinkiem dokumentu. | Plan |
| Zestaw syntetyczny | Nie trafia do bazy eksperymentu | Nie miesza wariantów. | Research OQ7 + Plan |

## Scope

**In scope:**
- warianty `chars-v1` i `separators-v1`;
- import jednego zestawu bez kasowania innych;
- podkorpus jako osobna migawka;
- `--chunk-set` w ewaluacjach;
- migracje 0008 i 0009 (`search_text`);
- warianty `context-v1` i `topics-v1` z pamięcią podręczną LLM;
- decyzja S-12 z bramką;
- recall przy budżecie znaków, tokeny i koszt;
- `eval-report-chunking`;
- przeprowadzenie eksperymentu i raport;
- wpis w roadmapie.

**Out of scope:**
- przełączenie produkcji i pełny korpus dla wariantów LLM;
- nowe zależności;
- kontekst w prompcie odpowiedzi;
- etykiety na poziomie fragmentu;
- zmiany UI i API;
- zmiany parametrów wyszukiwania.

## Architecture / Approach

1. Podkorpus jest zamrożony w `backend/evals/chunking/subset.json` i importowany do bazy `knowledgeops_chunking` jako migawka `{parent}~sub-{sha}`.
2. Każdy wariant to jeden zestaw fragmentów z własnym `config_sha256`. Warianty LLM czytają pamięć podręczną w `/data` i zapisują zużycie tokenów.
3. Przebiegi `eval-retrieval` i `eval-abstention` z `--chunk-set` zasilają `eval-freeze-chunking-decision`.
4. Decyzja wpuszcza na test tylko dwa hashe. `eval-report-chunking` łączy przebiegi, długości fragmentów z bazy i cennik w jedną tabelę.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| --- | --- | --- |
| 1. Zestawy zależne od wariantu | `chars-v1`, `separators-v1`, import bez kasowania innych zestawów, `--chunker` | Zmiana JSON konfiguracji rozbija hash `sections-v1` |
| 2. Podkorpus i baza eksperymentu | `subset.json`, migawka podkorpusu, `--chunk-set`, test statystyk BM25 | IDF wspólne dla zestawów wymusza bazę na wariant |
| 3. Warianty z LLM | migracja 0009, `search_text`, `context-v1`, `topics-v1` | Przebudowa indeksu BM25 w głównej bazie; jakość kontekstu |
| 4. Harness eksperymentu | decyzja S-12 i bramka, `recall_budget@12000`, tokeny, cennik, raport | Reguła wyboru źle zakodowana |
| 5. Eksperyment i decyzja | przebiegi dev i test, `decision.json`, `eval-report.md`, roadmapa | Limity dostawcy LLM; małe n daje szerokie przedziały |

**Prerequisites:**
- główna baza z importem S-01 i embeddingami S-04;
- dane TechQA w `/data/raw/techqa`;
- działający Ollama `bge-m3` i klucz modelu czatu;
- ceny modeli sprawdzone przez operatora.

**Estimated effort:** około 4–5 sesji implementacji (fazy 1–4) i jedna sesja przebiegów (faza 5), plus czas budowy LLM (około 26 tys. wywołań).

## Open Risks & Assumptions

- **BM25 IDF:** może być liczone dla całego indeksu. Faza 2 to sprawdza, a przy wyniku pozytywnym każdy wariant dostaje osobną bazę.
- **Moc statystyczna:** n=175 na dev i około 47 pytań z cytowaniem dają szerokie przedziały. Reguła może więc zostawić `sections-v1` nawet przy lepszym wariancie.
- **Podkorpus:** z trudnymi rozpraszaczami jest łatwiejszy niż pełny korpus. Ranking wariantów może się różnić od rankingu na pełnym korpusie.
- **Migracja 0009** przebudowuje indeks BM25 w głównej bazie. Zakładamy, że wyniki `sections-v1` się nie zmienią; sprawdza to kryterium 3.6.
- **Ceny** wpisuje ręcznie operator i mogą się zestarzeć. Raport podaje datę sprawdzenia.

## Success Criteria (Summary)

- Pięć wariantów zbudowanych na tym samym podkorpusie. Każdy da się odtworzyć z hasha, a ponowny przebieg dev daje identyczną część deterministyczną.
- `eval-report.md` ma tabelę z n dla recall, cytatów, tokenów i kosztu oraz decyzję zamrożoną przed testem, z uzasadnieniem i ograniczeniami.
- Punkt odniesienia `sections-v1` i decyzja S-04 działają bez zmian.
