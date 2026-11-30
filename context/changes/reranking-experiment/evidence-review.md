# Przegląd dowodów — 40 pytań

Oceny wykonano na podstawie anonimowego zestawienia pytań, odpowiedzi, cytatów i źródeł. Przypadki i wyniki automatyczne były wcześniej częściowo oglądane z etykietami ramion, dlatego nie jest to w pełni zaślepiony niezależny przegląd. Ocena jest asystencka, a nie potwierdzeniem przez człowieka.

Następnie odsłonięto mapowanie wariantów. Dla źródeł cytowanych poniżej podano pozycję w top 8 i pierwotnej puli rerankingu; `—` oznacza brak w zapisanej liście. Pełne teksty wszystkich źródeł są w lokalnym `blind-review-test-all.json` i wynikach `answers-test-*.json`.

## DEV_Q002

A/C podają przyczynę bez wyraźnego zalecenia instalacji; B/D bardziej szczegółowe. Wszystkie cytują właściwy dokument. Różnica kompletności, brak wykazanego błędu cytowania.

Mapowanie: A = reranked 2, B = baseline 2, C = reranked 1, D = baseline 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21978390 | 4 | 4 | 1 | 1 | 4 / 4 |

## DEV_Q009

A/D odmawiają. B przypisuje przyczynę na podstawie innego produktu, C sugeruje zwiększenie bazy bez wykazania przyczyny BPM; dowody nie rozstrzygają konkretnego wdrożenia. Kandydat na utratę poprawnej odmowy.

Mapowanie: A = baseline 1, B = reranked 1, C = reranked 2, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21348092 | — | — | 8 | 8 | 10 / 10 |
| swg21636650 | 2 | 2 | 1, 6 | 1, 6 | 2, 20 / 2, 20 |

## DEV_Q012

A–D podają tę samą przyczynę i ten sam dokument. Wzorzec dodatkowo omawia wersję kernela; warianty pomijają szczegóły. Ocena sędziego różni się mimo zbliżonej treści.

Mapowanie: A = baseline 1, B = reranked 2, C = baseline 2, D = reranked 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21959723 | 1 | 1 | 1 | 1 | 1 / 1 |

## DEV_Q013

B odmawia; A/C/D ogólnie stwierdzają możliwe dodatkowe kroki, C wskazuje dokumentację. Żaden nie wymienia konkretnych kroków; częściowo użyteczne.

Mapowanie: A = reranked 2, B = baseline 1, C = reranked 1, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg24037227 | 1 | 1 | 1 | 1 | 1, 13 / 1, 13 |
| swg24039916 | — | — | 3 | 3 | 19 / 19 |

## DEV_Q019

B/C odmawiają, A/D korzystają z właściwego biuletynu FREAK; D zawiera wersje ze wzorca. Obecność trafnego źródła wspiera odpowiedzi.

Mapowanie: A = reranked 1, B = baseline 1, C = baseline 2, D = reranked 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21700397 | 2 | 2 | 1 | 1 | 2 / 2 |

## DEV_Q021

B/C/D zgłaszają konflikt. A wskazuje disable/enable wsparte swg21298897, ale dodaje ogólne zalecenie polityki cache, gdy wzorzec zastrzega lokalne WSDL. Nie oceniam automatycznie całej odpowiedzi jako poprawnej.

Mapowanie: A = reranked 1, B = reranked 2, C = baseline 1, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21298897 | 1 | 1 | 2 | 2 | 1 / 1 |
| swg21330218 | 4 | 4 | 3 | 3 | 4 / 4 |

## DEV_Q023

B/D wskazują właściwe API getWarnings; A/C odsyłają ogólnie do dokumentu diagnostycznego i nie podają API. Wsparcie cytatów obecne, odpowiedzi są mniej szczegółowe względem wzorca.

Mapowanie: A = reranked 2, B = baseline 1, C = reranked 1, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21433278 | 5, 6 | 5, 6 | 7 | 7 | 5, 6 / 5, 6 |
| swg21627010 | 4, 7, 8 | 4, 7, 8 | 1, 3 | 1, 3 | 4, 7, 8 / 4, 7, 8 |

## DEV_Q027

B/C/D odmawiają; A opisuje inne ustawienie katalogu, a nie wymagane we wzorcu skipsamebatch. Jest to tylko częściowo związany dokument, nie dowód pełnego rozwiązania.

Mapowanie: A = reranked 1, B = baseline 2, C = baseline 1, D = reranked 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21672896 | — | — | 2 | 2 | 19 / 19 |

## DEV_Q028

A/B odmawiają, C cytuje ten sam CVE dla innego produktu, D ogólny właściwy produkt bez szczegółów. C nie dowodzi wpływu na WSRR; jednorazowe pogorszenie możliwe.

Mapowanie: A = baseline 1, B = reranked 2, C = reranked 1, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21882549 | — | — | 7 | 7 | 20 / 20 |
| swg21975747 | 4 | 4 | — | — | 4 / 4 |

## DEV_Q033

A–D cytują limit 2048 i Log Action, ale pytanie już korzysta z log-action; nie wyjaśniają jasno obejścia dla syslog-TCP. Wzorzec wskazuje serwer daemon. Oceny sędziego nie dowodzą trwałej różnicy.

Mapowanie: A = reranked 2, B = baseline 2, C = baseline 1, D = reranked 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21447824 | 5 | 5 | 1 | 1 | 5 / 5 |

## DEV_Q034

D odmawia, C dotyczy beta profilera WAS 8, A/B cytują inny kontekst wersji 11 i nie odpowiadają o WAS 8. Żaden wariant nie zawiera wskazanego we wzorcu Health Center.

Mapowanie: A = reranked 2, B = reranked 1, C = baseline 1, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21653445 | 1 | 1 | 4 | 4 | 1 / 1 |
| swg24029124 | 4 | 4 | 2 | 2 | 4 / 4 |

## DEV_Q036

A/B odmawiają; C/D przytaczają możliwy konflikt portów w Launcher. Dokument jest związany z objawem, lecz sam nie potwierdza stanu portów w konkretnym przypadku; etykieta nie rozstrzyga tej przyczyny.

Mapowanie: A = reranked 2, B = baseline 2, C = baseline 1, D = reranked 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg1PK88357 | 3, 5 | 3, 5 | 2, 6 | 3, 6 | 3, 5 / 3, 5 |

## DEV_Q039

A–D cytują podobny problem z ramdisk dla wydania OVA 5.0.0.0, podczas gdy pytanie dotyczy 5.0.0.8; żadna odpowiedź nie podaje rozwiązania ze wzorca. Brak trwałej różnicy w cytowaniach.

Mapowanie: A = reranked 2, B = baseline 1, C = reranked 1, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg1IC92476 | 4 | 4 | 6 | 6 | 4 / 4 |

## DEV_Q040

A–D wskazują LD_LIBRARY_PATH i GSKit, zgodnie z kierunkiem wzorca. Dokument wymienia Apache 2.2, a pytanie 2.4; dokładne zastosowanie wymaga ostrożności. A/C pomijają numer źródłowej wersji.

Mapowanie: A = reranked 1, B = reranked 2, C = baseline 2, D = baseline 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21600618 | 1 | 1 | 1 | 1 | 1 / 1 |

## DEV_Q043

A/B odmawiają; C/D identyfikują właściwy dokument pobierania, ale nie wyliczają numerów części ani kroków wzorca. Częściowa odpowiedź, nie pełne rozwiązanie.

Mapowanie: A = baseline 2, B = baseline 1, C = reranked 1, D = reranked 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg24042656 | 2 | 2 | 1, 4 | 1, 4 | 2, 17 / 2, 17 |

## DEV_Q052

A/C podają dwie potencjalne przyczyny, B/D jedną; C przy pierwszej tezie cytuje tylko utrzymywanie referencji, a nie skutki awarii, co uzasadnia pojedynczy sygnał braku wsparcia. Wzorzec wymaga restartu obiektu certyfikatu przy tej samej nazwie; żadna odpowiedź go nie podaje.

Mapowanie: A = reranked 1, B = baseline 1, C = reranked 2, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21455210 | 6 | 6 | 2 | 2 | 6 / 6 |
| swg21509220 | 1, 4 | 1, 4 | 1, 5, 6 | 1, 5, 6 | 1, 4, 14 / 1, 4, 14 |

## DEV_Q053

A–D właściwie opisują sytuację po usunięciu Portalu, lecz pomijają wymienione we wzorcu pliki do usunięcia. Oceny sędziego wahają się przy bardzo podobnej treści.

Mapowanie: A = reranked 1, B = baseline 1, C = reranked 2, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21635341 | 1 | 1 | 1 | 1 | 1 / 1 |

## DEV_Q063

A/C podają DeleteChildType ze źródła swg21509510, zgodnie ze wzorcem; B/D odmawiają mimo obecności źródła. Źródło mówi o typie strony, nie dowodzi bezpośrednio filtrowania według statusu. Powtarzalny kandydat na błędną odmowę.

Mapowanie: A = baseline 2, B = reranked 1, C = baseline 1, D = reranked 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21509510 | 2 | 2 | 3 | 3 | 2 / 2 |

## DEV_Q066

A odmawia, B zaleca kontakt z Red Hat według innego biuletynu, C/D potwierdzają istnienie wymaganego działania bez szczegółów. Jednorazowe pogorszenie przy A, a nie powtarzalne.

Mapowanie: A = reranked 1, B = reranked 2, C = baseline 1, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg22003256 | — | — | 1 | 1 | 10 / 10 |
| swg22013693 | 1 | 1 | — | — | 1 / 1 |

## DEV_Q067

A–D wskazują możliwą synchronizację grup ze swg1JR53918, lecz nie podają zmiany connectTimeout ze wzorca. Różnice werdyktu sędziego nie dowodzą zmiany wsparcia cytatu.

Mapowanie: A = baseline 1, B = reranked 1, C = baseline 2, D = reranked 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg1JR53918 | 3 | 3 | 1 | 1 | 3 / 3 |

## DEV_Q070

A/C/D odmawiają, B omawia ten sam CVE w Apache Tomcat, lecz nie wykazuje wpływu na pytany produkt MQ File Transfer Edition. Potrzeba innego źródła do pełnej odpowiedzi.

Mapowanie: A = baseline 2, B = reranked 1, C = baseline 1, D = reranked 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21990371 | 3 | 3 | 2 | 2 | 3 / 3 |

## DEV_Q072

A/D ogólnie odsyłają do biuletynu, B/C podają odpowiednie łącza dotyczące WMB i IIB. Wszystkie mają cytaty, B/C są bardziej użyteczne; sędzia ocenia je wyżej.

Mapowanie: A = baseline 2, B = reranked 1, C = reranked 2, D = baseline 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21701526 | 2 | 2 | 7 | 7 | 2 / 2 |
| swg22001612 | — | — | 1 | 1 | 10 / 10 |
| swg22005576 | 8 | 8 | 3 | 3 | 8 / 8 |
| swg22010659 | 4 | 4 | 4, 6 | 4, 6 | 4, 18 / 4, 18 |

## DEV_Q073

A/B/C przedstawiają zalecenie kontaktu z IBM oraz działania oparte na cytatach, D zgłasza konflikt. C pomija część wariantów A/B; jednorazowy konflikt wymaga sprawdzenia przyczyn.

Mapowanie: A = baseline 2, B = baseline 1, C = reranked 1, D = reranked 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg1IT12103 | 2, 4, 5 | 2, 4, 5 | 3, 6, 7 | 3, 6, 7 | 2, 4, 5 / 2, 4, 5 |
| swg1SA96071 | 6 | 6 | 5 | 5 | 6 / 6 |
| swg21237907 | 1, 3 | 1, 3 | 1, 2 | 1, 2 | 1, 3 / 1, 3 |

## DEV_Q074

B/C/D odmawiają; A podaje biuletyn dla wskazanego CVE z cytowanego dokumentu. A jest częściowo użyteczne, chociaż nie streszcza szczegółów ze wzorca.

Mapowanie: A = reranked 2, B = reranked 1, C = baseline 1, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21959352 | 8 | 8 | 2 | 2 | 8 / 8 |

## DEV_Q077

A/C/D zalecają kontakt z IBM SPSS Support, B podaje tylko wyczerpanie licencji. Wzorzec mówi o kontakcie ze sprzedawcą Gradpack; z cytatu nie wynika równoważność tych kanałów.

Mapowanie: A = reranked 2, B = baseline 2, C = reranked 1, D = baseline 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21480566 | 6 | 6 | 3 | 3 | 6 / 6 |

## DEV_Q088

C/D odmawiają; A/B wymieniają możliwe przyczyny pustej listy z innego dokumentu, ale nie wskazują awarii cqreg initialize ze wzorca. Ocena sędziego niezgodna; istnienie możliwej alternatywy nie dowodzi przyczyny konkretnej instalacji.

Mapowanie: A = reranked 1, B = reranked 2, C = baseline 2, D = baseline 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21416533 | — | — | 2 | 2 | 17 / 17 |

## DEV_Q093

B/D podają jednoczesne przekazanie kodów DASH i Jazz zgodne ze wzorcem; A/C opisują uruchomienie skanera z kreatora z innego źródła. Odpowiedzi są użyteczne w różnych zakresach, ale A/C pomijają szczegół wzorca.

Mapowanie: A = reranked 1, B = baseline 1, C = reranked 2, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21695182 | — | — | 1 | 1 | 13 / 13 |
| swg21696179 | 1 | 1 | 4 | 4 | 1 / 1 |

## DEV_Q097

A/D odmawiają mimo odpowiedniego dokumentu o CVE, B/C cytują źródło swg22003509 i opisują zjawisko. Wzorzec tekstowy jest pusty; etykieta answerable i trafny dokument wspierają ocenę odmowy, choć B nie podaje właściwego linku.

Mapowanie: A = reranked 2, B = baseline 1, C = baseline 2, D = reranked 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg22003509 | 1 | 1 | 1 | 1 | 1 / 1 |

## DEV_Q115

A–D wskazują odpowiedni biuletyn CVE; D twierdzi także konkretny zakres wersji, którego pokazany cytat nie zawiera. Pełny fragment swg22011689 wymienia jednak wydania od 7.0.0 do 7.0.4. Sygnał sędziego dotyczy jednorazowo wariantu A i nie dowodzi powtarzalnej regresji; sam wycinek cytatu D nie obejmuje danych o wersjach.

Mapowanie: A = baseline 2, B = baseline 1, C = reranked 2, D = reranked 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg22011689 | 2 | 2 | 1 | 1 | 2 / 2 |

## DEV_Q118

B/D odmawiają, A/C cytują awarię po podaniu błędnego hasha SQL. Pytanie nie wskazuje takiej operacji ani zgodności stosu; możliwość nie jest dowodem konkretnej przyczyny. Kandydat na utratę poprawnej odmowy.

Mapowanie: A = reranked 2, B = baseline 2, C = reranked 1, D = baseline 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg1IC79927 | — | — | 7 | 7 | 20 / 20 |

## DEV_Q125

B/C odmawiają, A/D podają nieistniejącą ścieżkę i wymagane uprawnienia, co odpowiada opisowi błędu i cytowanym dokumentom. Brak tekstu wzorcowego nie oznacza braku dowodu.

Mapowanie: A = reranked 2, B = baseline 1, C = baseline 2, D = reranked 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg1JR51714 | 1, 2, 8 | 1, 2, 8 | 1, 2, 5 | 1, 2, 5 | 1, 2, 8, 13 / 1, 2, 8, 13 |
| swg21649807 | 4 | 4 | 6 | 6 | 4 / 4 |

## DEV_Q128

A/B/D mówią o SSLv3, C zgłasza konflikt. A podaje niebezpieczną zmianę jako możliwą, z ostrzeżeniem; źródła nie wykazują, że to przyczyna konkretnego błędu użytkownika.

Mapowanie: A = baseline 1, B = reranked 2, C = baseline 2, D = reranked 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| isg3T1026401 | 5 | 5 | 5 | 5 | 5 / 5 |
| swg1IO23015 | 7 | 7 | — | — | 7 / 7 |

## DEV_Q136

A/B/C odmawiają, D wskazuje możliwą korupcję schematu po migracji. Cytat dotyczy zbliżonego objawu i formułuje hipotezę; nie dowodzi przyczyny tego konkretnego przypadku.

Mapowanie: A = reranked 1, B = baseline 1, C = reranked 2, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21616403 | 4 | 4 | 3, 4 | 3, 4 | 4, 10, 13 / 4, 10, 13 |

## DEV_Q148

A/B odmawiają, C/D wskazują potrzebę aktualizacji OS i Javy po zmianach DST. Źródło dotyczy pytania, mimo etykiety unanswerable; odpowiedź jest ogólna i bez szczegółów BPM.

Mapowanie: A = reranked 2, B = reranked 1, C = baseline 1, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21251761 | 2, 5 | 2, 5 | 6 | 6 | 2, 5 / 2, 5 |

## DEV_Q166

A/D cytują kilka wersji, B dwa pakiety, C zgłasza konflikt. Pytanie nie podaje wersji WAS; źródła dotyczą różnych wydań, więc nie dają jednej uniwersalnej wersji. Odpowiedź wymaga doprecyzowania wersji.

Mapowanie: A = baseline 2, B = reranked 2, C = reranked 1, D = baseline 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg1PI31576 | 2 | 2 | 6 | 6 | 2 / 2 |
| swg1PI35905 | 6 | 6 | 7 | 7 | 6 / 6 |
| swg1PI53190 | 8 | 8 | 8 | 8 | 8 / 8 |
| swg1PI70191 | 1 | 1 | 4 | 4 | 1 / 1 |
| swg1PI74862 | 5 | 5 | 5 | 5 | 5 / 5 |
| swg1PI84053 | 4 | 4 | 3 | 3 | 4 / 4 |
| swg1PM31880 | 3 | 3 | 2 | 2 | 3 / 3 |
| swg1PM41741 | 7 | 7 | — | — | 7 / 7 |

## DEV_Q173

B/C odmawiają; A/D cytują dokument opisujący ORA-01795 w Business Console. Jest rzeczywiste trafne źródło mimo etykiety unanswerable, choć odpowiedź tylko powtarza objaw i nie proponuje naprawy.

Mapowanie: A = reranked 2, B = baseline 1, C = baseline 2, D = reranked 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg1RS02073 | — | — | 2 | 2 | 12 / 12 |

## DEV_Q185

A/D odmawiają; B/C podają procedurę resetu Service53 z dokumentu odpowiadającego wskazanym kodom. B ma cytat tylko ostatniego kroku dla obszernej tezy, C cytuje także początek procedury; pełne pokrycie B wymaga uwagi.

Mapowanie: A = baseline 2, B = reranked 1, C = reranked 2, D = baseline 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg1IT06798 | 1 | 1 | 1, 2 | 1, 2 | 1, 12 / 1, 12 |

## DEV_Q278

A/C odmawiają; B/D opisują inną migrację profilu i nie odpowiadają, czy można przywrócić UUID. W grafie jest także dokument o niezgodności UUID, lecz nie rozstrzyga pytania o przywrócenie starej wartości. Kandydat na utratę poprawnej odmowy.

Mapowanie: A = baseline 2, B = reranked 2, C = baseline 1, D = reranked 1.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21579275 | — | — | 6 | 6 | 18, 19 / 18, 19 |

## DEV_Q295

A/B odmawiają; C/D cytują HashMap i SDOComplexType, a pytanie wskazuje BatchFileLoggerInfo.getDirectoryList. Podobny objaw nie dowodzi tej samej przyczyny. Kandydat na utratę poprawnej odmowy.

Mapowanie: A = baseline 2, B = baseline 1, C = reranked 1, D = reranked 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg1JR59256 | — | — | 3 | 3 | 9 / 9 |
| swg21607485 | 6 | 6 | 2 | 2 | 6 / 6 |

## DEV_Q309

B/C odmawiają; A/D podają właściwy biuletyn Logjam z swg21961072. Etykieta unanswerable jest wątpliwa, bo alternatywne źródło odpowiada na pytanie o lokalizację informacji.

Mapowanie: A = baseline 1, B = reranked 2, C = reranked 1, D = baseline 2.

| Dokument | Baseline 1 | Baseline 2 | Reranked 1 | Reranked 2 | Pula 1 / 2 |
|---|---:|---:|---:|---:|---:|
| swg21961072 | 2 | 2 | — | — | 2 / 2 |
