# Ekstrakcja z całych rozdziałów

Wariant `v8-chapters` pozwala sprawdzić, czy model poprawnie rozpoznaje zakres warunku. Przykładowo zdanie o 15% wkładu własnego może dotyczyć tylko dużych firm. Do rozstrzygnięcia potrzebny jest również nagłówek, lista wyjątków i treść przywołanych paragrafów.

## Podgląd bez Gemini

Z katalogu loadera, w środowisku z jego zależnościami, uruchom poniższe polecenia. Nie łączą się z bazą ani z chmurą.

```bash
python -m scripts.preview_chapters tests/fixtures/documents/regulamin.pdf
python -m scripts.preview_chapters tests/fixtures/documents/regulamin.docx --text
```

Znak `+` oznacza zachowaną sekcję, a `-` pominiętą. Kolejne kolumny podają pierwszy wiersz w tekście parsera, długość i nagłówek. Z opcją `--text` na standardowe wyjście trafia tekst dla modelu, a lista sekcji na stderr. Podgląd traktuje plik jako samodzielny regulamin.

## Jak działa tryb

Włącz go przez `EXTRACT_CHAPTERS=true` w środowisku loadera. Domyślnie jest wyłączony. Ma pierwszeństwo przed `EXTRACT_COMPACT`. Wymaga migracji 026 oraz włączonej ekstrakcji do płatnych wywołań Vertex AI. Zmiana trybu oznacza osobny cache i może ponowić płatne wywołania. Udany zapis zastępuje poprzednie fakty ekstrakcji. Porównania wykonuj na bazie testowej.

1. [Planer](../app/extraction/chapters.py) otrzymuje pełny tekst z parsera PDF/DOCX. W każdym dokumencie rozpoznaje jeden poziom podziału, kolejno rozdziały, paragrafy lub numerowane nagłówki. Podpunkty, tabele, definicje i wyjątki pozostają w kontekście. Bez rozpoznanej struktury zachowuje cały dokument.
2. Domyślnie zachowuje każdą sekcję. Pomija wybrane rozdziały proceduralne, chyba że wykrywa sygnał warunku lub wyjątku. Dołącza rozpoznane odwołania do rozdziałów i paragrafów w tym samym dokumencie. Przy niejednoznacznym celu odwołania może zachować całość. Nie pobiera zewnętrznych aktów prawnych ani załączników. PDF z nietypową numeracją, błędną kolejnością kolumn lub uszkodzoną warstwą tekstową może nadal zostać źle podzielony.
3. Dla jednego naboru [klient](../app/extraction/client.py) wysyła jedno wspólne zapytanie o wszystkie pola z opisem i wybranymi sekcjami regulaminu oraz kryteriów. Reguły v7 nie pomijają tu pól ani naborów. Nie ma cięcia po limicie znaków, więc przy długich dokumentach trzeba uwzględnić koszt i limit kontekstu modelu.
4. Instrukcja wymaga wpisania niepewnych lub sprzecznych pól do `uncertain_fields`. To ocena modelu, która może być błędna. Loader odrzuca te pola z powodem `uncertain_context`. Sprawdza cytaty i odrzuca niejednoznaczną lokalizację jako `ambiguous_section`. Dla cytatu z dokumentu zapisuje w `silver.call_extraction.output` adres, nagłówek, numer wiersza początku sekcji, paragraf jeśli udało się go ustalić i `review_required`. Numer wiersza odnosi się do tekstu po parsowaniu.
5. Kryteria pochodzące z tej ekstrakcji pozostają miękkie. Kod nie wylicza zastępczego wkładu własnego przez odjęcie procentu dofinansowania od 100. Przy nieudanym wywołaniu dotychczasowe fakty w bazie pozostają bez zmian, w tym ewentualne wcześniejsze kryteria twarde.

## Jak ocenić skuteczność

Na oryginalnym PDF z Łódzkiego rozdział 8 zawiera zarówno 15 mln zł całkowitej alokacji, jak i 833 333,33 zł z budżetu państwa. Test wymaga obecności obu liczb w tym samym rozdziale. Stary wybór akapitów gubił pierwszą. To potwierdza dostępność dowodu, a nie poprawność odpowiedzi Gemini.

Dla tych samych pełnych źródeł porównaj v7, rozdziały i pełny tekst. Osobno zmierz odsetek zachowanych cytatów wraz z wyjątkami, poprawność wartości i grupy docelowej, liczbę błędnie wykluczonych firm oraz tokeny i koszt na nabór. Zamrożone skróty v6 nie pozwalają ocenić, co stracono wcześniej. Przygotuj ręczne etykiety, w tym konflikt regulaminu z kryteriami, różne stawki dla grup firm, wyjątek w innym paragrafie i wielostronicową tabelę.

## Przechowywanie i dalsza lektura

Na obecnym etapie loader zna dokumenty przypisane do naboru. Zachowaj oryginał w GCS, tekst w `silver.call_document` i wyniki z wersją ekstrakcji w PostgreSQL. Przy potrzebie odtwarzania historycznych cytatów warto dodać osobny indeks sekcji z identyfikatorem wersji pliku, skrótem treści, ścieżką nagłówków i zakresem wierszy. Obecny tryb oblicza sekcje w pamięci, bez nowej tabeli.

- [Docling, Hierarchical Chunker](https://docling-project.github.io/docling/concepts/chunking/#hierarchical-chunker) wykorzystuje strukturę dokumentu i metadane nagłówków. Warto porównać jakość odczytu tabel i podziału z naszym parserem tekstowym.
- [Google LangExtract](https://github.com/google/langextract) pokazuje, jak wiązać wyciągnięte dane z miejscem w źródle. Taki widok ułatwi ręczną kontrolę cytatów.
- [PostgreSQL Full Text Search](https://www.postgresql.org/docs/current/textsearch-controls.html#TEXTSEARCH-RANKING) daje wyszukiwanie tekstowe z wagami i bliskością słów. To dobry punkt odniesienia do wyszukiwania po wielu dokumentach. Sprawdź odmianę polskich słów na własnym korpusie.
- [Retrieve & Re-Rank](https://www.sbert.net/examples/sentence_transformer/applications/retrieve_rerank/README.html) opisuje dobór kandydatów i ich ponowną ocenę względem pytania. Warto sprawdzić, czy podobieństwo semantyczne odzyska pominięte parafrazy.
- [pgvector i wyszukiwanie hybrydowe](https://github.com/pgvector/pgvector#hybrid-search) pozwalają połączyć embeddingi z wyszukiwaniem tekstowym w PostgreSQL. Ewentualny indeks wektorowy powinien wskazywać źródło i wersję sekcji. Podobieństwo nie potwierdza, do której grupy odnosi się warunek.
