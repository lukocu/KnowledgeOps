# Answer Cache Experiment — Plan Brief

> [Pełny plan](plan.md) · [Research](research.md)

## Co i po co

S-14 bada, czy powtarzające się pytania w KnowledgeOps da się obsłużyć szybciej i taniej przy zachowaniu poprawności oraz aktualnych cytatów. Porówna brak cache, dopasowanie dokładne i dopasowanie semantyczne w tym samym benchmarku.

## Punkt wyjścia

S-06 dostarcza ewaluację TechQA i narzędzia oceny, a S-13 wzorzec zamrażania protokołu. Zbiór S-06 wymaga uzupełnienia o parafrazy, myląco podobne pytania i zmiany danych.

## Efekt

Operator uruchamia trzy tryby na tych samych sekwencjach i otrzymuje raport ze wskazaniem błędnych trafień, kosztu, czasu i jakości. Raport podaje udział powtórzeń, przy którym oszczędności mogą pokryć narzut cache.

## Decyzje

| Decyzja | Wybór | Uzasadnienie | Źródło |
| --- | --- | --- | --- |
| Dane | TechQA i kontrolowane zmiany źródła | Pozwala porównać naturalne pytania i przypadki o znanym momencie zmiany. | Uzgodnienie |
| Kalibracja | Osobny dev, zamrożony próg przed testem | Ustawienia powstają bez podglądania wyników testu. | Research |
| Błędne trafienia | Każde potwierdzone błędne trafienie wyklucza rekomendację wariantu semantycznego | Błąd ponownego użycia może wprowadzić konsultanta w błąd mimo poprawnie wyglądających cytatów. | Uzgodnienie |
| Przegląd | Agent ocenia na podstawie źródeł, operator sprawdza przypadki sporne, błędy i ślepą próbkę | Oceny mają podstawę w dowodach i niezależną kontrolę. | Uzgodnienie |
| Koszt | Mały pilotaż przed pełnym przebiegiem | Limit wynika z zaobserwowanego nakładu. | Uzgodnienie |
| Opłacalność | Próg dla czasu i kosztu przy różnych udziałach powtórzeń | Pozwala odnieść pomiar do różnych rozkładów ruchu. | Uzgodnienie |

## Zakres i podejście

CLI uruchamia graf odpowiedzi i weryfikuje aktualność pamięci podręcznej względem sesji, źródeł, indeksu, modelu i promptów. W razie niepewności wykonuje świeży RAG. Zakres obejmuje dane, wykonanie benchmarku i raport. Poza zakresem są interfejs, produkcyjny magazyn i wdrożenie.

## Fazy

| Faza | Rezultat | Główne ryzyko |
| --- | --- | --- |
| 1. Dane i trzy warianty | Manifest, testy i smoke trzech trybów | Brak dowodu dla etykiety lub pozorna zmiana stanu. |
| 2. Pilotaż dev i protokół | Próg lub wyłączenie trafień przybliżonych, szacunek kosztu i przypięty protokół | Próba może nie dać bezpiecznego progu. |
| 3. Test i raport | Sparowane wyniki, przegląd i rekomendacja | Niepełne wyniki lub zbyt mało trafień, by poprzeć wdrożenie. |

Warunki obejmują lokalny dostęp do TechQA i indeksu. Pilotaż oraz pełny test wymagają dostępu do skonfigurowanych usług modeli. Przewidywany nakład to trzy sesje implementacyjne oraz przegląd dowodów przez operatora.

## Ryzyka i założenia

- Zmiana tekstu pod tym samym ID musi unieważnić wynik.
- Udział powtórzeń z benchmarku opisuje zaprojektowaną próbę. Model opłacalności wykorzystuje jawne założenia o udziale powtórzeń i parafraz.
- Przy braku podstaw do bezpiecznego trafienia w teście wariant semantyczny pozostaje w porównaniu z wyłączonymi trafieniami przybliżonymi.

## Kryteria sukcesu

- Trzy warianty przechodzą te same scenariusze, a źródła i indeks mają sprawdzalne wersje.
- Raport pokazuje trafienia, błędne ponowne użycia, jakość, czas i koszt. Odsyła do dowodów dla spornych i błędnych trafień.
- Rekomendacja uwzględnia wyniki przeglądu i próg opłacalności lub uzasadnia jego brak.
