# Loader

FastAPI + SQLAlchemy + PostgreSQL. Reads files from the GCS landing zone (Pub/Sub notifications), loads them
through bronze → silver → gold, and serves the result at `GET /offers`. Runs locally with emulators and on GCP
on `vm-loader`.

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

## Commands (Cloud Scheduler)

On GCP, Cloud Scheduler publishes `{"cmd": "refresh_marts"}` and `{"cmd": "extract_calls"}` every 6 hours.
Locally, send one by hand:

```bash
docker compose exec -it loader python -m scripts.send_command refresh_marts
```

## One offer per call

The same call often comes from several sources: the FENG schedule, the national table, the funds portal. Every
`refresh_marts` first resolves the offers (`app/core/offer_resolution.py`). Listings become one offer when they share
a call number or a link, or when they match on all of these, with no other candidate on either side:

- programme;
- action;
- institution;
- deadlines within three days.

Two listings with different call numbers never merge. An offer merged into another keeps answering under its old id:
`GET /offers/{id}` returns the offer it joined, and `GET /offers/aliases?ids=…` lists such ids for clients that store
them. The refresh records the counts in `ops.runs.details.offers`. To see which listings match:

```bash
docker compose exec -it postgres psql -U loader -d loader -c "SELECT * FROM silver.v_call_match"
```

## Who may apply

Applicant types are facts with a confidence, mapped to a fixed list (`silver.beneficiary_type`):

- **Funds portal lists.** Ingest searches the portal once per beneficiary type and lands each result list whole (facet
  harvesting). `silver.call_facet` keeps which lists a call is on.
- **Aliases.** `silver.beneficiary_alias` maps the portal's ids to the list. A value without an alias decides nothing
  and shows in `ops.v_unmapped_beneficiaries`.
- **Call pages.** A site whose call pages share a template has a reader of its own (`app/core/parsers/sites/`, hosts
  assigned in `contracts/call_page.yaml`). It takes facts from the template's fixed places into
  `silver.call_page_fact` and the listed documents into `silver.call_page_document`. The generic page text does not
  change.

The portal tags calls by hand, sometimes wrongly. A list therefore excludes a company for certain (hard) only when the
call's own page agrees (`silver.page_verdict`):

- For a list of public bodies, the page's "who may apply" section names no company and no group a company may be
  part of, such as providers of public services, health care, partnerships or social housing companies.
- For a list of sizes, the page names only the sizes the list admits and no other companies, such as water companies
  of any size.

Until the page lands, or when it names such a group, the list only warns. A page that contradicts the list removes the
fact. A list whose only types may or may not be companies claims nothing. To see contradictions, and pages whose
template a reader no longer recognises:

```bash
docker compose exec -it postgres psql -U loader -d loader -c "SELECT * FROM ops.v_beneficiary_conflicts"
docker compose exec -it postgres psql -U loader -d loader -c "SELECT * FROM ops.v_parser_drift"
```

To load the files of a local ingest run (`SINK=local`) with the metadata ingest set, pass the sidecar:

```bash
docker compose exec -it loader python -m scripts.upload_to_landing landing/portal/x.html --source portal --meta landing/portal/x.html.meta.json
```

## LLM extraction (Vertex AI)

`extract_calls` reads call texts with Gemini on Vertex AI. It is off by default (`EXTRACT_ENABLED=false`)
because every run costs money. To try it locally, run `gcloud auth application-default login`, then set
`EXTRACT_ENABLED`, `VERTEX_PROJECT_ID` and `GCLOUD_CONFIG_DIR` in `.env` (see `.env.example`), and run:

```bash
docker compose exec -it loader python -m scripts.extract_calls --limit 5
```

## Fact coverage and replay

How many live offers have each fact the matching needs, per source, and the change since a saved snapshot
(`ops.fact_coverage`):

```bash
docker compose exec -it loader python -m scripts.coverage_report --save before-my-change
docker compose exec -it loader python -m scripts.coverage_report --compare before-my-change
```

A contract change reaches only files loaded after it. To rebuild silver with the current contracts from what was
already loaded (bronze), or by parsing the landed files again, then refresh the marts:

```bash
docker compose exec -it loader python -m scripts.replay --source sedia
docker compose exec -it loader python -m scripts.replay --source xlsx --reparse --raw-dir tests/fixtures
docker compose exec -it loader python -m scripts.refresh_marts
```

## Deployment

A push to `main` builds the image and deploys it to `vm-loader` (`.github/workflows/deploy.yml`, which uses the
shared workflow from the `deploy` repo). The production compose file and settings such as `EXTRACT_ENABLED`
live in `deploy/loader/compose.yaml`; resource names come from Terraform in `infra`.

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
