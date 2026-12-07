CREATE TABLE bronze.parp_calls_manifest (
    _file_id     bigint      NOT NULL REFERENCES ops.files (id),
    _row_num     integer     NOT NULL,
    _ingested_at timestamptz NOT NULL DEFAULT now(),
    payload      jsonb       NOT NULL,
    PRIMARY KEY (_ingested_at, _file_id, _row_num)
) PARTITION BY RANGE (_ingested_at);
CREATE TABLE bronze.parp_calls_manifest_default PARTITION OF bronze.parp_calls_manifest DEFAULT;

CREATE TABLE silver.institution (
    code   text PRIMARY KEY,
    name text NOT NULL,
    nip   text
);
INSERT INTO silver.institution (code, name) VALUES ('PARP', 'Polska Agencja Rozwoju Przedsiębiorczości');

CREATE TABLE silver.call (
    call_number      text PRIMARY KEY,
    institution_code    text NOT NULL REFERENCES silver.institution,
    source            text NOT NULL,
    slug              text,
    documentation_id   integer,
    url               text NOT NULL,
    title             text NOT NULL,
    program           text,
    measure         text,
    opens_at          timestamptz,
    closes_at          timestamptz,
    budget_pln        numeric(16,2),
    min_eligible_cost_pln    numeric(16,2),
    max_grant_pln  numeric(16,2),
    aid_intensity_min  numeric(5,2),
    aid_intensity_max  numeric(5,2),
    audience          text[],
    area            text,
    support_form    text,
    last_run_id    text NOT NULL,
    last_seen_at timestamptz NOT NULL,
    html_gcs_path     text,
    _file_id          bigint NOT NULL REFERENCES ops.files (id),
    _row_hash         text NOT NULL,
    _updated_at       timestamptz NOT NULL DEFAULT now(),
    CHECK (closes_at >= opens_at)
);

CREATE VIEW silver.v_call AS
SELECT *,
       CASE
           WHEN now() < opens_at THEN 'announced'
           WHEN now() > closes_at THEN 'closed'
           WHEN opens_at IS NOT NULL THEN 'open'
       END AS status
FROM silver.call;

CREATE TABLE silver.document (
    call_number    text NOT NULL REFERENCES silver.call,
    section          text NOT NULL,
    title           text NOT NULL,
    doc_type        text,
    current_url    text NOT NULL,
    current_sha256 char(64),
    download_status text NOT NULL,
    error            text,
    is_active       boolean NOT NULL DEFAULT true,
    first_seen_at   timestamptz NOT NULL,
    last_seen_at    timestamptz NOT NULL,
    _row_hash       text NOT NULL,
    PRIMARY KEY (call_number, section, title)
);

CREATE TABLE silver.document_version (
    call_number text NOT NULL,
    section       text NOT NULL,
    title        text NOT NULL,
    sha256       char(64) NOT NULL,
    url          text NOT NULL,
    content_type text,
    size_bytes    bigint,
    gcs_path     text NOT NULL,
    valid_from   timestamptz NOT NULL,
    valid_to     timestamptz,
    PRIMARY KEY (call_number, section, title, sha256),
    FOREIGN KEY (call_number, section, title) REFERENCES silver.document
);
CREATE UNIQUE INDEX ON silver.document_version (call_number, section, title) WHERE valid_to IS NULL;

CREATE TABLE silver.announcement (
    call_number  text NOT NULL REFERENCES silver.call,
    url           text NOT NULL,
    published_on  date,
    title         text NOT NULL,
    first_seen_at timestamptz NOT NULL,
    PRIMARY KEY (call_number, url)
);
