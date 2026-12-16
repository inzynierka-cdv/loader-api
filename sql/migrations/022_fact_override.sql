-- Corrections by hand (source `corrections`, contracts/corrections.yaml): a person who found a fact wrong uploads a CSV
-- to the landing zone, the only manual step the pipeline allows. Each file is the whole list (snapshot): a row missing
-- from the next file stops counting.
--   block: no source and no model states the criterion code for the call's offer;
--   set:   this value instead of every other, with confidence 'column' (a person read the documents).
-- Gold applies them before it chooses the best fact (gold.mart_criterion; REGION also in gold.mart_offer).

SELECT ops.create_raw_table('corrections');

CREATE TABLE silver.fact_override (
    -- One list today ('corrections'); the scope of the snapshot
    list          text        NOT NULL,
    -- Hash of the row's values: a row is its content
    row_key       text        NOT NULL,
    -- The call's official number or the loader's call_number
    call          text        NOT NULL,
    code          text        NOT NULL CHECK (code ~ '^[A-Z_]+$'),
    action        text        NOT NULL CHECK (action IN ('set', 'block')),
    operator      text        CHECK (operator IN ('eq', 'lte', 'gte', 'between', 'in', 'not_in', 'flag')),
    value_text    text,
    value_num     numeric,
    value_num_to  numeric,
    note          text,
    is_active     boolean     NOT NULL DEFAULT true,
    first_seen_at timestamptz NOT NULL,
    last_seen_at  timestamptz NOT NULL,
    _file_id      bigint,
    PRIMARY KEY (list, row_key),
    CHECK (action = 'block' OR operator IS NOT NULL)
);

-- The corrections in force, on the offers of the calls they name. A call named by its number reaches every listing
-- with that number; a correction counts for the whole offer, so another listing of it cannot bring the fact back.
-- call_number is the offer's first listing, the same for every correction of the offer: gold takes a code's values
-- from one listing, so corrections that name two listings of one offer still add up.
CREATE VIEW silver.v_fact_override AS
SELECT DISTINCT ON (c.offer_id, o.row_key)
       c.offer_id, a.call_number, o.code, o.action, o.operator, o.value_text, o.value_num, o.value_num_to, o.note
FROM silver.fact_override o
JOIN silver.call c ON (c.call_code = o.call OR c.call_number = o.call) AND c.offer_id IS NOT NULL
CROSS JOIN LATERAL (SELECT min(x.call_number) AS call_number FROM silver.call x WHERE x.offer_id = c.offer_id) a
WHERE o.is_active
ORDER BY c.offer_id, o.row_key;

-- Corrections that name no call the loader knows: a typo, or a call not loaded yet
CREATE VIEW ops.v_unmatched_corrections AS
SELECT o.call, o.code, o.action, o.note
FROM silver.fact_override o
WHERE o.is_active
  AND NOT EXISTS (SELECT 1 FROM silver.call c WHERE c.call_code = o.call OR c.call_number = o.call);
