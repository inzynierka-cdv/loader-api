# Plan: naprawa pobierania, parsery i mniej tokenów w LLM

Dla nowej sesji. Kontekst: `docs/synteza-zrodla-i-model.md` i `docs/slownik.md` (gałąź `docs/domain-synthesis`). Stan na 17.12.2026. Repozytoria leżą obok siebie: `loader-api`, `ingest-module`, `deploy`, `infra`.

**Zmiana w kodzie, jeszcze bez wdrożenia.** Migracja 025 obsługuje jeden krok z portalu FE na stronę instytucji na gov.pl. [Przykład SMART i słownik instytucji](slownik.md#kto-organizuje-nabór-i-skąd-grantoo-bierze-dokumenty). A1–A3 są w kodzie. Do potwierdzenia pozostał przebieg na produkcji.

## Odpowiedzi na pytania

**Gdzie są parsery?** W `loader-api/app/core/parsers/`:
- `tabular.py`: XLSX i CSV; `markup.py`: HTML; `office.py`: PDF i DOCX; `documents.py`: JSON i JSONL
- `sites/funduszeunijne.py`, `sites/govpl.py`: czytniki stron konkretnych serwisów
- `__init__.py`: słownik `PARSERS`, czyli format → parser

**Czy kontrakt definiuje źródło?** Nie, piszemy go my, po jednym na źródło (`contracts/<źródło>.yaml`). Nazwa folderu w buckecie wskazuje, którego użyć. Gdy źródło zmieni układ, poprawiamy kontrakt.

**Jak dane trafiają do modelu?** Kontrakt mapuje je pole po polu:
- `map`: skąd wziąć wartość, np. `title: "@.title"`
- `clean`: jak ją oczyścić, np. tekst na datę
- `derive` i `key`: jak zbudować klucz wpisu
- `table`: do której tabeli silver zapisać

Potem `app/core/offer_resolution.py` łączy wpisy w nabory, a `sql/marts/mart_offer.sql` wybiera najlepsze wartości.

## Co trafia do LLM-a w domyślnej v6

Policzone na 42 zamrożonych wejściach z `tests/eval/gold_calls.inputs.jsonl` (1,15 mln znaków). To próbka, a udziały są w znakach, nie w tokenach.
- **85% to regulaminy i kryteria**, 12% strony naborów, 3% dane z list.
- Dokumenty ma 17 z 42 naborów i to one kosztują.
- Model zawsze dostaje pytanie o 26 pól, także o te, które już znamy.
- Wejście powstaje dla każdego otwartego wpisu, także gdy nabór nie jest dla firm. W 13 z 15 naborów z portalu sekcja „Kto może składać wnioski?” nie wspomina o firmach (prosty regex). Te 13 to około 55% znaków całej próbki.
- Skracanie działa słabo: po nim 95% tekstu dokumentów nadal leży przy słowach kluczowych. Same słowa mocne (`STRONG`) z jedną linią wokół dają 23%.
- Skala kosztu: README podaje około 3,6 mln tokenów i 5 USD za pierwszy pełny przebieg. Większą stawką od ceny jest więc jakość.

**Już znamy bez modelu:** numer, terminy, status, program, tryb, a zwykle także region, typ beneficjenta i budżet.

**Da się przenieść do reguł** (najpierw zmierzyć trafność):
- wskazany z góry wnioskodawca: z trybu niekonkurencyjnego
- podstawa pomocy: „de minimis” i „651/2014” są w 9 z 17 naborów z dokumentami
- poziom dofinansowania: procent blisko słowa „dofinansowanie” jest w 8 z 17
- zamknięte lata obrotowe (6 z 17), kody PKD, KIS i TRL (rzadkie, ale mają stały zapis)

**Zostaje dla modelu:** rodzaje kosztów, profil działalności, warunki opisane zdaniami, wyjątki.

## Część A. Pobieranie (najpierw)

**A1–A3 w kodzie, bez wdrożenia.** Cron wywołuje `POST /pull?source=...&trigger=schedule`. Suma kontrolna pliku w etykiecie Compose wymusza odtworzenie kontenera cron po zmianie. W infra nazwa zadania i treść komendy są oddzielne. Pierwszy cykl UTC powtarza się co 6 h.

| UTC | Co się dzieje |
|---|---|
| 00:00, 00:20, 00:40 | Ingest pobiera kolejno xlsx, portal i feng |
| 00:55 | Loader odświeża marty i publikuje listy adresów |
| 01:10 i 01:55 | Ingest pobiera strony, loader aktualizuje listę o artykuły gov.pl |
| 02:10 i 02:55 | Ponowne pobranie stron z nowej listy i publikacja adresów dokumentów |
| 03:10 i 04:15 | Pobranie regulaminów i kryteriów, następnie odświeżenie martów |
| 04:35 i 05:45 | Ekstrakcja i publikacja faktów |

Brak pliku z adresami zachowuje stan pobierania. Błędna struktura zgłasza błąd. Jawna pusta lista czyści kursor. Gdy obowiązuje limit, kolejne przebiegi przesuwają się po liście. Ingest pobiera wyłącznie arkusze z [nowego indeksu MFiPR](https://funduszeeuropejskie.gov.pl/aktualne-nabory/). Ostrzega przy mniej niż trzech arkuszach lub innym formacie arkusza albo archiwum.

**Sprawdzenie po wdrożeniu.** Najpierw migracje 025–026 i obie aplikacje, następnie uzgodnione harmonogramy infra i deploy. Na VM loadera EXTRACT_ENABLED jest włączone, więc nowe dane mogą uruchomić płatne wywołania już w v6. Przez dobę porównać przebiegi schedule i partial w /runs, czasy przetwarzania plików, ops.runs.details.targets oraz ops.v_missing_call_documents. Potwierdzić przyrost stron i dokumentów. Godziny są robocze. Zegar nie sprawdza zakończenia poprzedniego etapu, więc przy opóźnieniu ingest może użyć poprzedniej listy. Wget czeka 3300 s na wewnętrzne wywołanie, blokada źródła wygasa po 3600 s.

## Część B. Parsery

**B1. Stały klucz wpisu w `xlsx` i `feng`.** Klucz zawiera dziś datę rozpoczęcia, więc przesunięty termin tworzy nowy wpis, a stary zostaje.
- Wybrać klucz bez daty, który nadal rozróżnia dwie rundy tego samego działania.
- Migracja musi zachować `offer_id` i historię.

**B2. Pomiar.** Świeża próbka stron portalu, regulaminów, kryteriów i arkuszy: ile pól i dokumentów parser znajduje, a ile jest naprawdę.

**B3 w kodzie.** Parser ostrzega o niepustym arkuszu bez znanego nagłówka. W kolumnie link czyta też hiperłącza XLSX. Zachowuje ukrytą wartość w `_link_target`. Pojedynczy adres może zastąpić etykietę typu data, która zostaje w `_link_label`. Adres powtórzony na arkuszu, jak Innostart w K11 i K12, sam nie identyfikuje rundy. Testy obejmują oryginalne pliki regionalne i PAIH.

**B4. Strony portalu.** Rozszerzyć `ops.v_parser_drift` o terminy i sekcje dokumentów, zgłaszać nieznane nagłówki, czytać jednoznaczne procenty i kwoty.

**B5. Dokumenty.** Sprawdzić, czy wybierany jest właściwy regulamin i kryteria. Policzyć skany i tabele w PDF, zanim zdecydujemy o OCR.

**B6. Testy** na prawdziwych plikach i ponowny pomiar.

## Część C. Mniej tokenów i halucynacji

### Stan implementacji

- C1 ma obsługę częściowej oceny. W YAML `null` oznacza pole niesprawdzone, `absent` oznacza potwierdzony brak, a wartość lub lista oznacza potwierdzony fakt. Ocena omija puste rekordy. Raport dokumentów obejmuje tylko nabory z dokumentem. Robocze minimum to 5 różnych naborów z dodatnią etykietą oraz 5 z predykcją dla każdego sprawdzanego pola, precyzja i czułość po 95%. To próg wstępny. Brakuje etykiet i pomiaru błędnych wykluczeń na parach firma–nabór.
- Wspólny walidator wychwytuje wybrane przeczenia dotyczące lat obrotowych i pomocy de minimis, również gdy cytat pomija początek zdania. Dotychczasowy cache v6 pozostaje bez zmian.
- C2–C6 mają opcjonalny wariant v7. Domyślne `EXTRACT_COMPACT=false` zostawia v6. Nowy tryb ogranicza pomijanie do jednoznacznego zapisu o samorządach w dokumentach, bez przesłanek udziału firm i operatorów. Pomija jedynie zapytanie do modelu. Nabór pozostaje w aplikacji.
- Reguły obejmują proste zapisy o minimalnym wieku firmy, zamkniętych latach obrotowych, maksymalnym dofinansowaniu procentowym i minimalnym wkładzie własnym. Sprawdzają pełny dokument przed skróceniem. Przy kilku wzmiankach zostawiają pole modelowi. Kolejne reguły wymagają pomiaru.
- W v7 limity wynoszą 12 tys. znaków na regulamin i 6 tys. na dokument kryteriów. Wybór fragmentów wykorzystuje podział na akapity i wagę wyrażeń. Powtórzone bloki odpadają. To nadal heurystyka, która może zgubić warunek.
- Migracja 026 dodaje zakres pytania i skrót źródła. Dla tej samej wersji i modelu można wykorzystać udany wynik z innego wpisu, jeśli źródła, zakres i tekst są identyczne. Przed zapisem kod scala aktualne fakty z reguł i odpowiedzi. Pole spoza pytania ma dowód w regułach, odrzucone trafia do rejected, a pole objęte pytaniem bez odpowiedzi i odrzucenia oznacza brak dowodu. Nie przenosimy faktów z innych wersji dokumentu do nowej udanej odpowiedzi. Po awarii modelu nadal zostają ostatnie udane fakty.
- `python -m scripts.eval_extraction preview tests/eval/gold_calls.yaml` działa bez modelu. Na 42 zapisanych wejściach v6 było 1 149 219 znaków, po skróceniu 412 684, po wykorzystaniu dwóch powtórzeń 412 246 (64,1% mniej). Filtr nie pominął żadnego naboru. Reguła potwierdziła jedno pole wkładu własnego. Próbka nie zawiera pełnych wersji dokumentów sprzed v6. Wynik nie mierzy tokenów ani jakości. Nowy eksport zachowuje także pełny tekst.

### Pozostałe prace i założenia

**C1. Uzupełnić etykiety** w `tests/eval/gold_calls.yaml`, co najmniej dla 17 naborów z dokumentami. Dziś są puste, więc nie da się sprawdzić, czy zmiana nie psuje wyników.

- Oddzielić pola niesprawdzone od potwierdzonego braku informacji. Dodać przypadki FENG i FEPW oraz pełne źródła sprzed skracania. W przeciwnym razie nie zmierzymy tego, co odrzuciła już v6.
- Brak predykcji lub za mała próba mają dawać wynik „brak danych do oceny”. Przed włączeniem twardych wykluczeń sprawdzić precyzję, czułość i błędne wykluczenia na parach firma–nabór, także dla wieku firmy, lat obrotowych i podstaw pomocy.

**C2. Bramka przed modelem.** Nie wysyłać naborów na pewno nie dla firm. Przy wątpliwości wysyłać, bo operator może przekazywać wsparcie firmom.

**C3. Reguły przed modelem.** Wartości z listy wyżej wyciąga kod, z cytatem i własnym poziomem pewności.

**C4. Pytać tylko o brakujące pola.** Schemat odpowiedzi zależny od tego, co już wiemy.

- Zapisać zbiór pól objętych zapytaniem i uwzględnić go w kluczu cache. Przy tym samym materiale źródłowym zachować wcześniej potwierdzone pola spoza zapytania. Po zmianie dokumentu ponownie sprawdzić fakty oparte na poprzedniej wersji.
- Odróżnić brak pytania, brak dowodu, odrzuconą odpowiedź i potwierdzoną zmianę. Obecne `apply_facts` zastępuje cały zestaw faktów modelu dla wpisu. Przed zapisem trzeba złożyć pełny aktualny zestaw albo zmienić zapis na aktualizację wskazanych pól. Test regresji powinien sprawdzić, że pytanie o koszty nie usuwa potwierdzonego wieku firmy.

**C5. Krótsze wejście.** Wybierać całe paragrafy regulaminu pod brakujące pola, zamiast okien wokół słów. Usunąć wiersze powtarzane między dokumentami (19% znaków dokumentów).

**C6. Nie płacić dwa razy.** Ten sam tekst pod innym wpisem ma użyć gotowej odpowiedzi; w próbce były 2 takie przypadki.

**Zasady części C:**
- Istniejąca kontrola cytatów zostaje.
- Zmiana promptu, schematu lub tekstu oznacza płatną ekstrakcję od nowa, więc C2–C6 wdrażamy razem, z jednym podbiciem `PROMPT_VERSION`.
- Cel do potwierdzenia: co najmniej 60% mniej tokenów wejścia bez spadku trafności na etykietach.

## Kolejność
Zweryfikować A na działającym środowisku. Przeanalizować B1 na kilku wersjach arkuszy, bo samo usunięcie daty łączy osobne rundy. Zebrać pełny korpus i etykiety, porównać v6 z v7, uzupełnić B4–B6 i reguły. Dopiero po pomiarze zdecydować o włączeniu v7.

## Do decyzji
- Czy nabory nie dla firm pomijamy tylko w LLM, czy ukrywamy też w aplikacji? Rekomendacja: tylko w LLM.
- Kto wypełnia etykiety w C1? Rekomendacja: człowiek; model nie powinien tworzyć wzorca, którym go oceniamy.

## Zasady pracy
- Push na `main` uruchamia wdrożenie: pracować na gałęziach, push i PR tylko na prośbę.
- Nie edytować zastosowanych migracji, tylko dodawać nowe.
- Nie obchodzić blokad stron (PARP) i respektować `robots.txt`.
