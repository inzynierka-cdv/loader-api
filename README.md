# Loader API

FastAPI + SQLAlchemy + PostgreSQL. Na razie tylko konfiguracja do lokalnego developmentu.

## Uruchomienie

```bash
cp .env.example .env
docker compose up --build
```

- API: http://localhost:8000
- Dokumentacja: http://localhost:8000/docs
- Postgres: `localhost:5432` (dane logowania w `.env`)

Katalog projektu jest zamontowany w kontenerze jako `/app`, a uvicorn działa z `--reload`,
więc zmiany w kodzie są widoczne od razu. Po zmianie `requirements.txt` przebuduj obraz:
`docker compose up --build`.

## Wejście do kontenera

```bash
docker compose exec -it api bash
```

Powłoka startuje jako użytkownik `app`. Jego UID/GID ustawiają `APP_UID` i `APP_GID` w `.env`
(powinny odpowiadać wynikom `id -u` i `id -g`), dzięki czemu pliki tworzone w kontenerze
należą do Ciebie na hoście. Po zmianie tych wartości przebuduj obraz.
