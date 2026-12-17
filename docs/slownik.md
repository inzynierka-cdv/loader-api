# Słownik pojęć: ingest i loader

Trzy rodzaje słów: **biznesowe** (dotacje), **nasze** (jak nazwaliśmy rzeczy w kodzie) i **techniczne** (wzorce data engineeringu).

## Cała droga w skrócie

1. **ingest** pobiera surowe pliki z internetu i odkłada je w buckecie (`landing/`). Nie interpretuje treści.
2. **loader** czyta te pliki i robi z nich dane: `bronze` → `silver` → `gold`.
3. **backend-api** pyta loadera o oferty (`GET /offers`) i dopasowuje je do firmy.

## Kto organizuje nabór i skąd Grantoo bierze dokumenty?

Przy każdym naborze warto rozdzielić trzy pytania.

| Pytanie | Przykład | Co zapisujemy |
|---|---|---|
| Z jakiego programu i działania pochodzi wsparcie? | FENG → priorytet 01 → działanie 01.01 Ścieżka SMART | program i działanie |
| Kto prowadzi tę rundę? | NCBR, nabór dla konsorcjów `FENG.01.01-IP.01-004/26` | instytucję i oficjalny numer naboru |
| Gdzie znaleźliśmy informacje? | Portal Funduszy Europejskich → artykuł NCBR na gov.pl → załączniki | źródło, adresy i wersje pobranych plików |

**Finansowanie i programy.** UE oznacza Unię Europejską. W tym przykładzie wsparcie z funduszy UE trafia do firm przez program krajowy. Komisja Europejska (KE) prowadzi też nabory bezpośrednio na poziomie unijnym, np. w programie Horyzont Europa. W Grantoo takie ogłoszenia mogą przyjść przez źródło `sedia`.

| Skrót programu | Pełna nazwa |
|---|---|
| FENG | Fundusze Europejskie dla Nowoczesnej Gospodarki |
| FEPW | Fundusze Europejskie dla Polski Wschodniej |
| FERS | Fundusze Europejskie dla Rozwoju Społecznego |
| FEnIKS (kod FENX) | Fundusze Europejskie na Infrastrukturę, Klimat, Środowisko |
| FERC | Fundusze Europejskie na Rozwój Cyfrowy |

Są też programy regionalne. Np. FEDS to Fundusze Europejskie dla Dolnego Śląska. Zobacz [wykaz programów i naborów](https://funduszeeuropejskie.gov.pl/nabory-wnioskow/).

**Instytucje.** W FENG Ministerstwo Funduszy i Polityki Regionalnej (MFiPR) zarządza programem. Instytucje pośredniczące (IP) odpowiadają za powierzone im zadania, w tym prowadzenie naborów. Należą do nich m.in. Polska Agencja Rozwoju Przedsiębiorczości (PARP), Narodowe Centrum Badań i Rozwoju (NCBR) i Bank Gospodarstwa Krajowego (BGK). Jedna instytucja może obsługiwać kilka programów, a jedno działanie może mieć rundy obsługiwane przez różne instytucje. Zobacz [opis struktury FENG](https://www.parp.gov.pl/storage/publications/pdf/Raport-koncowy_FENG_dokumenty_strategiczne-06_10_2025.pdf#page=173).

**Wnioskodawca** składa wniosek. Po przyznaniu wsparcia staje się beneficjentem. Czasem beneficjent jest operatorem, który następnie udziela wsparcia firmom. Wtedy firma może być odbiorcą końcowym, choć sama nie składa wniosku w naborze operatora.

**Źródła techniczne.** `feng` w konfiguracji ingesta oznacza konkretny kanał pobierania harmonogramów. Wpis z programu FENG może też przyjść z `portal` lub `xlsx`. Podobnie `gov.pl` to serwis wielu instytucji. Parser `govpl` może przeczytać artykuł NCBR pobrany jako `call_page`. Nie trzeba do tego uruchamiać źródła `govpl`.

### Dwa znaczenia harmonogramu

- **Harmonogram naborów** publikuje instytucja. Mówi firmie, kiedy ruszą konkursy.
- **Harmonogram pobierania** ustalamy my. Mówi serwerowi, kiedy uruchomić ingest lub loader. Konfiguracja jest w `deploy/ingest/crontab` i `infra/main.tf`. Samo istnienie pliku z adresami niczego nie uruchamia.

### Przykład z dokumentami SMART

1. Ingest pobiera listę naborów. Po przetworzeniu listy loader podczas `refresh_marts` publikuje w GCS `control/call_page_targets.json`.
2. Ingest uruchomiony dla `call_page` pobiera wskazane strony HTML. Na zapisanej stronie SMART portal podaje ten sam adres instytucji w kilku sekcjach.
3. Kolejny `refresh_marts` dodaje [artykuł NCBR](https://www.gov.pl/web/ncbr/feng0101-ip01-00426-sciezka-smart-projekty-realizowane-w-konsorcjach) do tej samej listy tylko raz. Dopiero kolejny przebieg `call_page` pobierze artykuł.
4. Gdy numer na obu stronach jest zgodny, loader może uzupełnić brakujące role dokumentów. Po `refresh_marts` bezpośrednie adresy regulaminu i kryteriów trafiają do `control/call_document_targets.json`.
5. Ingest uruchomiony dla `call_document` pobiera pliki. Loader czyta PDF lub DOCX i przypisuje tekst do pierwotnego naboru. Dokumenty są dostępne dla ekstrakcji i po odświeżeniu dla aplikacji.

Obie listy mają format `{"urls": [...]}`. To aktualny zestaw adresów. Wzór wniosku i instrukcja mogą być widoczne na stronie instytucji, ale pobieranie ich treści wymaga osobnego rozszerzenia.

## Słowa, które najłatwiej pomylić

| Słowo | Znaczenie |
|---|---|
| **call** a **offer** | `silver.call` to **wpis**: jeden nabór widziany w jednym źródle. `silver.offer` to **nabór** właściwy, sklejony z wpisów. Nabór z portalu i z harmonogramu FENG to dwa `call` i jedna `offer`. |
| **call_number** a **call_code** | `call_number` to nasz techniczny klucz wpisu. `call_code` to oficjalny numer naboru, np. `FENG.01.01-IP.01-004/26`. |
| **source** | Nazwa źródła, np. `portal`. Łączy ingest z loaderem. Nie zawsze jest to osobny serwis: `call_page` to strony z wielu serwisów. |
| **contract** | Ingest: skąd i jak pobrać. Loader: jak zamienić plik na tabele. To dwa różne pliki YAML o tej samej nazwie. |
| **criteria** a **criterion** | Dokument `criteria` to kryteria wyboru projektów (jak oceniają wniosek). `silver.criterion` to nasz warunek do dopasowania firmy (np. wielkość, region). |
| **document** | (1) `silver.call_document`: regulamin lub kryteria, używane dziś. (2) `silver.document`, `silver.document_version`: starsze tabele, zapisuje do nich tylko źródło `parp_calls`. (3) `confidence = 'document'`: fakt zacytowany z regulaminu lub kryteriów. |
| **programme** a **program** | `silver.programme` to słownik kodów programów. `silver.call.program` to nazwa przepisana ze źródła. |
| **mart_offer** a **mart_offers** | Dwa osobne widoki. Opisany w `CLAUDE.md` i rozwijany jest `mart_offer`; `mart_offers` to wcześniejsza, prostsza wersja. |

## Pojęcia biznesowe

| Pojęcie | Znaczenie | W kodzie |
|---|---|---|
| Program | Duża pula pieniędzy na lata, np. FENG | `silver.programme` |
| Priorytet | Część programu: grupa działań | brak |
| Działanie | Konkretny rodzaj wsparcia w programie, np. FENG 1.1 Ścieżka SMART. Z jednego działania bywa wiele naborów | kolumna `measure`, funkcja `silver.action_code()` |
| Nabór | Okres, w którym można złożyć wniosek, z własnymi zasadami | `silver.offer`, `gold.mart_offer` |
| Wnioskodawca / beneficjent | Kto może dostać wsparcie | `beneficiaries`, `silver.beneficiary_type` |
| Instytucja | Kto prowadzi nabór, np. PARP, NCBR | `institution_name` |
| SZOP | Szczegółowy opis działań programu | brak |
| Harmonogram | Plan przyszłych naborów | źródła `feng`, `govpl` |
| Regulamin | Zasady jednego naboru | rola `regulation` |
| Kryteria wyboru | Za co wniosek jest oceniany | rola `criteria` |
| Wzór wniosku / umowy | Formularz do wypełnienia / umowa do podpisania | sekcje `application_form`, `agreement` (zapisany tylko link) |
| Tryb naboru | Konkurencyjny, niekonkurencyjny, ciągły | `selection_mode` |
| Intensywność pomocy | Jaki procent kosztów pokrywa dotacja | `aid_intensity_min`, `aid_intensity_max` |
| Wkład własny | Część kosztów po stronie firmy | kryterium `OWN_CONTRIBUTION` |
| PKD | Kod rodzaju działalności firmy | `silver.call_pkd` |
| KIS | Krajowe Inteligentne Specjalizacje: preferowane dziedziny | `silver.specialisation` |
| TERYT / NUTS | Kody miejsc: polskie / unijne | `silver.teryt_unit`, `silver.nuts_unit` |

## Ingest: pobieranie

| Pojęcie | Znaczenie |
|---|---|
| **connector** | Kod, który umie pobierać z jednego rodzaju źródła |
| **pull / push** | My pobieramy / ktoś wysyła do nas (webhook) |
| **run** | Jedno uruchomienie pobierania jednego źródła |
| **artifact** | Jeden pobrany plik razem z metadanymi |
| **dataset** | Podgrupa plików w źródle, np. `feng_paih` |
| **sink** | Miejsce zapisu: bucket, dysk albo HTTP |
| **landing** | Folder w buckecie na surowe pliki. Niczego w nim nie zmieniamy |
| **quarantine** | Folder na pliki, których nie da się użyć, z opisem powodu |
| **watermark** | Zapisany moment ostatniego udanego pobrania |
| **cursor** | Szczegóły obok watermarka, np. kiedy pobrano dany URL |
| **conditional GET** | Pytanie do serwera „zmieniło się od ostatnio?”. Jeśli nie, pliku nie pobieramy |
| **dedupe** | Pomijanie pliku o identycznej treści |
| **facet** | Jedna wartość filtra na portalu. Pytamy osobno o każdy typ beneficjenta i tak dowiadujemy się, dla kogo jest nabór |
| **targets** | Lista adresów, które loader zleca ingestowi (`control/*.json`). Tak trafiają do nas strony i dokumenty naborów |

Wynik pliku: `landed` (zapisany), `landed_copy` (ta sama treść z innego adresu), `skipped_duplicate` (już był), `failed` (błąd) albo kwarantanna.

## Loader: przetwarzanie

| Pojęcie | Znaczenie |
|---|---|
| **bronze** | Dane tak, jak je odczytał parser, bez poprawek |
| **silver** | Dane oczyszczone, z typami i kluczami |
| **gold / mart** | Gotowe widoki dla aplikacji, odświeżane komendą `refresh_marts` |
| **ops** | Dane o samym potoku: pliki, uruchomienia, problemy |
| **parser** | Zamienia plik (HTML, XLSX, PDF) na rekordy |
| **site reader** | Parser pod szablon jednego serwisu (`funduszeunijne`, `govpl`) |
| **handler** | Obsługuje komunikat: nowy plik albo komendę. Jak Job w Laravelu |
| **subscriber** | Nasłuchuje komunikatów z Pub/Sub. Jak `queue:work` |
| **ack / nack** | „Zrobione” / „nie udało się, przyślij ponownie” |
| **load mode** | Sposób zapisu do tabeli (niżej) |
| **offer resolution** | Sklejanie wpisów w jeden nabór |
| **offer alias** | Stare id naboru, które po sklejeniu prowadzi do nowego |
| **replay** | Przebudowa `silver` z już wczytanych danych, bez pobierania |
| **coverage** | Ile naborów ma dany fakt |
| **parser drift** | Strona zmieniła wygląd i czytnik nie znajduje pól |
| **corrections** | Ręczne poprawki faktów z pliku CSV |

**Tryby zapisu:**
- `upsert`: dodaj albo zaktualizuj (jak `updateOrCreate`).
- `insert_if_new`: dodaj tylko, gdy nie istnieje (jak `firstOrCreate`).
- `snapshot_scoped`: plik to cała lista, więc czego w nim nie ma, przestaje być aktywne.
- `scd2`: nie nadpisuj, tylko zamknij starą wersję (`valid_to`) i dodaj nową.

**Status pliku w `ops.files`:** `RECEIVED` (przyjęty) → `CORE_MERGED` (w `silver`) → `PUBLISHED` (w `gold`). Boczne: `SKIPPED_DUPLICATE`, `QUARANTINED`, `FAILED`.

## Fakty i pewność

**Fakt** to jedna informacja o naborze, np. „tylko małe firmy”. Przy każdym pamiętamy, skąd pochodzi.

| `confidence` | Skąd fakt, od najpewniejszego |
|---|---|
| `source_filter` | z filtra w źródle |
| `column` | z konkretnego pola źródła |
| `document` | zacytowany przez model z regulaminu lub kryteriów |
| `llm` | odczytany przez model ze strony lub opisu |
| `inferred` | zgadnięty przez model |
| `heuristic` | z wyrażenia regularnego |

- **strictness**: `hard` (twardy) może wykluczyć firmę, `soft` (miękki) tylko wpływa na ocenę.
- **extraction**: odczyt faktów z tekstu przez model.
- **evidence**: cytat, który potwierdza fakt.
- **eligibility** (backend): czy firma może się ubiegać: `ELIGIBLE`, `MAYBE`, `NOT_ELIGIBLE`.
- **score** (backend): jak dobrze nabór pasuje do firmy, 0–100.

## Przedrostki w bazie

- `v_…`: widok liczony na bieżąco, np. `silver.v_call_page`.
- `mart_…`: widok zmaterializowany, czyli zapisany wynik.
- `ops.v_…`: zwykle lista rzeczy do sprawdzenia przez człowieka.
- `_file_id`, `_row_hash`: kolumny techniczne: z którego pliku jest wiersz i czy jego treść się zmieniła.

## Ustalone, jeszcze nie w kodzie

- **Komplet**: informacje wystarczające, żeby dopasować nabór do firmy i napisać wygrywający wniosek.
- **Braki**: czego naborowi brakuje do kompletu.
- **Pełna historia zmian**: każda zmiana naboru i jego dokumentów zostaje zapisana.
