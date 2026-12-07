CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;

CREATE TABLE ops.sources (
    name            text PRIMARY KEY,
    contract_path   text NOT NULL,
    contract_sha256 char(64) NOT NULL,
    raw_table       text,
    passthrough     boolean NOT NULL,
    registered_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ops.files (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source          text NOT NULL,
    bucket          text NOT NULL,
    path            text NOT NULL,
    generation      text NOT NULL,
    sha256          char(64),
    contract_sha256 char(64),
    status          text NOT NULL DEFAULT 'RECEIVED'
        CHECK (status IN ('RECEIVED', 'CORE_MERGED', 'PUBLISHED', 'SKIPPED_DUPLICATE', 'QUARANTINED', 'FAILED')),
    error           text,
    received_at     timestamptz NOT NULL DEFAULT now(),
    merged_at       timestamptz,
    UNIQUE (path, generation)
);
CREATE INDEX ON ops.files (sha256);
