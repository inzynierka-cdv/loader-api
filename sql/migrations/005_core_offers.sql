-- silver.call was built for PARP manifests. The other grant sources share it, so the PARP-only
-- assumptions go: the institution is a free name unless the source knows the code.
ALTER TABLE silver.call ALTER COLUMN institution_code DROP NOT NULL;

ALTER TABLE silver.call
    ADD COLUMN external_id       text,
    ADD COLUMN institution_name    text,
    ADD COLUMN region              text,
    ADD COLUMN call_type          text,
    ADD COLUMN source_status       text,
    ADD COLUMN description                text,
    ADD COLUMN amount_min           numeric(18,2),
    ADD COLUMN amount_max           numeric(18,2),
    ADD COLUMN currency              char(3) NOT NULL DEFAULT 'PLN',
    -- Only a quarter was given (`IV kwartał 2026`); opens_at and closes_at are the edges of that quarter
    ADD COLUMN approximate_deadline  boolean NOT NULL DEFAULT false,
    -- NULL means the source does not say. for_sme_origin tells whether the value is a source filter,
    -- a column of the source or a guess.
    ADD COLUMN for_sme             boolean,
    ADD COLUMN for_sme_origin      text CHECK (for_sme_origin IN ('source_filter', 'column', 'heuristic')),
    -- Canonical link, the key for finding the same call in more than one source
    ADD COLUMN canonical_url      text;

CREATE INDEX ON silver.call (canonical_url) WHERE canonical_url IS NOT NULL;
CREATE INDEX ON silver.call (source);

CREATE TABLE silver.tender (
    source                  text        NOT NULL,
    notice_number        text        NOT NULL,
    bzp_number               text,
    title                   text        NOT NULL,
    notice_type          text,
    order_kind       text,
    buyer_name       text,
    buyer_nip         char(10),
    buyer_city      text,
    buyer_voivodeship text,
    buyer_country        text,
    cpv_codes                text[],
    main_cpv              text,
    performance_places       text[],
    published_at         timestamptz,
    submission_deadline  timestamptz,
    url                     text,
    last_run_id          text        NOT NULL,
    last_seen_at       timestamptz NOT NULL,
    _file_id                bigint      NOT NULL REFERENCES ops.files (id),
    _row_hash               text        NOT NULL,
    _updated_at             timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source, notice_number)
);
CREATE INDEX ON silver.tender (submission_deadline);
CREATE INDEX ON silver.tender USING brin (published_at);
