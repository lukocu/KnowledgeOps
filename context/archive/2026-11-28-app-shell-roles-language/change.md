---
change_id: app-shell-roles-language
title: App shell roles language
status: archived
created: 2026-11-28
updated: 2026-11-28
archived_at: 2026-11-28T20:22:28Z
---

## Notes

Bez osobnego planu. Zakres S-03 powstał w S-02 (`context/archive/2026-11-23-grounded-answer-or-abstention/`, faza 4).

Sprawdzenie kodu z 2026-11-28 wykazało dwie luki, obie poprawione w tej zmianie:

- Strona błędu (w tym 404) nie miała oznaczenia DEMO (`frontend/app/root.tsx`).
- Informacja przy przełączniku PL/EN nie wymieniała analizy (FR-018). Nagłówek na kanwie nadal wymienia tylko pytania i odpowiedzi; przyjęto brzmienie z PRD.

Bez zmian: poniżej 768 px notka o roli jest tylko dla czytników ekranu i w `title`. Kompletność kluczy tłumaczeń sprawdza `npm run typecheck`, bez osobnego testu.
