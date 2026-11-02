# Loader

FastAPI + SQLAlchemy + PostgreSQL. Na razie tylko konfiguracja do lokalnego developmentu.

## Uruchomienie

```bash
cp .env.example .env
docker compose up --build
```

- Aplikacja: http://localhost:8000
- Dokumentacja: http://localhost:8000/docs
- Postgres: `localhost:5432` (dane logowania w `.env`)

Katalog projektu jest zamontowany w kontenerze jako `/app`, a uvicorn działa z `--reload`,
więc zmiany w kodzie są widoczne od razu. Po zmianie `requirements.txt` przebuduj obraz:
`docker compose up --build`.

## Emulatory i przetwarzanie plików

Lokalnie działają emulatory Pub/Sub i GCS, bez trwałego stanu. Temat, subskrypcję i bucket tworzy serwis `init-emulators` przy każdym `docker compose up`, a migracje uruchamia serwis `migrate`. Po restarcie samych emulatorów uruchom:

```bash
docker compose run --rm init-emulators
```

Wrzucenie pliku do `landing/` i opublikowanie zdarzenia:

```bash
docker compose exec -it loader python -m scripts.upload_to_landing tests/fixtures/parp_nabory_sciezka_smart.json
```

Wynik zobaczysz w `docker compose logs loader` oraz w tabelach `ops.files`, `raw.*` i `core.*`.

## Testy

```bash
docker compose exec -it loader pytest
```

Testy działają na lokalnej bazie i wycofują swoje zmiany.

## Wejście do kontenera

```bash
docker compose exec -it loader bash
```

Powłoka startuje jako użytkownik `app`. Jego UID/GID ustawiają `APP_UID` i `APP_GID` w `.env`
(powinny odpowiadać wynikom `id -u` i `id -g`), dzięki czemu pliki tworzone w kontenerze
należą do Ciebie na hoście. Po zmianie tych wartości przebuduj obraz.
