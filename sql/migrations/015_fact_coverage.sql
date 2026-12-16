-- Snapshots of how many live offers have each fact the matcher needs (python -m scripts.coverage_report --save LABEL).
-- A change to a contract, parser or prompt is measured before and after it, and the 'before' state is gone once
-- silver has been rebuilt, so it is kept here. The query itself lives in app/core/coverage.py, not in a view: the
-- marts it reads are dropped and created again whenever their file changes, and a view on them would block that.
CREATE TABLE ops.fact_coverage (
    label    text        NOT NULL,
    -- Source of the offer's winning listing; 'all' is the total over every source
    source   text        NOT NULL,
    fact     text        NOT NULL,
    offers   integer     NOT NULL,
    known    integer     NOT NULL,
    -- Offers where the fact may exclude a company (stated, not read by a model); NULL for facts that only rank
    hard     integer,
    taken_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (label, source, fact)
);
