-- Status of a file that only has to reach raw (contract with `passthrough: true`)
ALTER TABLE ops.files DROP CONSTRAINT files_status_check;
ALTER TABLE ops.files ADD CONSTRAINT files_status_check CHECK (
    status IN ('RECEIVED', 'RAW_LOADED', 'CORE_MERGED', 'PUBLISHED', 'SKIPPED_DUPLICATE', 'QUARANTINED', 'FAILED')
);

ALTER TABLE ops.files
    ADD COLUMN rows_parsed     integer,
    ADD COLUMN rows_rejected   integer,
    -- Custom metadata of the GCS object, as set by ingest: source, run_id, sha256, dataset, source_url, ...
    ADD COLUMN object_metadata jsonb,
    -- When the object was created in the bucket (the moment ingest landed it)
    ADD COLUMN landed_at       timestamptz;

CREATE TABLE ops.rejected_rows (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_id     bigint      NOT NULL REFERENCES ops.files (id),
    table_name  text        NOT NULL,
    row_num     integer     NOT NULL,
    reason      text        NOT NULL,
    payload     jsonb,
    rejected_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON ops.rejected_rows (file_id);

CREATE TABLE ops.runs (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind        text        NOT NULL,
    status      text        NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED', 'SKIPPED')),
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    details     jsonb
);
CREATE INDEX ON ops.runs (kind, started_at DESC);

CREATE SCHEMA IF NOT EXISTS gold;

-- Every raw table has the same shape: the record as jsonb plus where it came from
CREATE FUNCTION ops.create_raw_table(table_name text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    EXECUTE 'CREATE TABLE bronze.' || quote_ident(table_name) || ' ('
        || '_file_id bigint NOT NULL REFERENCES ops.files (id), '
        || '_row_num integer NOT NULL, '
        || '_ingested_at timestamptz NOT NULL DEFAULT now(), '
        || 'payload jsonb NOT NULL, '
        || 'PRIMARY KEY (_ingested_at, _file_id, _row_num)'
        || ') PARTITION BY RANGE (_ingested_at)';
    EXECUTE 'CREATE TABLE bronze.' || quote_ident(table_name || '_default')
        || ' PARTITION OF bronze.' || quote_ident(table_name) || ' DEFAULT';
    EXECUTE 'CREATE INDEX ON bronze.' || quote_ident(table_name) || ' (_file_id)';
END
$$;
