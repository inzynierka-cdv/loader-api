-- A listing's own identity, next to call_number (step P0.3 of docs/plan-refaktor-silver.md). This migration only adds:
-- no existing column, key, view or trigger changes, and nothing writes the new tables yet. A later migration moves the
-- primary and foreign keys from call_number to call_id.
--
-- call_number is hashed from a few columns in some contracts, so two calls that agree on them share it. call_id is a
-- surrogate key: given once and never computed from what a record says. app/core/call_identity.py finds the listing a
-- record continues, and the tables below keep what it saw and why it decided so.

ALTER TABLE silver.call ADD COLUMN call_id bigint GENERATED ALWAYS AS IDENTITY;
ALTER TABLE silver.call ADD CONSTRAINT call_call_id_key UNIQUE (call_id);

-- One row per record of a file, written before records are collapsed. Its place (file, batch, record, item) is its
-- identity, so reading the same batch again finds the same rows.
CREATE TABLE silver.call_observation (
    observation_id bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source         text        NOT NULL,
    _file_id       bigint      NOT NULL REFERENCES ops.files (id),
    -- _ingested_at of the file's rows in bronze: a reparse is a new batch of the same file
    batch          timestamptz NOT NULL,
    record_num     integer     NOT NULL,
    -- Position inside the record, for a source whose record holds several calls
    item_num       integer     NOT NULL DEFAULT 1,
    -- The key the contract builds, shared by every call that collides under it
    call_number    text        NOT NULL,
    -- Hash of the record without its place in the file (record_fingerprint)
    fingerprint    text        NOT NULL,
    -- NULL once the listing is deleted: what was seen stays
    call_id        bigint      REFERENCES silver.call (call_id) ON DELETE SET NULL,
    rule           text        NOT NULL
        CHECK (rule IN ('decision', 'record', 'identifier', 'link', 'attributes', 'new')),
    -- Listings it could have continued when the evidence fitted several
    candidates     bigint[]    NOT NULL DEFAULT '{}',
    observed_at    timestamptz NOT NULL,
    UNIQUE (_file_id, batch, record_num, item_num)
);
CREATE INDEX ON silver.call_observation (source, fingerprint);
CREATE INDEX ON silver.call_observation (call_id);

-- Every id a listing was ever known by. Not unique by value on purpose: one old call_number may name several listings.
CREATE TABLE silver.call_identifier (
    source        text        NOT NULL,
    -- call_number (the old key), call_code (the official number) or source_id (identity.id of the contract)
    scheme        text        NOT NULL CHECK (scheme IN ('call_number', 'call_code', 'source_id')),
    value         text        NOT NULL,
    call_id       bigint      NOT NULL REFERENCES silver.call (call_id) ON DELETE CASCADE,
    first_seen_at timestamptz NOT NULL,
    last_seen_at  timestamptz NOT NULL,
    PRIMARY KEY (source, scheme, value, call_id)
);
CREATE INDEX ON silver.call_identifier (call_id);

-- What a person decided about a record the rules could not place. It outranks every rule, so the next run keeps it.
CREATE TABLE silver.call_match_decision (
    source      text        NOT NULL,
    fingerprint text        NOT NULL,
    -- same: it continues call_id; separate: it is a listing of its own
    action      text        NOT NULL CHECK (action IN ('same', 'separate')),
    -- No cascade: deleting the listing must not silently drop the decision
    call_id     bigint      REFERENCES silver.call (call_id),
    note        text        NOT NULL,
    decided_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source, fingerprint),
    CHECK ((action = 'same') = (call_id IS NOT NULL))
);

-- New listings that might continue an older one, waiting for a decision
CREATE VIEW ops.v_ambiguous_calls AS
SELECT DISTINCT ON (o.source, o.fingerprint)
       o.source, o.fingerprint, o.call_number, o.call_id, o.candidates, o._file_id, o.record_num, o.observed_at
FROM silver.call_observation o
WHERE o.rule = 'new'
  AND cardinality(o.candidates) > 0
  AND NOT EXISTS (
      SELECT 1 FROM silver.call_match_decision d WHERE d.source = o.source AND d.fingerprint = o.fingerprint
  )
ORDER BY o.source, o.fingerprint, o.observed_at DESC, o.observation_id DESC;

-- What became of each listing and offer of v1 in the rebuilt silver. No foreign keys: it outlives both sides.
CREATE TABLE ops.call_migration_map (
    id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source         text        NOT NULL,
    -- NULL for a call v1 had lost (0 -> 1)
    v1_call_number text,
    v1_offer_id    bigint,
    -- NULL for a listing with no successor (1 -> 0)
    call_id        bigint,
    offer_id       bigint,
    outcome        text        NOT NULL CHECK (outcome IN ('kept', 'merged', 'split', 'recovered', 'dropped', 'unclear')),
    rule           text        NOT NULL,
    evidence       jsonb       NOT NULL DEFAULT '{}',
    decided_at     timestamptz NOT NULL DEFAULT now(),
    CHECK (v1_call_number IS NOT NULL OR call_id IS NOT NULL)
);
CREATE INDEX ON ops.call_migration_map (v1_call_number);
CREATE INDEX ON ops.call_migration_map (v1_offer_id);

-- Files a rebuild has finished. Written in the file's own transaction, so an interrupted rebuild resumes after the last
-- committed one.
CREATE TABLE ops.rebuild_progress (
    rebuild     text        NOT NULL,
    source      text        NOT NULL,
    file_id     bigint      NOT NULL REFERENCES ops.files (id),
    batch       timestamptz NOT NULL,
    finished_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (rebuild, file_id)
);
