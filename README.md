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

## Call documents

Migration 025 adds one intermediate page for portal calls. The list published for `call_page` now comes from
`silver.v_call_page_fetch_target`. It includes HTTPS gov.pl articles linked in current document sections of
numbered portal pages. After the portal page lands, run another mart refresh and page pull to fetch the article.
Refresh again after ingestion to publish the PDF/DOCX targets. The proposed UTC schedules in deploy and infra include both page pulls.

The original URL stays the call's page. A shared article or a conflicting listing number cannot supply files.
For each missing role, exactly one article must have matching call numbers and suitable files. Direct files win.
Inspect `silver.v_intermediate_page` to compare `call_code` and `article_code`. A null article code means the
article is pending or the reader could not establish its number. See the [SMART example](docs/slownik.md).

The regulamin and the criteria of a call are where the binding conditions are written. The loader reads them as the
source `call_document` (migration 020):

- **Choice.** From the documents a call page lists (`silver.call_page_document`), `silver.document_role` decides
  what a link is for, by the page's section and the link's title. A notice or list of changes, an annex, the
  evaluation committee's rules and anything marked outdated are left out. `silver.v_page_document_choice` keeps a
  page's first regulamin and first two documents of criteria. Only PDF and DOCX: a ZIP or an old `.doc` has no reader.
  www.gov.pl lists every file of a call under one heading (section `materials`, migration 024), so there the start
  of the title decides: a regulamin, else the priority programme, and criteria.
- **Fetching.** After each mart refresh the loader publishes the chosen documents of open calls to
  `control/call_document_targets.json`, next to the call pages' list (`app/core/page_targets.py`). Ingest fetches each
  URL once and checks it again after 30 days, because an amended regulamin is published as a new file.
- **Reading.** The format comes from the file's bytes (`app/core/parsers/office.py`). A PDF is read with pypdf, each
  page after a marker `[s. N]`. A DOCX is read from `word/document.xml`: paragraphs, then table rows as cells joined
  by ` | `. A scan without a text layer, a PDF with a password or a damaged file is quarantined with the reason,
  never loaded empty.
- **Result.** `silver.call_document` holds each text once, under the SHA-256 of the file's bytes
  (content-addressed). Institutions upload one document once per call, each time under a new address. Ingest lands
  the same bytes from a new URL as a copy (`dedupe: content_and_url`), the loader skips it as a duplicate, and its
  entry in `ops.files` still says which content that URL serves (`silver.v_document_url`). `silver.v_call_document`
  joins the texts to the calls. `ops.v_missing_call_documents` shows chosen documents of open calls without text,
  with the last file's status.

## LLM extraction (Vertex AI)

`extract_calls` reads call texts with Gemini on Vertex AI. It is off by default (`EXTRACT_ENABLED=false`)
because every run costs money. To try it locally, run `gcloud auth application-default login`, then set
`EXTRACT_ENABLED`, `VERTEX_PROJECT_ID` and `GCLOUD_CONFIG_DIR` in `.env` (see `.env.example`), and run:

```bash
docker compose exec -it loader python -m scripts.extract_calls --limit 5
```

### Optional chapter extraction

Set `EXTRACT_CHAPTERS=true` to select `v8-chapters` (takes precedence over `EXTRACT_COMPACT`).
It requires migration 026 and a separate cache. Running extraction with Vertex AI costs money.
Preview a local file without Vertex AI or a database connection with
`python -m scripts.preview_chapters tests/fixtures/documents/regulamin.pdf --text`.
See [section selection, evidence and evaluation](docs/rozdzialy.md).

### Optional compact extraction

Migration 026 is required even if `EXTRACT_COMPACT=false` (the default). Setting it to true selects v7 and a
separate paid cache. Leave the switch off until the results have been evaluated. The following commands run offline.

```bash
python -m scripts.eval_extraction check tests/eval/gold_calls.yaml
python -m scripts.eval_extraction preview tests/eval/gold_calls.yaml
```

The label file uses `null` for unreviewed fields and `absent` for verified absence. New exports include full
source texts alongside v6 excerpts. Older exports use the frozen excerpts and print a warning in compact mode.
After review, `python -m scripts.eval_extraction score <file.yaml> --compact` calls Vertex AI and costs money.
An empty review stops before any database or model call. A failed gate exits with code 1.

The compact planner checks the full documents for explicit conditions before selecting passages. Confirmed
fields are omitted from the requested schema and merged back before replacing facts. Inspect `requested_fields`,
`source_hash`, `output` (including `method=rule`) and `rejected` in `silver.call_extraction`. The v7 cache key
includes the source hash, requested fields and selected text. Only identical successful requests can share a
cached answer. `ops.runs.details` counts skipped public-only calls, reused results and fields confirmed by rules.

### Default extraction

From prompt v6 (migration 021) the model also reads the call's regulamin and criteria:

- **Input.** `app/extraction/input.py` appends each document to the listing and page text, after a header line
  `=== Regulamin: <title> (<url>) ===`.
  - A document over its cap (60 000 characters for a regulamin, 30 000 for criteria) keeps only the windows around
    keywords on applicants, costs, places and conditions, densest first.
  - On local data this gives 140 of 399 open calls a document. A first run reads about 3.6 million input tokens,
    about 5 USD on `gemini-3.8-flash`.
- **Provenance by code.** `app/extraction/validate.py` decides how sure each fact is:
  - `document` when its quote is in the regulamin or criteria, with the document's address;
  - `llm` when the quote is in the listing or page;
  - a document fact whose number or PKD code is not in its quote also drops to `llm`.
- **New facts.**
  - Who may apply: types of `silver.beneficiary_type`, as one more list next to the portal's facets.
  - A designated applicant.
  - Company age and closed fiscal years.
  - Eligible project value.
  - Aid basis and intensity per company size.
  - Consortium and partners.
  - R&D and TRL.
  - Smart specialisations.
  - Project dates.
  - Cost types (`silver.call_cost_type`).
  - Places narrower than a voivodeship (`silver.call_area`, by name until TERYT is loaded).
- **Gold.**
  - Criteria from a document are hard (`gold.mart_criterion` carries `evidence` and `document_url`).
  - A source's own column still wins over a document. `ops.v_fact_conflicts` lists where the two disagree.
  - Keep `DOCUMENT_FACTS_HARD=false` until the document report and matching on reviewed company–call pairs
    have been checked. The initial evaluation threshold is 95% precision and recall with at least five positive
    calls and five calls with predictions per gated field. This minimum alone cannot establish reliability.
  - The gold set is `tests/eval/gold_calls.yaml`: 42 open calls taken from production listings (17 of them
    with a regulamin or criteria in the model input), next to their frozen model input. It waits for its
    labels; `python -m scripts.eval_extraction check tests/eval/gold_calls.yaml` shows the progress.

## Corrections by hand

A wrong fact is corrected with a file, the one manual step the pipeline allows. Upload a CSV to
`landing/corrections/`:

```csv
call;code;action;operator;value_text;value_num;value_num_to;note
FENG.01.01-IP.01-004/26;SIZE;set;in;micro;;;regulamin § 3: only micro firms
FENG.01.01-IP.01-004/26;SIZE;set;in;small;;;
FEPD.02.12-IZ.00-001/26;REGION;block;;;;;the model read the applicant's seat as the place of the project
```

- Use semicolons and UTF-8 (a BOM is fine, as Excel saves it). Numbers may use a decimal comma.
- `block` removes the code from the call's offer whatever its confidence.
- `set` replaces every other value of the code. It is a hard `column` fact with `value_origin = 'correction'` and
  the note as `evidence`.
- Each file is the whole list. A row missing from the next file stops counting.
- `call` is the official call number or the loader's `call_number`. The correction counts for the whole offer.
- `gold.mart_criterion` applies the corrections. REGION is also applied in `gold.mart_offer`, with
  `regions_confidence = 'correction'`.
- `ops.v_unmatched_corrections` lists rows whose call the loader does not know.

```bash
docker compose exec -it loader python -m scripts.upload_to_landing corrections.csv --source corrections
```

## Reference data

Migration 023 adds the data that turns place names and aid rules into something a matcher can compare.

- **TERYT** (source `teryt`). Download "TERC urzędowy" from eteryt.stat.gov.pl ("Pobieranie plików"), unpack the
  CSV and upload it once a year:

  ```bash
  docker compose exec -it loader python -m scripts.upload_to_landing TERC_Urzedowy_2027-01-01.csv --source teryt
  ```

  A file that keeps less than 95% of the units in force is quarantined, so a cut file cannot retire the register.
- **Seeded with their sources:**
  - NUTS regions and subregions, with the county → subregion map from Eurostat's LAU–NUTS table;
  - areas as TERYT code prefixes: NUTS regions and Eastern Poland (`silver.in_area`);
  - the regional aid map 2022–2027 (Dz.U. 2026 poz. 1117): `silver.aid_intensity('1001042', 'small')` gives 70;
  - the national smart specialisations (KIS).
- **Places named by calls.** `silver.v_call_area_unit` resolves the model's places to TERYT units when exactly one
  unit fits. `ops.v_unresolved_areas` lists the rest. `/offers` carries `areas[].units`.
- **API:**
  - `GET /dictionaries/teryt?q=kleszcz&level=municipality`
  - `GET /dictionaries/teryt/1001042`: subregion, areas and aid by company size
  - `GET /dictionaries/specialisations`
  - `GET /dictionaries/cost-types`
- **Parser drift.** `refresh_marts` logs a warning per site whose reader missed required fields.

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
