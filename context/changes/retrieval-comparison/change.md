---
change_id: retrieval-comparison
title: Retrieval comparison
status: implementing
created: 2026-11-27
updated: 2026-11-28
archived_at: null
---

## Notes

<!-- Free-form notes for this change: links, ad-hoc context, decisions that don't belong in research/frame/plan. -->

- 2026-11-28, przegląd próbki (3.4), odstępstwo od planu: etykiety próbki dodano automatycznie. Wynik: 30 `valid`, 8 `unclear`, 2 `invalid`.
- 2026-11-28, pełny `build-embeddings` (2.6): pokrycie 105 474/105 474, `missing = 0`; zakodowane 97 810, ponownie użyte 7 664; czas 2024,9 s (0:33:45); GPU RTX 5070 Ti, paczka 64.
- 2026-11-28, `vector` dla `TRAIN_Q000` (2.8, otwarte): złoty dokument na 1. miejscu; po rozgrzaniu 444–565 ms z embeddingiem (cel ok. 200 ms; k=10). Domyślny planner nie używa HNSW i liczy dokładnie (SQL przy k=100: ok. 370 ms). Z `enable_seqscan` i `enable_sort` ustawionymi na `off` używa HNSW: ok. 150 ms, zgodność z dokładnym wynikiem 93/100, w top 10 10/10. Jedno zapytanie. Decyzja potrzebna przed fazą 4.
