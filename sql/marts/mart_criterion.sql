-- One row per offer, criterion code and value. For each code one (call, confidence) pair wins:
-- a stated fact (source filter, column, document) beats a derived one (model, regex) from any source;
-- then the source order decides, and within one call the model beats the regex.
-- A code that nobody states is absent: the application reads that as unknown, not as passed.
-- Next to the listings' own criteria come the size facts that lists of applicant types imply
-- (silver.v_beneficiary_size, e.g. the funds portal's beneficiary filter). When a call states its size both ways
-- with the same confidence, the list of types wins: the listing's flag or audience text says less.
DROP MATERIALIZED VIEW IF EXISTS gold.mart_criterion;

CREATE MATERIALIZED VIEW gold.mart_criterion AS
WITH criterion AS (
    SELECT call_number, code, operator, value_text, value_num, value_num_to, strictness, confidence, value_origin,
           'listing'::text AS derived_from
    FROM silver.criterion
    UNION ALL
    SELECT call_number, code, operator, value_text, value_num, value_num_to, strictness, confidence, value_origin,
           'beneficiaries'
    FROM silver.v_beneficiary_size
),
listing AS (
    SELECT n.call_number,
           n.offer_id,
           n.last_seen_at,
           silver.source_priority(n.source) AS source_rank
    FROM silver.call n
    WHERE n.offer_id IS NOT NULL
),
present AS (
    SELECT DISTINCT l.offer_id, l.call_number, l.source_rank, l.last_seen_at, k.code, k.confidence, k.derived_from,
           silver.confidence_rank(k.confidence) AS confidence_rank
    FROM listing l
    JOIN criterion k ON k.call_number = l.call_number
),
chosen AS (
    SELECT DISTINCT ON (offer_id, code) offer_id, code, call_number, confidence, derived_from
    FROM present
    ORDER BY offer_id, code, confidence_rank > silver.confidence_rank('document'), source_rank,
             confidence_rank, last_seen_at DESC, call_number, derived_from = 'beneficiaries' DESC
)
-- Two lists of one call can state the same value; one row per value stays, a hard one first
SELECT DISTINCT ON (c.offer_id, k.call_number, k.code, k.operator, k.value_text, k.value_num, k.value_num_to)
       c.offer_id,
       k.call_number,
       k.code,
       k.operator,
       k.value_text,
       k.value_num,
       k.value_num_to,
       k.strictness,
       k.confidence,
       k.value_origin
FROM chosen c
JOIN criterion k
  ON k.call_number = c.call_number AND k.code = c.code AND k.confidence = c.confidence
 AND k.derived_from = c.derived_from
ORDER BY c.offer_id, k.call_number, k.code, k.operator, k.value_text, k.value_num, k.value_num_to,
         k.strictness = 'hard' DESC;

CREATE UNIQUE INDEX ON gold.mart_criterion (
    offer_id, call_number, code, operator, value_text, value_num, value_num_to
) NULLS NOT DISTINCT;
