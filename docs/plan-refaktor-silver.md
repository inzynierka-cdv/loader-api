# Grantoo — refaktor Silver, migracja naborów i ekstrakcja AI

**Stan 28.12.2026 · plan do realizacji · następny krok P0.1.** Żadna migracja z tego planu nie została wykonana. Nie znamy jeszcze liczby kolizji, brakujących plików ani kosztu ponownej ekstrakcji na produkcji.

**Zachowujemy bazę v1.** Proponuję odtworzyć jej kopię w osobnej bazie, tam przebudować część Silver dotyczącą naborów i przeliczyć Gold. Najpierw zmienimy relacje przy dotychczasowym zakresie ekstrakcji. Ekstrakcję wieloźródłową wdrożymy osobno. Ponownie pobierzemy tylko potwierdzone braki.

[Zakres](#zakres) · [Etapy](#etapy) · [Mapowanie ID](#mapa) · [Ponowienia i czyszczenie](#ponowienia) · [Przełączenie](#przelaczenie) · [Powrót do v1](#powrot) · [AI i anotacja](#anotacja)

## Jak wznowić pracę w kolejnej sesji

1. Przeczytaj ten plik i instrukcje repozytorium. Sprawdź bieżący branch, stan zmian i ostatnią migrację. Punkt odniesienia to `loader-api@efce5bb` (026), `ingest-module@e22c89a`, `backend-api@fbb8668`, `deploy@bb8b259`. Wersje wdrożone sprawdź osobno.
2. Zacznij od pierwszego otwartego etapu. Po wykonaniu zapisz na dole datę, wersję kodu, środowisko, wynik testu, lokalizację raportu i następny krok. Nie umieszczaj tu danych użytkowników, haseł ani zrzutów baz.
3. Dziś pierwszym zadaniem jest **raport tylko do odczytu i test kolizji XLSX**. Przed zmianą kluczy ustal, co można odzyskać. Wszystkie nazwy nowych tabel, trybów i raportów poniżej są propozycjami. Istniejące komendy zestawiono w sekcji 4.
4. Plan nie uruchamia wdrożenia. Etapy lokalne mają działać bez produkcyjnego Pub/Sub, publikacji do GCS i wywołań Vertex AI. Osobno zaplanuj okno przełączenia, budżet AI i usunięcie archiwum.

<a id="zakres"></a>

## 1. Co dokładnie naprawiamy

| Poziom | Docelowa odpowiedzialność | Reguła |
|---|---|---|
| `silver.offer.offer_id` | Jeden konkretny nabór biznesowy, także przy kilku instytucjach | Zachować publiczny identyfikator. Dwie edycje tego samego działania mogą być dwoma naborami. |
| `silver.call.call_id` | Reprezentacja naboru w źródle, np. wpis portalu albo pozycja harmonogramu | Wewnętrzny klucz nadawany raz. Wiele wpisów może wskazywać jeden `offer_id`. |
| Obserwacja i identyfikatory źródłowe | Ślad konkretnego wiersza, zewnętrzne ID, oficjalny `call_code`, dawny `call_number` | Przechować historię i zakres źródła. Jeden dawny klucz może wskazywać kilka obserwacji. |
| Zasób, lokalizacja, wersja | Strona lub dokument, historia adresów, zaobserwowana treść | Relacja wpis–zasób z rolą. Adres służy do pobrania. Plik identyfikujemy przez `ops.files.id`, treść dokumentu przez SHA256. |
| Fakt źródłowy | Wartość, pole, data, wersja źródła i metoda odczytu | Dla listingu wskazać obserwację, dla strony lub dokumentu konkretną wersję i miejsce w treści. Zachować sprzeczne obserwacje. |
| Ekstrakcja | W P0 wynik dla `call_id`, w P1 osobny wynik dla `offer_id` i wersji materiałów | Oddzielić historię odpowiedzi od aktywnego zestawu faktów. Każdy cytat musi dać się przypisać do źródła. |

**Samo dodanie ID po upsercie nie odzyska utraconych wierszy.** [build_table](../app/core/processing.py) już przy deduplikacji w pliku zastępuje wcześniejszy wiersz kolejnym o tym samym kluczu. W [xlsx.yaml](../contracts/xlsx.yaml) kluczem jest `call_number`. W pliku testowym [xlsx_regionalne.xlsx](../tests/fixtures/xlsx_regionalne.xlsx) dwa nabory NAREW z Podlaskiego, 15/2026 i 16/2026, trafiają pod `xlsx:2c01227f5c13a384`. Budżety wynoszą 520 000 i 3 660 000 zł. Wynik v1 zależy od kolejności wierszy.

**Reguła dopasowania w v2**

- Najpierw zachowaj obserwację przed deduplikacją. Jej identyfikator techniczny obejmuje plik, partię parsowania, numer wiersza i w razie potrzeby pozycję wewnątrz rekordu. Powtórzenie tej samej partii ma zwrócić istniejące mapowanie. Po zmianie parsera uzgodnij nowe obserwacje ze starymi.
- Dla kolejnego pliku szukaj wiarygodnego identyfikatora w obrębie źródła. Zweryfikuj znaczenie pola per kontrakt. Przykładowo `external_id` z XLSX zawiera numer działania. Zmiana nazwy, daty albo URL-a jest sygnałem do dopasowania. Nie wyliczaj z nich PK ani nie nadawaj nowego ID przy każdym odczycie.
- Przy braku stabilnego ID porównaj kandydatów według kodu, instytucji, terminów i kontekstu. Dwa różne ważne numery naborów blokują automatyczne scalenie. Jeżeli dowodów brakuje, zachowaj odrębne obserwacje i powód do weryfikacji. Zapisz decyzję tak, żeby następny przebieg jej nie cofnął.
- Dopiero potem grupuj wpisy w oferty. Zachowaj sprawdzone reguły [offer_resolution.py](../app/core/offer_resolution.py) i aliasy. Usuń automatyczne zrównanie po wspólnym URL-u również z triggera `assign_offer` i widoku `v_offer_edge`. Jeden wspólny harmonogram nie może przekazywać faktów wszystkim naborom.
- Reguły per źródło opisuj w kontraktach. Wspólny resolver musi działać tak samo w normalnym ładowaniu i podczas migracji, w transakcji z zapisem i blokadą dla źródła.

<a id="etapy"></a>

## 2. Kolejność realizacji

### [ ] P0.1 — pomiar stanu v1 i testy regresji

**Wynikiem ma być raport porównawczy** z datą odcięcia, wersją kontraktów i listą wyjątków. Zapisz w nim wielkości dla każdego źródła, oddzielnie dla historii i dla naborów aktywnych. Nie przypisuj rozmiaru problemu z próbki całej bazie.

- [ ] Zbierz liczbę plików według statusu, pokrycie Bronze, dostępność wskazanych generacji w GCS, liczbę wpisów, ofert, aliasów, stron, wersji dokumentów, faktów i korekt. Spisz FK, widoki, triggery oraz zależności od `call_number` i URL-a. Sprawdź też widoki diagnostyczne `ops`.
- [ ] Zbuduj lokalny raport z ostatniej partii Bronze każdego pliku **przed** `dedup_in_file`. Porównaj różne wiersze przypadające na dawny klucz w pliku i między plikami. Oddziel powtarzające się obserwacje od kolizji. Sama tabela `silver.call` nie pokaże nadpisanych pozycji.
- [ ] Ustal liczbę ekstrakcji według wyniku, modelu i promptu. Dla aktywnych wpisów zapisz wersję wejścia, aktualnie zastosowaną odpowiedź, listę dokumentów i ich role. Zabezpiecz daty z `silver.call_change`, stan korekt oraz publiczne ID używane przez API i shortlistę.
- [ ] Dodaj reprodukcję NAREW w obu kolejnościach wierszy, potem powtórz ten sam plik. Warunek po naprawie to dwa wpisy, dwie oferty, prawidłowe budżety i brak nowych ID po powtórzeniu. Sprawdź także dwa różne pliki z tym samym naborem po zmianie nazwy i URL-a.

Punkt startowy w pgAdminie na v1. Liczba sukcesów obejmuje historię, więc nie oznacza liczby odpowiedzi możliwych do ponownego użycia.

```sql
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;

SELECT source, status, count(*) AS files
FROM ops.files
GROUP BY source, status ORDER BY source, status;

SELECT source, count(*) AS listings, count(DISTINCT offer_id) AS offers,
       count(*) FILTER (WHERE offer_id IS NULL) AS unassigned
FROM silver.call GROUP BY source ORDER BY source;

SELECT model, prompt_version, status, count(*) AS results,
       count(DISTINCT call_number) AS listings,
       count(DISTINCT text_hash) AS input_keys
FROM silver.call_extraction
GROUP BY model, prompt_version, status ORDER BY 1, 2, 3;

SELECT 'missing_documents' AS diagnostic, count(*) FROM ops.v_missing_call_documents
UNION ALL SELECT 'unmatched_corrections', count(*) FROM ops.v_unmatched_corrections
UNION ALL SELECT 'fact_conflicts', count(*) FROM ops.v_fact_conflicts
UNION ALL SELECT 'parser_drift', count(*) FROM ops.v_parser_drift;

ROLLBACK;
```

### [ ] P0.2 — kopia i środowisko próbne

- [ ] Sprawdź miejsce na kopię, indeksy, archiwum i WAL. Wykonaj spójny dump Postgresa loadera, sprawdź odtworzenie w oddzielnej bazie z osobnym kontem. Sprawdź role, sekwencje, rozszerzenia, liczności i próbki. Zachowaj konfigurację wersji usług, stan SQLite ingesta i obie listy `control/` z generacjami. Zabezpiecz stan shortlisty przed ewentualną aktualizacją aliasów.
- [ ] Oryginał v1 zostaje punktem odniesienia. W kopii zapisz raport v1 przed zmianą SQL. Uruchamiaj sam proces migracji z wyłączonym AI i bez dostępu do produkcyjnych kolejek oraz zapisu do bucketa. [Start FastAPI](../app/main.py) uruchamia również subskrybentów.
- [ ] Przygotuj tryb próbny, który rozwiązuje oferty i przelicza marty w kopii, ale nie publikuje list do GCS ani nie zmienia produkcyjnych statusów. Sprawdź, że próba z błędnym adresem docelowym zatrzymuje się przed zapisem. Zmierz czas pełnej odbudowy.

### [ ] P0.3 — klucze i przebudowa na kopii

1. **Rozszerzenie schematu.** Dodaj nowe migracje po ostatniej istniejącej. Nie edytuj zastosowanych 001–026. Wprowadź trwałe mapowanie obserwacji na `call_id`, relacje zasobów i mapę v1 → v2 z powodem decyzji. Zachowaj stare kolumny do porównania. Najpierw uzupełnij nowe FK, potem waliduj ograniczenia. Stary PK/UNIQUE na `call_number` nie może ograniczać tabeli v2.
2. **Przebudowa obok v1.** Na kopii użyj osobnych tabel roboczych dla domeny naborów. Rozdziel DDL i długą migrację danych. Wprowadź jawne cele zapisu w kontraktach i SQL. Sam `search_path` nie przekieruje nazw `silver.*`. Po weryfikacji podłącz docelowe nazwy, odtwórz zależne widoki, funkcje, triggery, FK i uprawnienia. Samo przemianowanie tabel nie przepina zależności PostgreSQL.
3. **Odtworzenie wpisów.** Kolejno przetwórz pliki każdego źródła według `COALESCE(landed_at, received_at), id`. Uwzględnij `xlsx`, `feng`, `govpl`, `portal`, `sedia`, `parp_calls`. Utrwalaj postęp dla wersji migracji, źródła, pliku i partii w tej samej transakcji co dane. Zachowaj czasy zdarzeń, historię zmian i `imported_at`. Odtwórz fasety portalu oraz zależne dokumenty, epizody wersji i ogłoszenia PARP.
4. **Przypisanie ofert.** Rozlicz wszystkie mapowania według sekcji 3. Zainicjuj resolver dawnymi ID i aliasami, ustaw sekwencje powyżej użytych i zarezerwowanych wartości. Uruchom go przed budową widoków zależnych od ofert. Obecny resolver usuwa puste oferty, dlatego nie wolno go uruchamiać na częściowo załadowanej mapie.
5. **Strony i dokumenty.** Odtwórz strony, fakty, linki, relacje do stron pośrednich i wersje dokumentów. Utrzymaj zasadę z [025](../sql/migrations/025_intermediate_pages.sql) dla przejścia FE → gov.pl — zgodność numerów i jednoznaczne źródło brakującej roli. Uwzględnij obserwacje URL → SHA256 także z `SKIPPED_DUPLICATE`. Treść identyczną zachowaj raz, jej użycia osobno.
6. **Korekty i fakty.** Odtwórz reguły, `sync_call_derived`, historię oraz `set` i `block` dla właściwej oferty. Przenieś też zapisane wyniki AI zgodnie z P0.4. Sprawdź, czy stare numery nadal rozwiązują się jednoznacznie w korektach. Nie resetuj słowników, TERYT, BZP ani TED.
7. **Odporność na przerwanie.** Przerwij próbę po kilku plikach i wznów od ostatniej zatwierdzonej partii. Ponów całość. ID, historia, aktywne fakty i wynik Gold dla tej samej daty muszą pozostać zgodne. Osobno sprawdź spóźnione zdarzenie, zmianę A → B → A i ponowne dostarczenie z Pub/Sub.

**Granica z ingestem.** W P0 zachowaj format list `{"urls": [...]}` i mapowanie wysłanych zadań na zasoby w loaderze. Jeśli odpowiedź z samym `source_url` pasuje do kilku wersji zadania, zatrzymaj przypisanie. Przetestuj [publikację list](../app/core/page_targets.py), a w sąsiednim `ingest-module` sprawdź `app/connectors/call_pages.py`, `call_documents.py` i `app/application/runner.py`. Jeżeli do jednoznacznego powiązania potrzeba ID zadania, najpierw dodaj w ingestcie obsługę obu formatów i zwracanie ID w metadanych. Dopiero potem włącz nową wersję list. Przetestuj duplikaty HTML pod różnymi URL-ami, pobranie z opóźnieniem i zmianę treści pod tym samym adresem.

### [ ] P0.4 — zgodność ekstrakcji i Gold

- [ ] Przepnij [input.py](../app/extraction/input.py), widoki wejściowe, [extract_calls.py](../app/handlers/extract_calls.py) i [facts.py](../app/extraction/facts.py) na `call_id`. W P0 pozostaw dotychczasową kolejność materiałów, tekst nagłówków, model, prompt, walidację cytatów i wersję wyboru rozdziałów. Zachowaj mapowanie argumentu CLI `--call` albo dodaj jednoznaczny odpowiednik.
- [ ] Zarchiwizuj wszystkie wiersze `call_extraction` wraz z `output`, `rejected`, błędami, tokenami, wersjami, hashami, zakresem pól i datami. **Nie usuwaj starych wpisów przed zabezpieczeniem zależności.** [011](../sql/migrations/011_llm_extraction.sql) zawiera `ON DELETE CASCADE`. Sam hash nie pozwala odtworzyć pełnego tekstu.
- [ ] Bez wywołań modelu porównaj rzeczywiste plany ekstrakcji. Zgodność wymaga poprawnego przypisania materiałów, zakresu, modelu, wersji promptu, klucza wejścia i pochodzenia cytatów. W v8 porównuj `plan.cache_key`, nie sam hash PDF. Dla zgodnego sukcesu odtwórz fakty z zatwierdzonego wyniku, zachowując historię i datę zastosowania. Nie naliczaj ponownie kosztów historycznych.
- [ ] Oznacz każdy przypadek jako zgodny, wymagający nowego wejścia, niejednoznaczny, brak materiałów lub archiwalny. Poprzedni sukces może pozostać w historii po błędzie, ale nie może udawać aktualnego wyniku dla zmienionych materiałów. Obecny handler pomija powtórkę identycznego `FAILED`. Zaplanuj jawne ponowienie konkretnych błędów z limitem i historią prób.
- [ ] Zaktualizuj [marty](../sql/marts/) i diagnostykę. Sprawdź `mart_offer`, `mart_criterion`, historię, aliasy, starsze widoki PARP, sortowania przy remisie i zapytania API. Porównaj źródło każdego zmienionego faktu. W P0 zachowaj hierarchię wiarygodności i ustawienie `DOCUMENT_FACTS_HARD`.

<a id="mapa"></a>

## 3. Mapa danych starych i nowych

Dla każdej relacji zapisujemy pochodzenie, stary klucz, stare `offer_id`, nowe ID, regułę, dowody i wynik decyzji. Rozliczamy oddzielnie reprezentacje źródłowe i oferty. Powiązanie trzech wpisów z jedną ofertą zwykle pozostawia trzy `call_id`.

| Przypadek | Postępowanie | Co z AI i korektami |
|---|---|---|
| 1 → 1 | Zachowaj `offer_id`, przypisz stały `call_id` | Zastosuj zgodny wynik po sprawdzeniu wejścia. Przenieś korekty. |
| N → 1 | Zachowaj historię wszystkich źródeł. Przy scaleniu ofert użyj reguły wyboru ID z resolvera, spłaszcz aliasy. | Zachowaj odpowiedzi osobno. Sprawdź sprzeczne poprawki. Wspólne wejście oceniaj odrębnie w P1. |
| 1 → N | Odtwórz obserwacje z Bronze. Stare publiczne ID zostaje tylko przy potwierdzonym następcy. | Nie kopiuj faktów na wszystkie dzieci. Przypisz je według dokumentu i wersji albo skieruj do weryfikacji. |
| 0 → 1 | Odzyskany wiersz dostaje własne ID i podlega normalnemu dopasowaniu do ofert. | Sprawdź istniejące materiały. Braki zgłoś do pobrania. |
| 1 → 0 lub niejasne | Zachowaj źródło i historię. Wyjaśnij odrzucenie, brak pliku lub zamknięcie. | Odłóż decyzję. Nie kieruj starego linku do przypadkowej oferty. |

Alias nie rozwiązuje podziału jednego ID na kilka. Niejednoznaczny podział używanego publicznego ID blokuje przełączenie do czasu decyzji. Backend przechowuje identyfikator oferty pod nazwą `call_id` w shortliście. Nowego wewnętrznego `silver.call.call_id` nie wystawiamy w jego miejsce.

<a id="ponowienia"></a>

## 4. Co ponawiać, co czyścić i kiedy

**Domyślna ścieżka nie wymaga czyszczenia produkcyjnej bazy.** Czyścimy jedynie stan wyliczalny w docelowej kopii lub ściśle wybrany zakres po wykryciu błędu. Zwykłe ponowienie zaczyna się od sprawdzenia ostatniego zatwierdzonego kroku.

| Sytuacja | Co uruchomić ponownie | Co wyczyścić lub zastąpić |
|---|---|---|
| Zmieniono mapowanie pól, klucz lub reguły wyliczeń | Odtworzenie z ostatniej partii Bronze nowym kontraktem do tabel v2 | Nic w v1. Po zmianie reguły unieważnij wynik i postęp tylko zależnych etapów v2. Sam upsert nie usunie starych kluczy. |
| Zmieniono parser HTML, XLSX, PDF lub DOCX | Parsowanie konkretnej generacji z landingu albo lokalnej kopii zgodnej po SHA256. Następnie transformacje zależne. | Zachowaj poprzednią partię Bronze. Przy innym wyniku dopisz nową. Sprawdź również przypadek pustego wyniku parsera. |
| Brakuje strony lub dokumentu | Najpierw sprawdź plik, SHA, status, kwarantannę, listy targetów i przypisanie. Z sieci pobierz tylko brakujące materiały. | Bez resetu `watermarks`, `file_registry`, pamięci HTTP i `ops.files`. Przy 304 lub limicie 30 dni przewidź kontrolowane ponowienie konkretnego URL-a. |
| Plik pominięty jako duplikat | Odtwórz relację z metadanych i już zapisanej treści. Jeżeli brak treści, sprawdź obiekt źródłowy. | Zachowaj `SKIPPED_DUPLICATE` i oba adresy. Nie kopiuj ponownie całego landing zone. |
| `QUARANTINED`, `FAILED`, `RECEIVED` lub brak generacji | Rozlicz osobno. Popraw parser albo przyczynę awarii, ponów konkretny plik dedykowaną ścieżką i zapisz wynik próby. | Nie kasuj historii błędów ani statusów, aby wymusić odbiór. Brak pliku historycznego oznacz jako brak. Dzisiejsza strona może być inna. |
| Wczytano stary snapshot lub zmienił się klucz zakresu | Odbuduj kompletny zakres fasety lub korekt w kolejności zdarzeń. Sprawdź epizody SCD2 PARP. | W v2 zastąp dokładnie dany zakres. Pusty plik korekt obecnie nie dezaktywuje poprzedniej listy. |
| AI ma zgodny wynik, ale brakuje faktów | Odtwórz fakty z zachowanego wyniku bez Vertex. Zwykłe `extract_calls` może uznać rekord za obsłużony. | Zastąp transakcyjnie tylko aktywne fakty AI w danym zakresie. Zachowaj reguły, ręczne korekty i historię. |
| AI otrzymało inne materiały, zakres lub prompt | Najpierw raport różnic i limit kosztów. Następnie wybrane aktywne przypadki bez zgodnego wyniku. | Wycofaj nieaktualne fakty z bieżącej projekcji. Nie kasuj odpowiedzi. Samo odtworzenie ID nie uzasadnia płatnego wywołania. |
| Zmienił się tylko SQL Gold | Odbuduj definicje zmienionych martów, odśwież zależne widoki i porównaj wyniki | Zastępowalna jest zawartość widoków zmaterializowanych. Bronze, Silver i AI zostają. |
| Przerwana migracja | Wznów od zatwierdzonego pliku albo odtwórz nową kopię z tego samego dumpu | Można usunąć wyłącznie rozpoznane tabele tymczasowe próby. Zachowaj raporty, trwałą mapę ID i decyzje ręczne. |
| Koniec migracji | Po obserwacji i sprawdzeniu odtworzenia przygotuj osobną migrację porządkową | Usuń wycofane zależności, potem stare FK, indeksy i kolumny. Archiwum v1 usuń dopiero po uzgodnionym okresie retencji i potwierdzeniu wycofania możliwości powrotu. |

### Co potrafią dzisiejsze skrypty

Poniższe przykłady to osobne operacje z katalogu `loader-api` w przygotowanym środowisku. Przed każdą sprawdź bazę docelową. **Nie wykonuj ich jako jednej sekwencji migracyjnej.**

| Polecenie | Rzeczywisty efekt i ograniczenia |
|---|---|
| `python -m scripts.coverage_report` | Czyta pokrycie z istniejącego Gold. `--save przed-v2` zapisuje lub zastępuje pomiar w kopii. `--compare przed-v2` wymaga tego pomiaru w tej samej bazie. |
| `python -m scripts.eval_extraction check tests/eval/gold_calls.yaml` | Lokalna kontrola anotacji bez wywołania AI. |
| `python -m scripts.migrate` | Stosuje oczekujące migracje i nierozpoznane wersje SQL martów. Nie odtwarza Silver. Stary hash martu może już figurować w `ops.schema_migrations`, więc cofnięcie obrazu nie cofa SQL. |
| `python -m scripts.replay --source xlsx` | Zapisuje do tabel wskazanych przez bieżący kontrakt, aktualizuje `ops.files.contract_sha256`. Dzisiaj odtworzy też dawną kolizję. Brak trybu próbnego i selekcji pojedynczego pliku z CLI. |
| `python -m scripts.replay --source call_page --reparse --raw-dir tests/fixtures` | Najpierw pyta GCS o generację. Dopiero przy braku obiektu korzysta z lokalnych plików po SHA. Użyj emulatora i bazy testowej. Samo `--raw-dir` nie zapewnia pracy offline. Sprawdź `refused`, `rejected` i `orphans`. |
| `python -m scripts.refresh_marts` | Uruchamia resolver, odświeża marty, zmienia statusy i publikuje dwie listy w GCS. Wyłącznie po izolacji zapisów. Sprawdź wynik obu publikacji, nawet przy statusie `SUCCESS`. |
| `python -m scripts.extract_calls --call NUMER --limit 1` | W v1 argument oznacza `call_number`. Przy włączonej ekstrakcji możliwe płatne wywołanie. Nie jest to wymuszenie ponowienia błędu ani narzędzie do symulacji. |

[Replay](../scripts/replay.py) czyta tylko `CORE_MERGED` i `PUBLISHED`, a `--all` pomija `call_page`. Nie stosuj `--drop-orphans` na v1. Nie używaj też `TRUNCATE ... CASCADE`, usuwania wolumenu ani globalnego resetu rejestru ingesta jako sposobu na migrację.

<a id="przelaczenie"></a>

## 5. P0.5 — kwalifikacja i przełączenie

### [ ] Kryteria dopuszczenia

- [ ] Migracje przeszły na pustej bazie oraz na odtworzonej v1. Drugi przebieg i próba przerwania nie dublują danych. Każdy dawny wpis, alias, wyjątek i każda ekstrakcja mają rozliczony los. Brak sierot FK, pętli aliasów i niewyjaśnionych zniknięć aktywnych ofert.
- [ ] Porównaj stan dla tego samego zestawu plików i momentu odniesienia. Uwzględnij filtry z `now()` i zamknięte nabory. Dla 1 → 1 bez zmian materiałów oczekuj zgodnych kluczy wejścia, cytatów, budżetów, terminów, beneficjentów, PKD i kryteriów. Każdą różnicę w Gold sklasyfikuj. Sama równość liczby rekordów nie wystarcza.
- [ ] Przetestuj zmianę parametrów URL, zmianę ścieżki, stronę współdzieloną, ten sam dokument pod dwoma adresami, nowy PDF pod starym URL-em, błędny numer na stronie pośredniej, wycofanie dokumentu i sprzeczne fakty. W P0 odnotuj zmiany klucza cache przez nagłówek URL. W P1 usuń ten efekt przy równoważnych materiałach.
- [ ] Sprawdź `GET /offers`, szczegóły po starym ID, `/offers/aliases`, shortlistę i dopasowanie firmy przed i po. Użyj kopii backendu do testów zapisów. Uwzględnij `tests/test_{load_sources,offer_resolution,intermediate_pages,call_documents,extract_calls,corrections,replay,marts,offers_api,refresh_marts}.py` i pełny zestaw testów w izolacji.
- [ ] Przygotuj raport kosztów — liczba zgodnych wyników, unikalnych nowych planów, błędów, braków i spraw ręcznych. Oddziel zamknięte nabory. W próbie migracji wymagaj zera rzeczywistych żądań Gemini. Potwierdź możliwość powrotu do v1.

### [ ] Przełączenie produkcji

1. **Wybór okna.** Preferowany wariant dla MVP to przerwa w zapisach i powtórzenie sprawdzonej odbudowy na świeżej kopii. Jeżeli pomiar czasu na to nie pozwala, najpierw przygotuj i przećwicz dogranie różnic według manifestu plików, zmian statusów, decyzji, korekt i ekstrakcji. Samo `max(id)` pomija aktualizacje starych rekordów.
2. **Przygotowanie wdrożenia.** W repo `deploy` zaplanuj wybór bazy v1/v2, wyłącznik ekstrakcji i tryb bez konsumentów do prób odczytu. Dziś `loader/compose.yaml` ma stałe wskazanie bazy i `EXTRACT_ENABLED: "true"`. Migracje startują przed Uvicornem, a push na `main` uruchamia wdrożenie. Nie umieszczaj długiej odbudowy danych w starcie kontenera. Zmiany martów wprowadzaj dopiero z gotowym schematem.
3. **Odcięcie.** Wstrzymaj harmonogramy ingesta i komend, zakończ rozpoczęte przebiegi, sprawdź kolejki i zatrzymaj zapisy loadera. Sprawdź, czy potrzebne jest okno niedostępności API, bo konsument i HTTP pracują w jednym procesie. Ustal ostatni przetworzony zestaw plików, zachowaj wiadomości oczekujące, wykonaj końcową kopię, odbuduj bazę docelową i powtórz kontrole.
4. **Próba odczytu.** Przełącz obraz razem z bazą. Zweryfikuj API, uprawnienia, przykładowe oferty i mapę ID przed wznowieniem zapisów. Nie pozwól dwóm loaderom równocześnie konsumować tej samej subskrypcji. Nie dopuść do zapisu nowych aliasów w produkcyjnej shortliście przed akceptacją.
5. **Wznowienie.** Uruchom jednego konsumenta, sprawdź zaległości i przyrost. Opublikuj i sprawdź `control/call_page_targets.json` oraz `control/call_document_targets.json`. Dla brakujących źródeł wykonaj cykl strony FE → odświeżenie → strony pośrednie gov.pl → odświeżenie → dokumenty → odświeżenie. Uwzględnij limity pobierania i wykluczone hosty. AI włącz na końcu po sprawdzeniu listy i kosztu.
6. **Obserwacja.** Przez pełny cykl pobrań i odświeżeń porównaj zaległości, statusy, odrzucenia, nowe ID, braki, korekty, trafienia cache i tokeny. Do czasu akceptacji utrzymuj możliwość powrotu do v1.

<a id="powrot"></a>

### Powrót do v1

- **Przed wznowieniem zapisów** przy nierozliczonych stratach, złych aliasach lub błędach API przerwij przełączenie. Przywróć poprzedni obraz z bazą v1, konfigurację i właściwe listy targetów, sprawdź odczyty i wznów tylko jednego konsumenta.
- **Po wznowieniu zapisów** zatrzymaj nowe przebiegi. Zabezpiecz v2 i ustal różnice od odcięcia, także zaakceptowane komunikaty, korekty, wyniki AI i zmienione shortlisty. Odtwórz brakujące zdarzenia z landingu według ścieżki i generacji, uzgodnij nowe identyfikatory oraz aliasy i przetestuj v1 na kopii. Potwierdzone wiadomości nie wrócą samoczynnie. Gdy v1 utraciłaby dane, pozostaw zapisy wstrzymane i popraw v2. Sam rollback kontenera jest niewystarczający.

<a id="anotacja"></a>

## 6. P1 — osobna zmiana zakresu AI i anotacja

- [ ] Po stabilizacji P0 przygotuj dla oferty uporządkowaną listę materiałów z rolą, wersją, SHA, pochodzeniem i czasem obowiązywania. Deduplikuj tekst przy zachowaniu przypisań. Używaj stabilnych referencji w wejściu, URL odtwarzaj z metadanych przy prezentacji cytatu. Wersjonuj format, prompt i zakres. Nie przenoś automatycznie odpowiedzi z jednego wpisu na całą ofertę.
- [ ] Oddziel fakty z listingu, parsera i AI. Dla każdego pola zapisz regułę pierwszeństwa, sposób obsługi wartości wielokrotnych i konfliktów. Zgodne źródła zachowaj jako dowody. Nierozstrzygnięte sprzeczności odłóż do weryfikacji bez twardego wykluczania firm. Nie zmieniaj przy okazji klienta Vertex.
- [ ] Zachowaj [gold-v1](../tests/eval/gold_calls.yaml). Lokalnie 42 przypadki, 0 sprawdzonych pól, 17 wejść z dokumentami, 0 zapisanych `full_text`. To pomiar próbki. [Ewaluator](../scripts/eval_extraction.py) przy braku pełnego tekstu wraca do wycinków, a `score` nie odtwarza jeszcze trybu v8. Wyniki reguł czytane są z bazy.
- [ ] Pilotaż 5–10 przypadków można zacząć wcześniej po zamrożeniu dowodów. Przed pełną anotacją utwórz osobny zbiór v2 ze stabilnym `sample_id`, mapą wersji oferty, pełnymi materiałami, rzeczywistym wejściem v8 i dowodami na poziomie pola. Rozróżnij `null` (niesprawdzone) i `absent` (sprawdzony brak). Nie wnioskuj o braku na podstawie wycinka.
- [ ] Zmierz osobno poprawność odczytu widocznego tekstu i kompletność całego potoku. Porównaj wyniki na tych samych przypadkach, koszt na ofertę oraz konflikty. Nie włączaj twardych odrzuceń na podstawie samej migracji.

## Dziennik

| Data | Etap | Wynik i kolejny krok |
|---|---|---|
| 28.12.2026 | Plan | Przegląd kodu v1 i próbki lokalnej. Zapytania z P0.1 sprawdzone na pustym lokalnym schemacie v1. Brak pomiaru produkcji. Następnie raport kolizji przed deduplikacją i test NAREW. |
| 29.12.2026 | P0.1, w toku | Branch `feature/silver-call-id`. Gotowe `scripts/collision_report.py` i testy `tests/test_call_identity.py`. Przeszły testy jednostkowe; testy z bazą i sam raport nie były jeszcze uruchomione (brak Dockera). W plikach testowych giną nabory: 6 w `xlsx_regionalne`, 2 w `xlsx_krajowe`, 1 w `feng_paih` (Innostart 3 i 4 różni tylko niemapowana kolumna `info`), 1 w `sedia_search`. **Korekta założeń:** `metadata.identifier` z SEDIA wskazuje temat nadrzędny, więc nie jest stabilnym ID naboru kaskadowego (kandydat: `reference`). Ten sam nabór może też wystąpić w dwóch arkuszach XLSX z innym opisem („Adaptacja terenów…”), więc różna treść wiersza nie zawsze oznacza inny nabór. Następnie testy z bazą, potem raport na produkcji lub jej kopii. |
| 29.12.2026 | P0.3, część 1 | Branch `feature/silver-call-identity`, oparty na `feature/silver-call-id`. Migracja `027_call_identity.sql` tylko dodaje: `silver.call.call_id`, obserwacje, identyfikatory, decyzje ręczne, mapę v1 → v2 i postęp odbudowy. Resolver wpisów to czysta funkcja `match` w `app/core/call_identity.py`, a reguły źródeł są w sekcji `identity` kontraktów. Ładowanie jeszcze z niego nie korzysta, więc nabory nadal giną. Przeszły testy jednostkowe na plikach testowych i kontrola składni SQL. **Nie uruchomiono:** migracji, testów z bazą ani raportu P0.1 na produkcji, więc reguły są sprawdzone tylko na próbce. Do sprawdzenia na historii: czy `reference` z SEDIA się nie zmienia. Następnie testy z bazą i raport, potem jedna zmiana: migracja 028 (archiwum v1, klucze na `call_id`), zapis obserwacji przy ładowaniu, odbudowa z Bronze i Gold. |
