# Loader

FastAPI + SQLAlchemy + PostgreSQL. Local development only for now.

## Run

```bash
cp .env.example .env
docker compose up --build
```

- App: http://localhost:8000
- API docs: http://localhost:8000/docs
- Postgres: `localhost:5432` (credentials in `.env`)

The project directory is mounted in the container as `/app` and uvicorn runs with `--reload`,
so code changes show up immediately. After changing `requirements.txt`, rebuild the image:
`docker compose up --build`.

## Emulators and file processing

Pub/Sub and GCS emulators run locally and do not keep state. The `init-emulators` service
creates the topic, subscription, and bucket on every `docker compose up`. The `migrate`
service applies SQL migrations. After restarting only the emulators, run:

```bash
docker compose run --rm init-emulators
```

Upload a file into `landing/` and publish the event:

```bash
docker compose exec -it loader python -m scripts.upload_to_landing tests/fixtures/parp_calls_smart_path.json
```

Watch `docker compose logs loader` and the tables `ops.files`, `bronze.*`, and `silver.*`.

## Tests

```bash
docker compose exec -it loader pytest
```

Tests use the local database and roll back their changes.

## Shell in the container

```bash
docker compose exec -it loader bash
```

The shell starts as user `app`. Set `APP_UID` and `APP_GID` in `.env` to your host user
(`id -u` and `id -g`) so files created in the container stay owned by you. Rebuild the image
after changing those values.
