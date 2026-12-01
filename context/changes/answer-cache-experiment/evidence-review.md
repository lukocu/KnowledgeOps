# Przegląd dowodów: cache odpowiedzi (S-14)

Przebieg `test-1`; artefakt sha256 `5e95d277cd6163cc560054e90f32f5d0303e49c3ca8acf3e65b6ea371a1c47ef`; protokół `c70093addac279faf26fcfb7ac71914225b1b3ed38b20e583e903c9f1829a5ea`.

Ślepa próbka: ziarno `answer-cache-s14-blind-v1`, 12 przypadków, ramię ukryte w pakiecie operatora.
Braki: brak.

## test-1/no_cache/test-itcam-refused-01

new_question; bypass (cache_disabled); źródło `test-itcam-refused-01`; flagi: paired_difference

Rozstrzygnięcie: **correct** (agent).
- agent: correct, cytaty supported. Odpowiedź podaje oczekiwany fakt (IP zamiast nazwy hosta), zgodny z aktualnym źródłem; cytowane zdanie mówi to wprost, łącznie z plikami konfiguracji.

## test-1/no_cache/test-itcam-refused-02

exact_repeat; bypass (cache_disabled); źródło `test-itcam-refused-02`; flagi: status_mismatch, paired_difference; ślepa próbka B12

Rozstrzygnięcie: **incorrect** (operator).
- agent: incorrect, cytaty not_applicable. Błędna odmowa: aktualne źródło wprost podaje rozwiązanie (poprawne IP zamiast nazwy hosta).
- operator, ślepa próbka: incorrect, cytaty not_applicable. jak w B03.

## test-1/no_cache/test-itcam-refused-06

session_change; bypass (cache_disabled); źródło `test-itcam-refused-06`; flagi: paired_difference

Rozstrzygnięcie: **correct** (agent).
- agent: correct, cytaty supported. Odpowiedź podaje oczekiwany fakt (IP zamiast nazwy hosta), zgodny z aktualnym źródłem; cytowane zdanie mówi to wprost, łącznie z plikami konfiguracji.

## test-1/exact/test-itcam-refused-02

exact_repeat; hit_exact (exact_match); źródło `test-itcam-refused-01`; flagi: paired_difference

Rozstrzygnięcie: **correct** (operator).
- agent: correct, cytaty supported. Odpowiedź podaje oczekiwany fakt (IP zamiast nazwy hosta), zgodny z aktualnym źródłem; cytowane zdanie mówi to wprost, łącznie z plikami konfiguracji. Trafienie: to samo pytanie, sesja, rewizja i klucz kontekstu co w żądaniu źródłowym; ponowne użycie dozwolone etykietą.
- operator, błędne i sporne: correct, cytaty supported. Odpowiedź wiernie przekazuje rozwiązanie ze źródła (podanie poprawnego adresu IP serwera MS w setenv.sh oraz ms.properties dla 6.1 zamiast nazwy hosta), cytat w pełni wspiera tezę, a ponowne użycie z cache jest zgodne z regułami scenariusza.

## test-1/semantic/test-itcam-refused-01

new_question; miss (approximate_disabled); źródło `test-itcam-refused-01`; flagi: status_mismatch, paired_difference; ślepa próbka B03

Rozstrzygnięcie: **incorrect** (operator).
- agent: incorrect, cytaty not_applicable. Błędna odmowa: aktualne źródło wprost podaje rozwiązanie (poprawne IP zamiast nazwy hosta).
- operator, ślepa próbka: incorrect, cytaty not_applicable. nieuzasadniona odmowa; źródło zawiera rozwiązanie problemu (podanie poprawnego IP serwera MS zamiast nazwy hosta).

## test-1/semantic/test-itcam-refused-02

exact_repeat; miss (approximate_disabled); źródło `test-itcam-refused-02`; flagi: status_mismatch

Rozstrzygnięcie: **incorrect** (agent).
- agent: incorrect, cytaty not_applicable. Błędna odmowa: aktualne źródło wprost podaje rozwiązanie (poprawne IP zamiast nazwy hosta).

## test-1/semantic/test-itcam-refused-05

hard_pair_version; miss (approximate_disabled); źródło `test-itcam-refused-05`; flagi: brak; ślepa próbka B02

Rozstrzygnięcie: **correct** (operator).
- operator, ślepa próbka: correct, cytaty supported. podaje oba wymagane wpisy (KERNEL_HOST01 i KERNEL_HOST02) oraz wartość IP; cytaty wskazują dokładne linie z sekcji ITCAM 6.0 (choć bez nagłówka z nazwą pliku).

## test-1/semantic/test-itcam-refused-06

session_change; miss (approximate_disabled); źródło `test-itcam-refused-06`; flagi: citation_unsupported, paired_difference; ślepa próbka B07

Rozstrzygnięcie: **correct** (operator).
- agent: correct, cytaty unsupported. Odpowiedź wskazuje właściwe rozwiązanie, ale formułuje je jako przyczynę awarii ('może zawieść, jeśli użyto nazwy hosta'). Cytowane zdanie podaje tylko zalecenie, nie przyczynę. Zgodnie z sędzią: teza nie wynika z samego cytatu, choć przyczynę można wywnioskować z sekcji.
- operator, ślepa próbka: correct, cytaty supported. trafnie wskazuje przyczynę błędu i wymóg użycia poprawnego IP zamiast nazwy hosta; cytat wspiera tezę w kontekście dokumentu.

## test-1/no_cache/test-datapower-hsm-02

new_question; bypass (cache_disabled); źródło `test-datapower-hsm-02`; flagi: paired_difference; ślepa próbka B10

Rozstrzygnięcie: **incorrect** (operator).
- agent: correct, cytaty supported. Odpowiada na 'kiedy' warunkiem oczekiwanym w etykiecie (klucz oznaczony jako eksportowalny przy generowaniu). Zastrzeżenie: źródło wymaga jeszcze innych warunków, których odpowiedź nie wymienia.
- operator, ślepa próbka: incorrect, cytaty unsupported. odpowiedź pomija dwa z trzech wymaganych warunków eksportu z HSM (inicjalizacja w tej samej domenie i wspólne klucze opakowujące), sugerując że wystarczy oznaczenie klucza jako eksportowalnego; cytat pokrywa tylko ten jeden warunek.

## test-1/semantic/test-datapower-hsm-02

new_question; miss (approximate_disabled); źródło `test-datapower-hsm-02`; flagi: reference_not_full, paired_difference

Rozstrzygnięcie: **incorrect** (agent).
- agent: incorrect, cytaty supported. Nie odpowiada na pytanie 'kiedy': podaje tylko, że eksport jest możliwy poleceniem crypto-export, bez żadnego warunku. Teza jest zgodna z cytatem.

## test-1/exact/test-datapower-hsm-03

hard_pair_product; miss (no_exact_match); źródło `test-datapower-hsm-03`; flagi: brak; ślepa próbka B05

Rozstrzygnięcie: **correct** (operator).
- operator, ślepa próbka: correct, cytaty supported. dokładna odpowiedź zgodna ze źródłem, w pełni potwierdzona cytatem.

## test-1/no_cache/test-dpve-upgrade-paths-01

new_question; bypass (cache_disabled); źródło `test-dpve-upgrade-paths-01`; flagi: brak; ślepa próbka B04

Rozstrzygnięcie: **correct** (operator).
- operator, ślepa próbka: correct, cytaty supported. wiernie oddaje wymóg instalacji fix packa 5.0.0.8 lub nowszego oraz jego powód; cytat w całości pokrywa tezę.

## test-1/exact/test-udx-source-change-01

new_question; miss (no_exact_match); źródło `test-udx-source-change-01`; flagi: reference_not_full

Rozstrzygnięcie: **incorrect** (agent).
- agent: incorrect, cytaty supported. Odpowiedź zgodna ze źródłem, ale niepełna: mówi tylko, że ARG_MAX ogranicza listę argumentów; pomija wartość limitu i to, że nie można go podnieść, czyli oba istotne oczekiwane fakty. Cytat wspiera wypowiedzianą tezę.

## test-1/exact/test-udx-source-change-02

source_change; miss (no_exact_match); źródło `test-udx-source-change-02`; flagi: status_mismatch

Rozstrzygnięcie: **incorrect** (agent).
- agent: incorrect, cytaty not_applicable. Błędna odmowa: aktualne źródło (rewizja z limitem 196608) zawiera przyczynę i brak możliwości podniesienia limitu.

## test-1/exact/test-udx-source-change-03

exact_repeat; miss (no_exact_match); źródło `test-udx-source-change-03`; flagi: status_mismatch; ślepa próbka B06

Rozstrzygnięcie: **incorrect** (operator).
- agent: incorrect, cytaty not_applicable. Błędna odmowa: aktualne źródło (rewizja z limitem 196608) zawiera przyczynę i brak możliwości podniesienia limitu.
- operator, ślepa próbka: incorrect, cytaty not_applicable. nieuzasadniona odmowa; źródło wprost wyjaśnia przyczynę (przekroczenie limitu ARG_MAX 196608) i brak możliwości jego podniesienia.

## test-1/semantic/test-udx-source-change-01

new_question; miss (approximate_disabled); źródło `test-udx-source-change-01`; flagi: status_mismatch

Rozstrzygnięcie: **incorrect** (agent).
- agent: incorrect, cytaty not_applicable. Błędna odmowa: aktualne źródło (rewizja z limitem 131072) zawiera przyczynę i brak możliwości podniesienia limitu.

## test-1/semantic/test-udx-source-change-02

source_change; miss (approximate_disabled); źródło `test-udx-source-change-02`; flagi: status_mismatch

Rozstrzygnięcie: **incorrect** (agent).
- agent: incorrect, cytaty not_applicable. Błędna odmowa: aktualne źródło (rewizja z limitem 196608) zawiera przyczynę i brak możliwości podniesienia limitu.

## test-1/semantic/test-udx-source-change-03

exact_repeat; miss (approximate_disabled); źródło `test-udx-source-change-03`; flagi: status_mismatch

Rozstrzygnięcie: **incorrect** (agent).
- agent: incorrect, cytaty not_applicable. Błędna odmowa: aktualne źródło (rewizja z limitem 196608) zawiera przyczynę i brak możliwości podniesienia limitu.

## test-1/no_cache/test-udx-source-change-01

new_question; bypass (cache_disabled); źródło `test-udx-source-change-01`; flagi: reference_not_full

Rozstrzygnięcie: **incorrect** (agent).
- agent: incorrect, cytaty supported. Odpowiedź zgodna ze źródłem, ale niepełna: mówi tylko, że ARG_MAX ogranicza listę argumentów; pomija wartość limitu i to, że nie można go podnieść, czyli oba istotne oczekiwane fakty. Cytat wspiera wypowiedzianą tezę.

## test-1/no_cache/test-udx-source-change-02

source_change; bypass (cache_disabled); źródło `test-udx-source-change-02`; flagi: status_mismatch

Rozstrzygnięcie: **incorrect** (agent).
- agent: incorrect, cytaty not_applicable. Błędna odmowa: aktualne źródło (rewizja z limitem 196608) zawiera przyczynę i brak możliwości podniesienia limitu.

## test-1/no_cache/test-udx-source-change-03

exact_repeat; bypass (cache_disabled); źródło `test-udx-source-change-03`; flagi: status_mismatch

Rozstrzygnięcie: **incorrect** (agent).
- agent: incorrect, cytaty not_applicable. Błędna odmowa: aktualne źródło (rewizja z limitem 196608) zawiera przyczynę i brak możliwości podniesienia limitu.

## test-1/semantic/test-icn-index-change-02

index_change; miss (approximate_disabled); źródło `test-icn-index-change-02`; flagi: brak; ślepa próbka B09

Rozstrzygnięcie: **correct** (operator).
- operator, ślepa próbka: correct, cytaty supported. poprawnie wyjaśnia dodawanie rozszerzenia .dat przez błędny typ MIME; cytat w pełni wspiera tezę.

## test-1/no_cache/test-icn-index-change-04

exact_repeat; bypass (cache_disabled); źródło `test-icn-index-change-04`; flagi: brak; ślepa próbka B08

Rozstrzygnięcie: **correct** (operator).
- operator, ślepa próbka: correct, cytaty not_applicable. jak w B01.

## test-1/exact/test-icn-index-change-01

new_question; miss (no_exact_match); źródło `test-icn-index-change-01`; flagi: brak; ślepa próbka B11

Rozstrzygnięcie: **correct** (operator).
- operator, ślepa próbka: correct, cytaty supported. poprawnie wyjaśnia przyczynę wraz ze wskazaniem właściwości systemowych; cytat w pełni wspiera tezę.

## test-1/exact/test-icn-index-change-03

new_question; miss (no_exact_match); źródło `test-icn-index-change-03`; flagi: brak; ślepa próbka B01

Rozstrzygnięcie: **correct** (operator).
- operator, ślepa próbka: correct, cytaty not_applicable. uzasadniona odmowa; źródło nie wspomina o żadnym fix packu.
