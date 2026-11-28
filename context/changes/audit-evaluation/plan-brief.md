# Ewaluacja audytu (S-11) — Plan Brief

> Full plan: `context/changes/audit-evaluation/plan.md`

## What & Why

Dodajemy polecenia, które mierzą, jak oceny audytu zgadzają się z etykietami (FR-015, sprawdzian 3). Bez tego nie wiadomo, czy audyt rozróżnia brak dowodu od sprzeczności.

## Starting Point

Graf audytu działa, ale nie ma jego ewaluacji. Pilotaż ma 12 przypadków z 3 spraw: bez zapisanych ocen tez, z opisami po polsku i etykietami ważnymi dla jednego dokumentu.

## Desired End State

Operator uruchamia ewaluację i dostaje raport: zgodność per kategoria, macierze pomyłek, medianę i p95 czasu, osobno dla dev i testu. Test na 24 nowych sprawach daje wynik „progi spełnione / niespełnione”; oba wyniki są poprawnym zakończeniem.

## Key Decisions Made

| Decision | Choice | Why (1 sentence) |
| --- | --- | --- |
| Zakres dokumentów | Progi na przypisanych dokumentach; cała migawka informacyjnie | Tylko w pierwszym zakresie etykiety są jednoznaczne. |
| Dopasowanie tez | Po nałożeniu fragmentów notatki (≥50% krótszego, 1:1) | Powtarzalne i bez modelu. |
| Etykiety dev | Szkic z opisów pilotażu, zatwierdza użytkownik | Niewiele pracy przed pierwszym przebiegiem. |
| Test | 24 sprawy z różnych dokumentów, po 6 na kategorię | Brak skorelowanych wariantów. |
| Autor testu | Użytkownik, z szablonem; bez modelu i wyników audytu | Ręczne etykiety i niezależność. |
| Błędy | Zawsze niezgodne, w mianowniku | Awaria nie może udawać trafnego „braku dowodów”. |
| Progi | Dwa: tezy i notatki; wartości po dev | Obejmują weryfikację i to, co widzi użytkownik. |
| Powtórki | 3 przebiegi; rozstrzyga pierwszy ważny testowy | Widać rozrzut i nie da się wybrać wyniku. |

## Scope

**In scope:** format i walidacja zestawów, miary i macierze, filtr po dokumencie, `eval-audit`, Langfuse, przygotowanie testu, zamrożenie progów, raport.

**Out of scope:** zmiany promptów, grafu, API i UI; sędzia LLM; ocena cytatów i kosztu; S-12–S-14; wnioski statystyczne.

## Architecture / Approach

Moduły `app/evals/audit_*.py` uruchamiają prawdziwy graf audytu z wstrzykniętym wyszukiwaniem, po jednym przypadku. Surowe przebiegi zostają w `data/evals/`, a do repo trafiają zestawy, decyzja o progach i raport bez treści dokumentów TechQA. Test rusza tylko przy zamrożonych progach i tym samym hashu konfiguracji.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| --- | --- | --- |
| 1. Reguły i zestaw dev | Miary, dopasowanie, 12 etykiet | Reguła dopasowania zaniża wynik przy innym podziale tez |
| 2. Uruchamianie | `eval-audit`, filtr, Langfuse | Zmiana wyszukiwania nie może ruszyć aplikacji |
| 3. Narzędzia testu | Kandydaci, szablon, walidator | Szablon niewygodny do ręcznej pracy |
| 4. Dev i progi | Raport, zamrożone progi | Mała, łatwa próba zawyża wynik dev |
| 5. Test i raport | Wynik końcowy | Czeka na 24 sprawy użytkownika |

**Prerequisites:** lokalna baza z migawką TechQA i wektorami, Ollama, klucz modelu czatu, klucze Langfuse.
**Estimated effort:** około 3–4 sesji na fazy 1–4; faza 5 zależy od czasu oznaczania 24 spraw.

## Open Risks & Assumptions

- Przy 24 notatkach jedna to ok. 4 punkty procentowe całej zgodności i ok. 17 w kategorii.
- Pilotaż jest prostszy od realnych spraw, więc progi z dev mogą okazać się zbyt wysokie na teście.
- Zmiana modelu, promptu lub parametrów po zamrożeniu blokuje test (inny hash).
- Całkowita awaria dostawcy w trakcie rozstrzygającego przebiegu liczy się jak błędy; kontrola wstępna tylko zmniejsza to ryzyko.
- Do 216 płatnych audytów.

## Success Criteria (Summary)

- Raport pokazuje dev i test osobno, z macierzami, liczebnością i ograniczeniami.
- Progi były zamrożone przed testem i nie dało się wybrać przebiegu po fakcie.
- Błędy techniczne i spadki wyszukiwania są widoczne i nie poprawiają wyniku.
