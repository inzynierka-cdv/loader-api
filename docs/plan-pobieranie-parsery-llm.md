# Plan: naprawa pobierania, parsery i mniej tokenów w LLM

Dla nowej sesji. Kontekst: `docs/synteza-zrodla-i-model.md` i `docs/slownik.md` (gałąź `docs/domain-synthesis`). Stan na 17.12.2026; nic z tego planu nie jest jeszcze zrobione. Repozytoria leżą obok siebie: `loader-api`, `ingest-module`, `deploy`, `infra`.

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

## Co dziś trafia do LLM-a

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

**A1. Naprawić crontab: prawdopodobnie nic nie pobiera się dziś samo.**
- `deploy/ingest/crontab` woła `POST /pull/xlsx`. Ten adres zniknął z ingestu 1.12 (commit `ef7be12`, scalenie `bb8794a`), więc zwróci 404. Wybór źródła wrócił 16.12 jako `POST /pull?source=xlsx`.
- Najpierw sprawdzić na produkcji `GET /runs` w ingeście: czy po 1.12 są przebiegi `schedule`.
- Zmienić trzy wywołania na `/pull?source=<nazwa>&trigger=schedule`.
- Po wdrożeniu zrestartować kontener na `vm-ingest`: `sudo docker restart ingest-cron-1`. Crontab jest montowany jako pojedynczy plik, więc po `git pull` kontener nadal widzi stary. Docelowo `deploy.sh` powinien sam odtwarzać ten kontener.

**A2. Dodać `call_page` i `call_document`.** Kolejność w cyklu 6-godzinnym:
- listy → `refresh_marts` → strony → `refresh_marts` → dokumenty → `refresh_marts` → `extract_calls` → `refresh_marts`
- Godziny ustalić po zmierzeniu czasu przebiegów: `wget` czeka 900 s, a 600 dokumentów co najmniej po 1 s może trwać dłużej.
- Gdy brakuje listy adresów od loadera, ingest kończy przebieg sukcesem i zapisuje pusty kursor, więc następny pobierze wszystko od nowa. Kursor ma wtedy zostać bez zmian.
- `infra/main.tf`: mapa `loader_commands` pozwala na jeden harmonogram na komendę, więc trzeba oddzielić nazwę zadania od komendy.

**A3. Nowy adres `xlsx`** w `ingest-module/contracts/xlsx.yaml`: `https://funduszeeuropejskie.gov.pl/aktualne-nabory/`.
- Sprawdzić, czy connector znajduje tam linki do `.xlsx`.
- `save_index_html: false`, bo loader oczekuje w tym źródle tylko arkuszy.
- Ostrzeżenie, gdy plików jest mniej niż zwykle lub pojawia się inny format.

**Gotowe, gdy:** przez dobę bez ręcznych działań w `/runs` są przebiegi pięciu źródeł, a w gold przybywa stron i dokumentów.

## Część B. Parsery

**B1. Stały klucz wpisu w `xlsx` i `feng`.** Klucz zawiera dziś datę rozpoczęcia, więc przesunięty termin tworzy nowy wpis, a stary zostaje.
- Wybrać klucz bez daty, który nadal rozróżnia dwie rundy tego samego działania.
- Migracja musi zachować `offer_id` i historię.

**B2. Pomiar.** Świeża próbka stron portalu, regulaminów, kryteriów i arkuszy: ile pól i dokumentów parser znajduje, a ile jest naprawdę.

**B3. Arkusze.** Zgłaszać arkusze z nieznanym nagłówkiem (dziś pomijane po cichu). Sprawdzić, czy tracimy linki ukryte pod tekstem komórki.

**B4. Strony portalu.** Rozszerzyć `ops.v_parser_drift` o terminy i sekcje dokumentów, zgłaszać nieznane nagłówki, czytać jednoznaczne procenty i kwoty.

**B5. Dokumenty.** Sprawdzić, czy wybierany jest właściwy regulamin i kryteria. Policzyć skany i tabele w PDF, zanim zdecydujemy o OCR.

**B6. Testy** na prawdziwych plikach i ponowny pomiar.

## Część C. Mniej tokenów i halucynacji

**C1. Uzupełnić etykiety** w `tests/eval/gold_calls.yaml`, co najmniej dla 17 naborów z dokumentami. Dziś są puste, więc nie da się sprawdzić, czy zmiana nie psuje wyników.

**C2. Bramka przed modelem.** Nie wysyłać naborów na pewno nie dla firm. Przy wątpliwości wysyłać, bo operator może przekazywać wsparcie firmom.

**C3. Reguły przed modelem.** Wartości z listy wyżej wyciąga kod, z cytatem i własnym poziomem pewności.

**C4. Pytać tylko o brakujące pola.** Schemat odpowiedzi zależny od tego, co już wiemy.

**C5. Krótsze wejście.** Wybierać całe paragrafy regulaminu pod brakujące pola, zamiast okien wokół słów. Usunąć wiersze powtarzane między dokumentami (19% znaków dokumentów).

**C6. Nie płacić dwa razy.** Ten sam tekst pod innym wpisem ma użyć gotowej odpowiedzi; w próbce były 2 takie przypadki.

**Zasady części C:**
- Istniejąca kontrola cytatów zostaje.
- Zmiana promptu, schematu lub tekstu oznacza płatną ekstrakcję od nowa, więc C2–C6 wdrażamy razem, z jednym podbiciem `PROMPT_VERSION`.
- Cel do potwierdzenia: co najmniej 60% mniej tokenów wejścia bez spadku trafności na etykietach.

## Kolejność
A1 → A2 i A3 → B1 → B2 i C1 → B3–B6 → C2–C6. Nazwy, kompletność, historia, ZIP-y, SZOP i dziennik zdarzeń później, jak w syntezie.

## Do decyzji
- Czy nabory nie dla firm pomijamy tylko w LLM, czy ukrywamy też w aplikacji? Rekomendacja: tylko w LLM.
- Kto wypełnia etykiety w C1? Rekomendacja: człowiek; model nie powinien tworzyć wzorca, którym go oceniamy.
- Kto pisze kod: Ty z prowadzeniem czy asystent? `CLAUDE.md` domyślnie każe naprowadzać.

## Zasady pracy
- Push na `main` uruchamia wdrożenie: pracować na gałęziach, push i PR tylko na prośbę.
- Nie edytować zastosowanych migracji, tylko dodawać nowe.
- Nie obchodzić blokad stron (PARP) i respektować `robots.txt`.
