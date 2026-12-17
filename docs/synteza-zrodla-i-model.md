# Źródła naborów i model danych: wnioski i plan

Stan na 17.12.2026. Pojęcia wyjaśnia [słownik](slownik.md).

Dokument zbiera wnioski z analizy źródeł i rozmów o modelu danych. Liczby pochodzą z pojedynczych pomiarów z grudnia 2026, więc pokazują skalę, a nie stałe wartości. Analiza nie zmieniła kodu: rozdział 4 oddziela to, co już działa, od tego, co tylko ustaliliśmy.

## W skrócie

- **Główne źródło naborów to funduszeunijne.gov.pl.** Ma wszystkie sprawdzone otwarte, konkurencyjne nabory dla firm z FENG, FEPW i FERS.
- **Pobieranie ma trzy kroki:** program, nabór, braki.
- **Nabór składamy w bazie**, a nie w jednym pliku. Wynik to jeden wiersz w `gold.mart_offer`.
- **Najpilniejsze:** strony naborów i dokumenty nie mają harmonogramu, więc nie odświeżają się same.
- **Największe luki:** wzory wniosków, pliki ZIP, opis działań z SZOP i informacja, czy nabór jest kompletny.

## 1. Cel i zakres

- Produkt jest dla firm, które mogą dostać dotację. Docelowo obejmie wszystkie dotacje.
- Dokumenty naboru służą do dwóch rzeczy: oceny dopasowania i napisania wniosku.
- Jak najwięcej mają rozstrzygać reguły na pewnych danych. Model językowy czyta tylko to, czego nie da się odczytać inaczej, bo kosztuje i może się mylić.
- Na start liczą się kluczowe podmioty (PARP, NCBR, portal Funduszy Europejskich). Małe, specyficzne źródła regionalne czekają.

Propozycja do potwierdzenia: zawęzić po programach FENG, FEPW i FERS, a nie po instytucjach. Nabory regionalne z portalu zostają w bazie, ale ich nie dopracowujemy.

## 2. Co analizowaliśmy

### Źródła

| Źródło | Co daje | Ocena |
|---|---|---|
| [Wyszukiwarka naborów](https://www.funduszeunijne.gov.pl/strony/skorzystaj/nabory/) | nabory otwarte i planowane, strony ze stałym układem, pliki | **główne źródło** |
| [Tabele aktualnych naborów](https://funduszeeuropejskie.gov.pl/aktualne-nabory/) | Excel: nabory krajowe i regionalne | kontrola, czy niczego nie brakuje |
| Harmonogramy programów | głównie plany naborów | uzupełnienie, zapowiedzi |
| [Dokumenty programów](https://funduszeeuropejskie.gov.pl/dokumenty/) | SZOP i wytyczne | źródło dla kroku „program” |
| Harmonogram NCBR | także programy krajowe | da się odczytać, ale brakowało w nim otwartego naboru SMART dla konsorcjów |
| Strona PARP | nabory PARP | blokuje automaty; nie obchodzimy blokady, te nabory są na portalu |
| API PARP z dane.gov.pl | – | adresy nie działają, wpis nieaktualizowany od 2024 r. |
| Aktualności na starym portalu | wyniki, zmiany terminów | ważne w przyszłości, nieprzeanalizowane |

### Kompletność portalu

- Było na nim 215 naborów: 191 otwartych i 24 planowane. Wszystkie strony miały ten sam układ sekcji.
- Zawierał 72 z 76 otwartych naborów regionalnych z tabel Excel. Cztery brakujące ruszyły 8–16 grudnia, co sugeruje kilkudniowe opóźnienie publikacji.
- Oficjalny numer w standardowym formacie był na 161 z 215 stron.

### Dokumenty na stronach naborów

Liczba naborów na 215:

| Dokument | Plik | Tylko link | Sam tekst lub nic |
|---|---|---|---|
| Regulamin | 134 | 41 | 40 |
| Wzór wniosku | 133 | 29 | 53 |
| Wzór umowy | 126 | 29 | 60 |
| Kryteria | 79 | 21 | 115 |

- Plików było około 831: głównie PDF (454) i DOCX (233), ale też ZIP (65) i XLSX (64).
- Brak kryteriów w sekcji nie znaczy, że ich nie ma. W próbce 16 naborów z regulaminem w 7 znaleźliśmy je w załączniku lub ZIP-ie.
- PKD pojawiło się tylko w 1 z 16 regulaminów, więc jego brak nie powinien blokować oceny.
- Nabory planowane zwykle nie mają kompletu: regulamin był przy 9 z 24.

## 3. Problemy, które z tego wyszły

### Źródła i pobieranie

1. **Brak harmonogramu dla `call_page` i `call_document`.** Crontab w repo `deploy` uruchamia tylko `xlsx`, `portal` i `feng`.
2. **Źródło `xlsx` czyta starą domenę**, na której tabele są starsze.
3. **Portal ma zostać przeniesiony** na funduszeeuropejskie.gov.pl, bez podanej daty. Adres strony nie może być jedyną tożsamością naboru.
4. **Lista i typy beneficjentów pobierają się razem.** Sama lista to około 22 zapytania, a typy około 260, więc nie da się często sprawdzać samych nowości.
5. **Zmiana formatu może przejść niezauważona.** Gdy część tabel zmieni się z XLSX w inny format, ingest je pominie.

### Dane i model

6. **Nie wiemy, czy nabór jest kompletny.** `ops.v_missing_call_documents` pokazuje dokumenty wybrane, ale niewczytane. Nie pokaże naboru, który w ogóle nie ma regulaminu.
7. **Wzory wniosków i umów to tylko linki** w `silver.call_page_document`. Nie pobieramy ich i nie ma ich w gold.
8. **ZIP-ów nie czytamy.** Model zakłada, że jeden adres to jedna treść, a ZIP zawiera wiele plików.
9. **Program to tylko kod** w `silver.programme`. Nie ma działania jako osobnego bytu ani danych z SZOP.
10. **Historia jest częściowa.** `silver.call_change` zapisuje tytuł, terminy, kwoty i formę wsparcia. Treść strony i lista plików mają w bazie tylko stan bieżący, a wersje regulaminu nie są ze sobą powiązane.

### Nazwy

11. `silver.call` znaczy „wpis z jednego źródła”, choć nazwa mówi „nabór”. Właściwy nabór to `silver.offer`.
12. `call_number` to nasz klucz wpisu, a oficjalny numer naboru to `call_code`.
13. Działanie nazywa się raz `measure`, a raz `action`.

## 4. Co jest rozwiązane

### Działa w kodzie

- **Jeden nabór z wielu źródeł.** Wpisy łączą się po numerze, potem po linku, na końcu po programie, działaniu i terminach. Dwa różne numery nigdy się nie połączą, a id naboru jest stabilne (entity resolution).
- **Pobieranie szczegółów na zlecenie loadera.** Loader wystawia w `control/` listy stron i dokumentów, a ingest je pobiera.
- **Czytniki stron** portalu i gov.pl: fakty ze stałych miejsc i lista plików.
- **Tekst regulaminu i kryteriów** z PDF i DOCX, zapisany raz na treść.
- **Fakty z pochodzeniem.** Każdy ma poziom pewności, a fakty od modelu wymagają cytatu, który sprawdza kod.
- **Typy beneficjentów** z filtrów portalu.
- **Ręczne poprawki** błędnych faktów z pliku CSV.

### Ustalone, jeszcze nie w kodzie

- **Kroki pobierania:**
  - *program*: SZOP i wytyczne,
  - *nabór*: lista, strona, dokumenty,
  - *braki*: nie osobne źródło, tylko wyliczenie, czego naborowi brakuje.
- **Poziomy:** program → działanie → nabór. Działanie to stały rodzaj wsparcia (np. FENG 1.1 Ścieżka SMART), a nabór to jedna runda w tym działaniu.
- **Komplet** to informacje, które pozwalają dopasować nabór do firmy i napisać wygrywający wniosek.
- **Pełna historia zmian** naborów i dokumentów ma być zachowana.

Propozycja do potwierdzenia: podzielić komplet na dwa progi.
- `match_ready` (do dopasowania): termin, wielkość firmy, region, wczytany regulamin.
- `application_ready` (do wniosku): to samo oraz kryteria i wzór wniosku z załącznikami.

## 5. Jak powstaje komplet danych o naborze

1. **Lista** z portalu daje wpis: tytuł, program, terminy, link.
2. **Łączenie wpisów** z innych źródeł pod jednym `offer_id`.
3. **Strona naboru** daje tekst, fakty i listę plików. Z wpisem łączy ją adres URL.
4. **Dokumenty:** jeden regulamin i najwyżej dwa pliki kryteriów. Ze stroną łączy je adres pliku.
5. **Odczyt faktów** z połączonego tekstu wpisu, strony i dokumentów.
6. **Wybór wartości** do gold. Dla warunków udziału: pole źródła, potem dokument, potem reszta odczytów modelu.
7. **Sprawdzenie kompletności.** Tego kroku jeszcze nie ma.

Zasada: lepiej zostawić duplikat, niż skleić dwa różne nabory. Dlatego strona opisująca kilka naborów nie jest przypinana do żadnego.

Nie składamy naboru w jeden plik w ingeście. Jego części pojawiają się w różnym czasie, a o tym, co jest tym samym naborem, decyduje loader.

## 6. Plan

1. **Harmonogram** dla `call_page` i `call_document`, z dodatkowym `refresh_marts`, bo to on publikuje listy do pobrania. Kolejność: lista → odświeżenie → strony → odświeżenie → dokumenty → ekstrakcja → odświeżenie.
2. **Nowy adres źródła `xlsx`**, bez zapisywania strony z linkami, i ostrzeżenie o nowym formacie lub mniejszej liczbie plików.
3. **Porządek w nazwach**, w osobnym PR bez zmian w działaniu (propozycja niżej).
4. **Kompletność naboru** i pełna lista plików w `mart_offer` i w API.
5. **Historia** stron, list plików i wersji dokumentów.
6. **Lekka lista:** osobne, częstsze pobieranie samej listy naborów.
7. **Wzory wniosków i ZIP-y.**
8. **Działanie i SZOP.** Najpierw próba na FENG, bo nie sprawdziliśmy, czy SZOP da się niezawodnie odczytać.
9. **Dziennik zdarzeń:** nowy nabór, zmiana terminu, nowy regulamin, wyniki. Potem aktualności jako dodatkowe źródło.

Harmonogram jest pierwszy, bo zmian z okresu bez pobierania nie da się później odtworzyć.

### Propozycja nazw

| Dziś | Propozycja |
|---|---|
| `silver.call` | `silver.listing` |
| `call_number` | `listing_key` |
| `silver.call_change` | `silver.listing_change` |
| `silver.action_code()` | `silver.measure_code()` |
| rola dokumentu `criteria` | `selection_criteria` |

Zmiana nie wychodzi poza loader, ale funkcje SQL trzeba odtworzyć w nowej migracji. Nazwy `offer`, `call_code` i nazwy źródeł zostają.

Do usunięcia, po sprawdzeniu na produkcji: `mart_offers`, `mart_checklist`, `silver.document`, `silver.document_version`, `silver.announcement`, `silver.requirement`. Nie czyta ich kod aplikacji, a źródło `parp_calls` nie ma connectora w ingeście.

## 7. Otwarte pytania

1. Czy przyjmujemy nazwy `listing` i `listing_key`?
2. Czy zawężamy start do FENG, FEPW i FERS?
3. Co dokładnie wchodzi do obu progów kompletności? Czy reguła jest wspólna, czy zależy od programu?
4. Czy nabór bez regulaminu pokazujemy jako „wstępna ocena”, czy ukrywamy? Rekomendacja: pokazywać z oznaczeniem.
5. Czy nabór wskazuje wersję SZOP z dnia ogłoszenia, czy najnowszą?
6. Jak identyfikować plik wewnątrz ZIP-a i wiązać go z naborem?
