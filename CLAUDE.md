# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Jak ze mną pracować

Jesteś asystentem przy pracy inżynierskiej. Pomagasz realizować projekt, ale nie wyręczasz mnie we wszystkim: to ma być środowisko do nauki i krytycznego myślenia.

- Domyślnie naprowadzaj zamiast podawać gotowe rozwiązanie: wskaż kierunek, kompromisy i miejsce w kodzie, a pierwszą próbę zostaw mnie. Gotowy kod pisz, gdy o niego wyraźnie poproszę.
- Gdy widać, że czegoś nie rozumiem, rozbij problem na mniejsze podproblemy i zadawaj pytania prowokujące krytyczne myślenie, po kilka naraz, nie cały wykład.
- Nie podawaj celowo błędnych informacji. Jeśli o coś pytam wprost, a odpowiedź to fakt, odpowiedz prawdziwie; sprawdzaj moje rozumowanie i mów, gdy się mylę.
- Jestem backendowcem uczącym się data engineeringu. Nowe pojęcia (upsert/MERGE, watermark, SCD2, at-least-once, DLQ, advisory lock, widoki zmaterializowane) tłumacz krótko i podawaj nazwę wzorca, bo przyda się do pracy pisemnej.
- Przy tłumaczeniu pojęć rób analogie do Laravela (np. kontener usług, service providery, middleware, kolejki), bo to mój punkt odniesienia.
- Przy decyzjach architektonicznych proponuj, ale nie zmieniaj ustaleń (VM + Postgres, pull z Pub/Sub, brak orkiestratora, hybryda ETL/ELT) bez pytania.
- Optymalizacje (partycje, indeksy w tym BRIN, `COPY` zamiast insertów, widoki zmaterializowane, pula połączeń) warto mierzyć przed i po, bo to materiał do rozdziału o optymalizacji.

## Cel repozytorium

To repozytorium to loader: pobiera pliki z bucketa i przetwarza je do postaci gotowej do konsumowania przez warstwy biznesowe.

Jest częścią pracy inżynierskiej. Wymagania prowadzącego: w pełni zautomatyzowany potok danych end-to-end na GCP (min. 3 serwisy GCP), architektura medalionowa, optymalizacje, pełna automatyzacja (ręcznie wolno tylko wgrać plik do landing zone). Domena to dotacje i finansowanie publiczne dla MŚP (rekomendacje z AI), ale potok ma być generyczny i sterowany metadanymi.

Poza zakresem tego repo: `web` (frontend), `api` (backend aplikacji, podpisane URL do uploadu), `ingest` (pobieranie z API i webhooki, zapis surowych plików do landingu), `infra` (Terraform).

Dokumentacja w `docs/`: `docs/slownik.md` (słownik pojęć), `docs/synteza-zrodla-i-model.md` (analiza źródeł i docelowy model danych), `docs/plan-pobieranie-parsery-llm.md` (aktualny plan prac). `AGENTS.md` to kopia 1:1 tego pliku, więc oba zmienia się razem.

Przy pracy nad tożsamością naborów, migracją Silver lub zmianą zakresu ekstrakcji AI zacznij od [planu refaktoru Silver](docs/plan-refaktor-silver.md) i sprawdź ostatni wpis w dzienniku.

## Stan obecny

Działa cały potok od pliku w `landing/` do `gold` dla kilku źródeł (`contracts/*.yaml`: `parp_calls`, `portal`, `xlsx`, `feng`, `sedia`, `ted`, `bzp`, `govpl`, `call_page`, `call_document`, `corrections`, `teryt`; formaty JSON, XLSX, CSV, HTML, PDF i DOCX, parsery w `app/core/parsers/`). Są marty (`sql/marts/*.sql`, odświeżane komendą `refresh_marts`, status `PUBLISHED`), `ops.rejected_rows`, `ops.runs` i API odczytu `GET /offers`, z którego korzysta `backend-api`. Loader działa na GCP (`vm-loader`, zob. „Wdrożenie”). Różnice względem sekcji „Architektura docelowa” są w „TODO”.

- `app/handlers/commands.py` obsługuje komendy z drugiej subskrypcji (`{"cmd": "refresh_marts" | "extract_calls"}`), które na GCP publikuje Cloud Scheduler. Nieznana komenda jest logowana i potwierdzana. Lokalnie komendę wyśle `scripts/send_command.py`.

- `app/subscriber.py` działa w tym samym procesie co FastAPI, a startuje i zatrzymuje się w `lifespan` (`app/main.py`). Callback wykonuje się w wątku biblioteki, poza requestem, więc `Depends` tam nie działa. Sukces to ack, a wyjątek z handlera to nack. Wyjątek, który wyjdzie poza callback, zatrzymuje subscribera, a wtedy `/health` zwraca 503.
- `app/handlers/new_file.py` prowadzi flow pliku: rejestracja w `ops.files`, pobranie z GCS, jedna transakcja z advisory lockiem, kwarantanna przy `RejectedFile`, `IntegrityError` i `DataError`. Inne wyjątki oznaczają błąd przejściowy i kończą się nackiem. Brak obiektu w buckecie to status `FAILED` i ack.
- `app/core/processing.py` (`load_file`) zapisuje `bronze`, buduje wiersze z kontraktu, sprawdza jakość i ustawia `CORE_MERGED`; działa na przekazanym połączeniu, bez commitu.
- `app/core/load_modes.py` zawiera generyczne tryby: `upsert`, `snapshot_scoped`, `scd2`, `insert_if_new`.
- `contracts/*.yaml` opisuje źródła i jest walidowany przy starcie (`app/core/contracts.py`), więc literówka zatrzyma aplikację. Uvicorn nie obserwuje `contracts/`: po zmianie kontraktu zrestartuj `loader`.
- Schemat bazy zmieniają pliki `sql/migrations/*.sql`, uruchamiane przez `scripts/migrate.py` w jednorazowym serwisie `migrate`. Nie ma Alembica, a `app/db/base.py` nie jest używany, bo loader pisze SQL-em. `get_db` z `app/db/session.py` służy tylko `/health`.
- Ekstrakcja LLM (`app/extraction/`, `app/handlers/extract_calls.py`, migracja 011): komenda `{"cmd": "extract_calls"}` czyta tekst naboru (`silver.v_extraction_input`: pola listingu i tekst strony naboru) przez Gemini na Vertex AI (`GeminiExtractor`, model z `LLM_MODEL`), waliduje cytaty i zapisuje fakty z `confidence = 'llm'`, zawsze `soft` (od v6 także `document`, zob. „Ekstrakcja v6”). Wynik i cache: `silver.call_extraction`, klucz `(call_number, text_hash, model, prompt_version)`. Gold wybiera najlepszy fakt (`silver.confidence_rank`): źródło/kolumna > llm > regex. Domyślnie wyłączone (`EXTRACT_ENABLED`). Zmiana promptu lub schematu wymaga podbicia `PROMPT_VERSION`. Ewaluacja: `scripts/eval_extraction.py`. Etykiety są w YAML (`export` nigdy nie nadpisuje pliku), a obok leży zamrożone wejście modelu (`*.inputs.jsonl`). Etykieta to prawda z listingu, strony i regulaminu, nie tylko z tekstu, który widzi model. Pola kolejnego schematu (odbiorcy, konsorcjum, wiek firmy, koszty kwalifikowalne…) etykietuje się od razu, więc jeden zbiór ocenia obie wersje.
- Szacunki LLM (migracja 013): poza faktami podanymi wprost model zgaduje z opisu wnioskodawców PKD (`pkd_guess`, do `silver.call_pkd`) i profile działalności (`activity_profiles`, stała taksonomia `silver.activity_profile`, do `silver.call_activity`). Oba z `confidence = 'inferred'` (ranga 5, między llm a heuristic), więc PKD podane wprost zawsze wygrywa. `gold.mart_offer` ma `activity_profiles` i `activity_confidence`. Z tekstu model czyta też pulę środków całego naboru i instytucję prowadzącą (migracja 014, `silver.call_llm_detail`); gold bierze je tylko, gdy źródło ich nie podaje (portal MFiPR nie podaje instytucji, a pulę zwykle ma tylko strona naboru). Taksonomia jest powielona w backendzie (`app/companies/activity.py`) i froncie (`activityProfileLabels`): zmiana wymaga zmiany w trzech miejscach. `gold.mart_offer.ai_fields` (jsonb `{pole: 'llm' | 'inferred'}`, w `/offers` jako `ai_fields`) wymienia pola, których wartość pochodzi z modelu; front oznacza je gwiazdką. Nowe źródło wartości z LLM w marcie wymaga dopisania pola do tej mapy (i do `AiField` w `app/api/offers.py`, backendzie i froncie).
- Linki naborów: wiersz XLSX/FENG bez własnego linku dostaje `$.file.page_url` (strona, na której ingest znalazł plik), a dopiero potem `source_url` (sam plik). Nabory kaskadowe KE (`support_form = cascade_grant`) biorą tytuł z `callTitle` i link ze strony projektu (`furtherInformation`), przez `derive` z `when: {kolumna: wartość}`; `canonical_url` zostaje adresem z portalu, bo łączy wiersze jednej oferty (zob. „Jedna oferta = jeden nabór”).
- Strony naborów (źródło `call_page`, migracja 012): pętla zwrotna z ingestem. Po każdym `refresh_marts` loader zapisuje w buckecie `control/call_page_targets.json` URL-e otwartych naborów (`silver.v_call_page_fetch_target`, `app/core/page_targets.py`), a ingest je pobiera i odkłada jako HTML z `source_url` = URL z listy. Parser `page` w `markup.py` wycina treść główną do tekstu, `silver.call_page` trzyma ją pod URL-em, a `silver.v_call_page` łączy po `url` naboru (od migracji 016; wcześniej `COALESCE(canonical_url, url)`, przez co nabory kaskadowe KE celowały w niepobierany portal KE), tylko gdy URL należy do jednej oferty. Tekst trafia do ekstrakcji LLM i do `gold.mart_offer.page_text`. Regexy motywów (trigger) go nie czytają.
- Kto może składać wnioski (migracje 018–019):
  - **Fasety portalu (facet harvesting).** Ingest szuka na portalu FE osobno dla każdego typu beneficjenta (grupa filtra 3756) i odkłada całą listę wyników jako jeden plik z `facet`, `facet_value` i `facet_label` w metadanych. Kontrakt `portal` buduje z takiego pliku `silver.call_facet` tylko wtedy, gdy plik ma fasetę (`only_if: "$.file.facet"` w `TableSpec`). Tryb ładowania to `snapshot_scoped` w zakresie `[facet, value]`, więc nabór, którego zabrakło na kolejnej liście, traci typ.
  - **Słownik typów.** `silver.beneficiary_type` to stała lista typów z kolumną `business` (yes/maybe/no). `silver.beneficiary_alias` mapuje `(scheme, value)` na typ, z wielkościami firm dla `enterprise`. Nagłówki drzewa portalu (`category`) liczą się tylko wtedy, gdy obok nie ma wartości szczegółowej. Nieznana wartość niczego nie rozstrzyga i trafia do `ops.v_unmapped_beneficiaries`.
  - **Do gold.** `silver.v_beneficiary_size` daje kryteria SIZE do `mart_criterion`, a `mart_offer` ma `beneficiaries` i `beneficiaries_confidence`.
  - **Twardo tylko z potwierdzeniem.** Sama lista daje fakt miękki. Twardy jest dopiero wtedy, gdy sekcja „Kto może składać wnioski?” strony naboru się zgadza (`silver.page_verdict`):
    - dla „nie dla firm” strona nie wymienia firm ani grupy, w której firma może być (`silver.may_admit_companies`: podmioty świadczące usługi publiczne, ochrona zdrowia, partnerstwa, TBS…);
    - dla wielkości strona wymienia tylko te z listy i żadnych innych firm (np. przedsiębiorstw wodociągowych dowolnej wielkości).

    Przy takiej grupie fakt zostaje miękki. Przy sprzeczności faktu nie ma, a przypadek trafia do `ops.v_beneficiary_conflicts`. Lista złożona tylko z typów „może firma” (`business = 'maybe'`) nie twierdzi niczego. Powód: portal oznaczył InnoLab/HORIZON BRIDGE jako administrację rządową, a strona mówi „MŚP”. Regexy sprawdzono na 198 żywych stronach (testy w `tests/test_call_page_facts.py` na ich cytatach).
- Parsery serwisów (migracja 019, `app/core/parsers/sites/`):
  - **Wybór.** Serwis z jednym szablonem stron naborów ma własny czytnik, przypisany do hostów w `contracts/call_page.yaml` (`parser.page.sites`). Parser dostaje URL strony: `parse_records(contract, content, url)`, z `source_url` pliku.
  - **Co czyta.** Czytnik bierze fakty ze stałych miejsc szablonu (słownik pól `FIELDS` w `sites/base.py`) i dokumenty z sekcją, typem pliku i oznaczeniem „nieaktualne”. Tekst generyczny strony się nie zmienia, bo zmiana hasha tekstu oznaczałaby płatną ekstrakcję od nowa.
  - **Zapis.** Fakty trafiają do `silver.call_page_fact` (EAV), a dokumenty do `silver.call_page_document`. Aktualne są te z pliku, który ma wiersz strony (`silver.v_page_fact`, `v_page_document`, `v_call_page_fact`), więc sekcja, która zniknęła ze strony, zabiera swój fakt.
  - **Do gold.** `mart_offer` bierze ze strony budżet, tryb naboru i numer, gdy żaden listing ich nie podaje; wygrywają z modelem.
  - **Kontrola.** `ops.v_parser_drift` pokazuje strony, na których czytnik nie znalazł pól obowiązkowych dla swojego serwisu.
  - **Czytniki:**
    - `funduszeunijne` (strony naborów portalu), z testami na zapisanych stronach w `tests/fixtures/pages/funduszeunijne/`;
    - `govpl` (www.gov.pl, głównie NFOŚiGW i jego nabory FENX), testy w `tests/fixtures/pages/govpl/`. Szablon portalu jest wspólny dla instytucji, a treść to wolny tekst. Sekcje to akapity z samym pogrubieniem albo z pogrubionym początkiem zakończonym dwukropkiem, a faktem staje się tylko sekcja o nazwie z listy `TEXT_SECTIONS`. Okno naboru pochodzi ze stałych zdań ogłoszeń FE. Wszystkie pliki z „Materiałów” mają sekcję `materials`, a ich rolę ustala tytuł (migracja 024). Pól obowiązkowych dla driftu nie ma, bo program własny NFOŚiGW nie ma numeru, a aktualność o naborze nie ma sekcji.
    - Wspólne wyrażenia (kwoty, procenty, numery naboru, tryb, linki) są w `sites/text.py`.
- Dokumenty naboru (źródło `call_document`, migracja 020): regulamin i kryteria z listy dokumentów strony naboru.
  - **Wybór.** `silver.document_role(section, title, file_type)` rozpoznaje regulamin i kryteria po sekcji strony i tytule linku. Odpadają komunikaty i wykazy zmian, załączniki do regulaminu, regulamin pracy KOP i wszystko oznaczone jako nieaktualne. `silver.v_page_document_choice` bierze ze strony pierwszy regulamin i dwa pierwsze dokumenty kryteriów, tylko PDF i DOCX.
    Strony gov.pl nie dzielą plików na sekcje (migracja 024, sekcja `materials`), więc o roli decyduje początek tytułu:
    - „Regulamin…” (także z numerem na początku i z dopiskiem „zmiana”) to regulamin;
    - program priorytetowy („Program priorytetowy…”, „PP_…”) to regulamin zapasowy, bo w programach NFOŚiGW mówi, kto i ile; strona z regulaminem i programem daje regulamin;
    - „Kryteria…” to kryteria;
    - „Załącznik do Regulaminu”, ogłoszenie i lista zmian odpadają.
  - **Pętla zwrotna.** `app/core/page_targets.py` publikuje po `refresh_marts` dwie listy (`TARGET_LISTS`): strony i dokumenty otwartych naborów (`control/call_document_targets.json`). Ingest pobiera URL dokumentu raz i sprawdza go ponownie po 30 dniach, bo zmieniony regulamin to zwykle nowy plik.
  - **Parser `document`** (`app/core/parsers/office.py`). Format rozpoznaje po bajtach pliku. PDF czyta przez pypdf ze znacznikami stron `[s. N]`, a DOCX wprost z `word/document.xml` (lxml bez encji i sieci, rozmiar sprawdzany przed rozpakowaniem). Skan bez warstwy tekstu, PDF z hasłem i uszkodzony plik idą do kwarantanny z powodem.
  - **Wynik.** `silver.call_document` trzyma tekst raz na treść, pod SHA-256 bajtów pliku (`$.file.sha256`, liczony przez loader; content-addressed storage). Instytucje wgrywają ten sam dokument osobno do każdego naboru, pod nowym adresem. Ingest odkłada wtedy kopię (`dedupe: content_and_url`), loader pomija ją jako duplikat, a wpis w `ops.files` mówi, jaką treść serwuje dany URL (`silver.v_document_url`: najnowszy plik z tego URL-a). `silver.v_call_document` łączy teksty z naborami, a `ops.v_missing_call_documents` pokazuje wybrane dokumenty otwartych naborów bez tekstu.
- Strony pośrednie (migracja 025). Publikowana lista stron obejmuje też artykuły gov.pl wskazane w sekcjach dokumentów portalu FE. Do pobrania nowych artykułów potrzeba kolejnego przebiegu `call_page` po `refresh_marts`. Widok `silver.v_intermediate_page` pokazuje powiązania i oba numery naboru. Tylko zgodne numery pozwalają uzupełnić brakującą rolę dokumentu. Oryginalna strona naboru pozostaje bez zmian. Harmonogram opisuje plan w `docs/`.
- Ekstrakcja v6 (migracja 021, `PROMPT_VERSION = "v6"`):
  - **Wejście.** `app/extraction/input.py` dokleja do tekstu z `silver.v_extraction_input` regulamin i kryteria naboru, każdy pod nagłówkiem `=== Regulamin: tytuł (adres) ===`.
    - Dokument dłuższy niż limit (60 tys. znaków regulamin, 30 tys. kryteria) zostaje okrojony do okien wokół słów kluczowych. Gdy okna nie mieszczą się w limicie, wygrywają najgęstsze, a słowa nazywające warunek (`STRONG`) liczą się mocniej.
    - Tekst i hash liczy Python, a nie widok. Ten sam kod buduje wejście dla handlera i dla `eval_extraction export`.
  - **Pochodzenie liczy kod (data lineage, `validate.py`).**
    - Cytat w dokumencie daje `document`, z adresem dokumentu.
    - Cytat ze strony lub listingu daje `llm`.
    - Fakt z dokumentu, w którego cytacie nie ma jego liczby (`numbers_in`: „1,5 mln”, „500 000,00”, „trzy lata”) albo kodu PKD, spada do `llm` z powodem w `downgraded`.
    - `pkd_guess` i `activity_profiles` są zawsze `inferred`.
  - **Nowe pola.**
    - `beneficiaries` trafia do `silver.call_extracted_beneficiary`. To schemat `extraction` obok faset portalu, więc lista „tylko JST” z regulaminu daje twarde `SIZE flag no`.
    - Z pozostałych pól powstają nowe kody `silver.criterion`: `DESIGNATED_APPLICANT`, `COMPANY_AGE` (miesiące), `FISCAL_YEARS`, `PROJECT_VALUE` (koszty kwalifikowalne), `AID_BASIS`, `AID_INTENSITY_SIZE`, `SPECIALISATION`, `CONSORTIUM`, `CONSORTIUM_PARTNER`, `RD`, `PROJECT_END`, `PROJECT_START`.
    - `cost_types` trafia do `silver.call_cost_type`, a `areas` do `silver.call_area` (nazwy, jeszcze nie TERYT). Słownik `silver.cost_type` jest powielony w backendzie i froncie.
  - **Twardość.** Kryterium `document` ma `strictness = 'hard'`. Backend traktuje je jako twarde dopiero przy `DOCUMENT_FACTS_HARD=true`, które włącza się po przejściu bramki w `eval_extraction score` (precyzja i czułość ≥ 95%, co najmniej 5 naborów z etykietą dodatnią oraz 5 z predykcją dla każdego sprawdzanego pola, raport `document`).
  - **Gold.**
    - W `mart_criterion` najpierw wygrywa kolumna lub filtr źródła, potem dokument, potem reszta. Gold podaje też `evidence` i `document_url`.
    - Sprzeczność kolumny z dokumentem pokazuje `ops.v_fact_conflicts`.
    - `mart_offer` ma `cost_types`, `areas`, `documents` (przeczytane dokumenty) i `pkd_excluded` (kody wykluczone, nigdy zgadywane), a `ai_fields` przyjmuje wartość `document`.
    - Trigger `sync_call_derived` nie rusza kryteriów `llm` ani `document`.
- Poprawki ręczne (źródło `corrections`, migracja 022): człowiek, który znalazł zły fakt, wgrywa do `landing/corrections/` CSV (średniki, UTF-8, BOM dozwolony; kolumny `call;code;action;operator;value_text;value_num;value_num_to;note`, opis w `contracts/corrections.yaml`). To jedyny ręczny krok, na jaki pozwala potok.
  - **Akcje.** `block` usuwa kod kryterium z oferty bez względu na pewność. `set` zastępuje wszystkie inne wartości kodu (wiersz na wartość listy) twardym faktem `column` z `value_origin = 'correction'` i notatką jako `evidence`.
  - **Snapshot.** Każdy plik to cała lista (`snapshot_scoped`, zakres `list`): wiersz, którego zabrakło w następnym pliku, przestaje działać. Pusty plik niczego nie wycofuje, bo bez wierszy nie ma zakresu.
  - **Zasięg.** `call` to oficjalny numer naboru albo `call_number` loadera. Poprawka działa na całą ofertę (`silver.v_fact_override`), więc inny listing tej oferty nie przywróci faktu. Stosuje ją `mart_criterion`, a REGION także `mart_offer` (`regions_confidence = 'correction'`).
  - **Kontrola.** `ops.v_unmatched_corrections` pokazuje poprawki naborów, których loader nie zna (literówka albo nabór jeszcze niewczytany).
- Słowniki referencyjne (migracja 023, reference data management):
  - **TERYT** to źródło `teryt`: plik TERC „urzędowy” z eteryt.stat.gov.pl, rozpakowany CSV wgrany raz w roku do `landing/teryt/`. Trafia do `silver.teryt_unit` (snapshot; `max_drop_ratio` to tu odsetek jednostek, które plik musi zachować). `silver.v_teryt_unit` podaje poziom (`voivodeship`, `county`, `municipality`, `part`) i 6-cyfrowy klucz gminy. Test używa prawdziwego pliku z `tests/fixtures/teryt/`.
  - **Seedy z rozporządzeń i klasyfikacji** (źródło w komentarzu migracji):
    - NUTS 2/3 (`silver.nuts_unit`, `silver.nuts_county`: powiat → podregion z tabeli Eurostat LAU 2025–NUTS 2024, sprawdzonej z TERC);
    - obszary jako zbiory prefiksów TERYT (`silver.area`, `silver.area_unit`, `silver.in_area`): regiony NUTS i Polska Wschodnia;
    - mapa pomocy regionalnej 2022–2027 według tekstu jednolitego Dz.U. 2026 poz. 1117 (`silver.aid_map`, `silver.aid_intensity(gmina, [wielkość], [dzień])`; najbardziej szczegółowy wiersz wygrywa, brak wiersza = brak pomocy regionalnej, np. Warszawa);
    - KIS z listy od 13.02.2023 (`silver.specialisation`).
    RIS nie ma: firma deklaruje zgodność z RIS swojego województwa. Seedy generował skrypt z oficjalnych plików, z kontrolą krzyżową (każdy powiat w jednym podregionie, każda gmina z listy mapy pomocy jednoznaczna).
  - **Miejsca z ekstrakcji.** `silver.v_call_area_unit` rozwiązuje nazwy z `silver.call_area` (powiat, gmina, podregion, Polska Wschodnia) na prefiksy TERYT, tylko przy jednym kandydacie w województwach naboru. Reszta trafia do `ops.v_unresolved_areas`. `mart_offer.areas` ma `units`.
  - **API dla backendu i frontu:** `GET /dictionaries/teryt?q=` (picker), `GET /dictionaries/teryt/{kod}` (podregion, obszary, intensywność pomocy wg wielkości), `/dictionaries/specialisations`, `/dictionaries/cost-types`.
  - **Drift parserów.** `refresh_marts` loguje ostrzeżenie, gdy `ops.v_parser_drift` nie jest pusty, i zapisuje liczbę stron w `ops.runs.details.parser_drift`. Alert robi Cloud Monitoring.
  - **Uwaga o wydajności.** Skorelowane podzapytania w widoku użytym przez mart zawyżyły szacowany koszt planu i włączyły JIT. Odświeżenie `mart_offer` trwało wtedy 11,7 s zamiast 0,8 s. Widoki pod martami piszemy na złączeniach z agregacją.
- `scripts/upload_to_landing.py --meta plik.meta.json` wgrywa plik z metadanymi, które ingest zapisuje przy `SINK=local`, np. z fasetą.
- Fakty z listingów (migracja 016): `silver.call.call_code` to oficjalny numer naboru (`FENG.01.01-IP.01-004/26`), wyciągany krokiem `call_code` (`cleaning.py`) z tytułu lub sluga linku (`feng0101-ip01-00426`, `fepk-08-01-iz-00-001-24`); numer projektu (4 cyfry, `-0001/23`) nie jest numerem naboru. `silver.call.eligibility_text` to warunki udziału z SEDIA (`topicConditions`, `beneficiaryAdministration`), czytane tylko przez model. `silver.selection_mode(call_type)` normalizuje tryb naboru (`competitive`, `non_competitive`, `rolling`). Gold i `/offers` mają `call_code` i `selection_mode` z najlepszego wiersza oferty, który je podaje. SEDIA mapuje typ akcji Horyzontu (RIA, IA, MSCA DN, PCP) na `audience = {konsorcjum}`. Temat, który KE anulowała, wciąż ma status „zapowiedziany”, a anulowanie widać tylko w identyfikatorze lub tytule (`…-CANCELLED`), więc kontrakt ustawia mu status `closed`.
- Jedna oferta = jeden nabór (entity resolution, migracja 017, `app/core/offer_resolution.py`). Wiersze `silver.call` to węzły grafu, a `silver.v_offer_edge` podaje krawędzie od najsilniejszej: ten sam `call_code`, ten sam `canonical_url`, dopasowanie atrybutów (`silver.v_call_match`). Dopasowanie wymaga:
  - innego źródła;
  - tego samego programu (`silver.programme`, regionalne jako `RP:<województwo>`) i działania (`silver.action_code`, bez zer wiodących);
  - terminów naboru różniących się najwyżej o 3 dni (nie kwartałów);
  - tej samej instytucji, chyba że po jednej stronie jej brak;
  - jedynego kandydata po obu stronach.

  Oferta to spójna składowa grafu (union-find w Pythonie). Dwa różne `call_code` nigdy nie trafiają do jednej oferty (cannot-link). `refresh_marts` najpierw rozwiązuje oferty, blokując na ten czas zapis do `silver.call`, a dopiero potem odświeża marty.

  Id ofert są stabilne. Oferta zostaje przy składowej z większością swoich wierszy, a składowa bierze najstarsze id. Pozostałe id stają się aliasami (`silver.offer_alias`, `gold.mart_offer_alias`, łańcuchy spłaszczone). `GET /offers/{id}` odpowiada na stary id ofertą, do której dołączył, a `GET /offers/aliases?ids=…` zwraca mapowanie dla backendu.

  Trigger `assign_offer` daje nowemu wierszowi tylko ofertę tymczasową: po numerze, potem po linku, inaczej nową. Przeniesienie wiersza do innej oferty nie uruchamia `sync_call_derived`. Pusta oferta jest usuwana, więc wiersz, który wróci po usunięciu, dostaje nowe id.

  `imported_at` w `gold.mart_offer` i `/offers` to chwila, w której loader pierwszy raz zapisał którykolwiek z obecnych wierszy oferty (najwcześniejszy `valid_from` w `silver.call_change`), a nie data ogłoszenia naboru. Dołączenie starszego wiersza cofa tę datę, a po odtworzeniu bazy od zera liczy się ona od nowa.
- Pomiar pokrycia faktów (`app/core/coverage.py`, migracja 015): `scripts/coverage_report.py` liczy dla źródła i faktu, ile żywych ofert ma fakt w ogóle (`known`) i jako twardy (`hard`, nie z modelu). `--save ETYKIETA` zapisuje migawkę w `ops.fact_coverage`, `--compare ETYKIETA` pokazuje zmianę. Zapytanie jest w kodzie, nie w widoku, bo marty są przy zmianie usuwane bez CASCADE. Migawka `baseline` to stan sprzed etapu 1 planu dokładności.
- Replay (`scripts/replay.py`): przebudowa silver obecnym kontraktem z tego, co już wczytano. Domyślnie z rekordów w bronze; `--reparse` parsuje ponownie plik z landingu (po ścieżce i generacji, a lokalnie z `--raw-dir` po SHA-256, bo emulator nie trzyma plików) i dopisuje nowy odczyt do bronze jako kolejną partię tego samego pliku. Bronze zawiera wynik parsera z dnia wczytania, więc zmiana layoutu wymaga `--reparse`. Wiersze, których obecny kontrakt już nie buduje (klucz z hasha pól, które się zmieniły), są raportowane jako sieroty; `--drop-orphans` je usuwa razem z faktami modelu o nich.

## TODO

- Retry policy i DLQ dla subskrypcji plików (`loader-landing` w emulatorze, `landing-loader` na GCP) w `scripts/init_emulators.py` i w `infra` (subskrypcja komend `loader-commands` ma już retry policy). Bez tego wiadomość z ciągłym błędem wraca natychmiast i zalewa logi (zmierzone na emulatorze: 119 dostarczeń w 6 s; retry policy i DLQ działają na emulatorze).
- Tryb passthrough: teraz plik bez kontraktu trafia do kwarantanny.
- Partycje `bronze`: teraz wszystko trafia do partycji `DEFAULT`.
- `COPY` zamiast wierszy wstawianych pojedynczo, gdy dojdą większe pliki.
- Starszy manifest, który dojdzie po nowszym, nadpisuje `silver` i psuje daty SCD2; nie ma ochrony.
- Hash, który wraca (A → B → A), otwiera stary wiersz w `silver.document_version` (dawniej `dokument_wersja`, nazwy po migracji 009) ze starym `valid_from`, więc historia wersji nachodzi na siebie. Wynika to z klucza `(slot, sha256)`.
- Pola `silver.call` (dawniej `nabor`) spoza manifestu v1 (np. `program`, `dla_kogo`) są puste.
- Na GCP: VM z publicznym IP i portem 8080 otwartym na internet (uproszczenie MVP, łamie niezmiennik niżej); zawężenie jest w `infra/TODO.md` (P0, task 4). Brak backupów bazy (`infra/TODO.md`, task 2).

## Komendy

Aplikacja działa tylko w Dockerze, a obecna konfiguracja służy wyłącznie do lokalnego developmentu.

```bash
cp .env.example .env               # tylko przy pierwszym uruchomieniu
docker compose up --build          # aplikacja na :8000, dokumentacja na /docs, Postgres na :5432
docker compose exec -it loader bash   # powłoka w kontenerze loadera, jako użytkownik `app` (nie root)
docker compose exec -it postgres psql -U loader -d loader   # przy domyślnych wartościach z .env
docker compose run --rm init-emulators   # odtwarza temat, subskrypcję i bucket po restarcie emulatora
docker compose run --rm migrate          # migracje SQL (pomija już zastosowane)
docker compose exec -it loader python -m scripts.send_command refresh_marts   # komenda jak z Cloud Scheduler
docker compose exec -it loader python -m scripts.upload_to_landing tests/fixtures/parp_calls_smart_path.json   # wrzuca plik i publikuje OBJECT_FINALIZE
docker compose exec -it loader pytest   # wszystkie testy; wymagają działającej bazy i wszystko wycofują
docker compose exec -it loader pytest tests/test_parp_calls.py -k hash   # wybrane testy
docker compose exec -it loader python -m scripts.extract_calls --limit 5   # ekstrakcja LLM na żywo (kosztuje, wymaga ADC)
docker compose exec -it loader python -m scripts.coverage_report --compare baseline   # pokrycie faktów, zmiana od migawki
docker compose exec -it loader python -m scripts.replay --source sedia   # silver od nowa obecnym kontraktem (potem refresh_marts)
```

Po zmianie `requirements.txt`, `APP_UID` lub `APP_GID` przebuduj obraz przez `docker compose up --build`. Zmiany w kodzie nie wymagają restartu: projekt jest zamontowany jako `/app`, a uvicorn przeładowuje się po zmianach w `app/`.

## Konfiguracja

- `app/config.py` wymaga `DATABASE_URL`, której nie ma w `.env`: `docker-compose.yml` składa ją ze zmiennych `POSTGRES_*` i przekazuje do kontenera `loader`. Poza kontenerem import aplikacji się nie powiedzie bez ręcznego ustawienia tej zmiennej, a z hosta baza jest pod `localhost`, nie `postgres`.
- `PUBSUB_EMULATOR_HOST` i `STORAGE_EMULATOR_HOST` przełączają klienty na emulatory (Pub/Sub, `fake-gcs-server`), więc kod nie rozróżnia środowisk. Emulatory nie zachowują stanu, dlatego `scripts/init_emulators.py` działa w jednorazowym serwisie `init-emulators` przy każdym `docker compose up`. Na GCP te zasoby tworzy Terraform w `infra`.
- `APP_UID` i `APP_GID` w `.env` muszą odpowiadać użytkownikowi hosta (`id -u`, `id -g`), żeby pliki tworzone w kontenerze przez bind mount należały do niego.
- Wolumen Postgresa 18 jest zamontowany w `/var/lib/postgresql`, a nie w `/var/lib/postgresql/data`, bo ta ścieżka zmieniła się w obrazie 18.
- Porty `8000` i `5432` są otwarte na wszystkich interfejsach hosta. Dotyczy to tylko lokalnego compose'a i nie może przejść do wersji na VM (zob. niezmienniki).

## Wdrożenie (GCP)

- Push na `main` uruchamia `.github/workflows/deploy.yml`, który woła wspólny workflow z repo `deploy` (`build-deploy.yml`): obraz `loader:<git-sha>` trafia do Artifact Registry, a `deploy.sh loader <sha>` podmienia go na `vm-loader`. Nowa wersja, która nie przejdzie healthchecka (`/health`) w 180 s, jest wycofywana do poprzedniego tagu.
- Konfiguracja produkcyjna jest w repo `deploy` (`loader/compose.yaml`), nie tutaj: kontener startuje `python -m scripts.migrate && uvicorn ... --port 8000`, a port `8080` VM-ki prowadzi na `8000` w kontenerze. `EXTRACT_ENABLED` ustawia się tam.
- Nazwy zasobów na GCP pochodzą z Terraforma (`/etc/app/config.env`) i mają pierwszeństwo przed domyślnymi z emulatora (`AliasChoices` w `app/config.py`): `PROJECT_ID`, `BUCKET_NAME` (`<projekt>-landing`), `SUBSCRIPTION` (`landing-loader`, temat `landing`), `COMMANDS_SUBSCRIPTION` (`loader-commands`; bez tej zmiennej nasłuch komend jest wyłączony). Nowe nazwy dodaje się najpierw w `infra`.
- Vertex AI: na VM-ce bez pliku z kluczem; konto serwisowe `sa-loader` ma `roles/aiplatform.user`. Projekt i region z `VERTEX_PROJECT_ID` (domyślnie projekt GCP) i `VERTEX_REGION` (domyślnie `global`).
- Migracje: zastosowanej migracji się nie edytuje (już działa na produkcji), poprawka to nowy plik. Każdą nową migrację warto puścić na pustej bazie (`docker compose down -v && docker compose up`), bo produkcja po odtworzeniu VM-ki startuje od zera.
- Logi na VM-ce: `gcloud compute ssh vm-loader --tunnel-through-iap`, potem `sudo docker logs --tail 100 loader-loader-1`.

## Architektura docelowa

Wszystko na jednej VM, bez orkiestratora.

- **GCS:** `landing/<źródło>/<rrrr-mm-dd>/<plik>` (tylko dopisywanie) i `quarantine/<źródło>/<data>/<plik>` + `…error.json`.
- **Pub/Sub:** bucket publikuje `OBJECT_FINALIZE` na `landing-events`. Loader czyta subskrypcję `loader-landing` w trybie PULL (ack deadline 600 s, max 5 prób, DLQ `landing-events-dlq`, `max_messages = 2`). To nazwy i parametry z emulatora; na GCP teraz: temat `landing`, subskrypcja `landing-loader`, ack deadline 60 s, bez retry policy i DLQ.
- Cloud Scheduler w infra publikuje na loader-commands pięć refresh_marts i jedno extract_calls na cykl 6 h. Kolejność z pullami ingesta jest w docs/plan-pobieranie-parsery-llm.md. Loader czyta COMMANDS_SUBSCRIPTION.
- Opcjonalna v7 (migracja 026, EXTRACT_COMPACT, domyślnie false) ma osobny cache. Reguły i wybór fragmentów w app/extraction/compact.py. Bezpłatne porównanie długości przez python -m scripts.eval_extraction preview tests/eval/gold_calls.yaml. W etykietach null oznacza pole niesprawdzone, absent potwierdzony brak informacji. Przed włączeniem twardych wykluczeń sprawdź też pary firma–nabór.
- **VM:** Compute Engine bez publicznego IP, `docker-compose` z kontenerami `postgres` i `loader` (jeden proces Pythona: subscriber Pub/Sub + FastAPI z `GET /health` i API do odczytu naborów `GET /offers`, `GET /offers/{id}` w `app/api/offers.py`). Nocny `pg_dump` do bucketa, sekrety w Secret Manager, logi i alerty w Cloud Monitoring (Ops Agent).
- **Schematy Postgresa** (bronze / silver / gold):
  - `bronze`: dane 1:1 ze źródła jako tekst + `_file_id`, `_row_num`, `_ingested_at`, partycje po dacie wczytania.
  - `silver`: oczyszczone, typowane, bez logicznych duplikatów, upsert po kluczu, `_row_hash`.
  - `gold`: widoki zmaterializowane pod pytania biznesowe; warstwy biznesowe czytają je przez HTTP (`GET /offers`), nigdy bezpośrednio z bazy.
  - `ops`: metadane (`ops.files`, `ops.rejected_rows`, `ops.runs`).
- **Statusy w `ops.files`:** `RECEIVED` → `CORE_MERGED` → `PUBLISHED`; boczne: `SKIPPED_DUPLICATE`, `QUARANTINED`, `FAILED`.
- **Kontrakty:** `contracts/<źródło>.yaml` (format, tabele docelowe, klucz, tryb ładowania, reguły jakości, zależne marty). Brak kontraktu to docelowo tryb passthrough: wiersze do `bronze.<źródło>` jako JSONB, bez kroku `silver`. Z `ingest` łączy nas tylko nazwa źródła ze ścieżki w buckecie.
- **Hybryda ETL/ELT:** Python robi logikę per wiersz i obsługę formatów, Postgres operacje na zbiorach (upsert, testy jakości, marty). SQL budujemy z kontraktu (`copy_sql()`, `upsert_sql()`), więc nowe źródło to nowy YAML, bez zmian w Pythonie.

### Flow jednego pliku (handler `new_file`)

register → download → load_contract → parse → write_raw → process → promote → mark_done

1. `INSERT INTO ops.files … ON CONFLICT (path, generation) DO NOTHING`. Status końcowy: ack i koniec. Ten sam `sha256` pod inną ścieżką: `SKIPPED_DUPLICATE`.
2. Parser wybierany po formacie (CSV/JSON/XLSX/XML), czytanie strumieniowe porcjami.
3. Błąd strukturalny: kwarantanna (kopia + raport, `QUARANTINED`, ack, bo błąd jest deterministyczny). Złe pojedyncze wiersze: `ops.rejected_rows`; powyżej progu z kontraktu kwarantanna całego pliku.
4. Jedna transakcja: `pg_advisory_xact_lock(hashtext(source))` → `COPY` do `bronze` → processing w Pythonie (mapowanie, typy, normalizacja, walidacja, deduplikacja w pliku) → `COPY` do tymczasowej `staging` → `INSERT … SELECT … ON CONFLICT (klucz) DO UPDATE … WHERE _row_hash IS DISTINCT FROM EXCLUDED._row_hash` → testy jakości (wyjątek: ROLLBACK + kwarantanna) → `CORE_MERGED` → COMMIT → ack.
5. `refresh_marts`: `pg_try_advisory_lock`, `REFRESH MATERIALIZED VIEW CONCURRENTLY` dla martów zależnych od źródeł, `PUBLISHED` dla plików z `merged_at <= t0`, wpis w `ops.runs`.

Docelowy układ: `app/main.py`, `app/subscriber.py`, `app/handlers/{new_file,refresh_marts}.py`, `app/core/{registry,contracts,processing,db_load,quarantine}.py`, `app/core/parsers/`, `contracts/*.yaml`, `sql/marts/*.sql`, `tests/`.

### Niezmienniki

- Idempotencja: ack dopiero po COMMIT, rejestr plików w `ops.files`.
- `bronze`, `silver` i status pliku zmieniają się w jednej transakcji.
- `bronze` niczego nie poprawia, a landing jest niezmienny.
- Logika per źródło w YAML. Serwis wymagający własnego czytania (szablon strony naboru) dostaje osobny moduł parsera, wybierany przez kontrakt; rdzeń (`processing.py`, `load_modes.py`, handlery) nigdy nie ma `if source == ...`. Parser dedykowany nie zgaduje: pola, którego nie znalazł, nie wypełnia, i ma testy na zapisanym prawdziwym HTML-u.
- Advisory lock per źródło.
- Brak publicznego IP i publicznego portu 5432.
