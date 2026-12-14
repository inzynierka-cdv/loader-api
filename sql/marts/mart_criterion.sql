-- One row per offer, criterion code and value. For each code one (call, confidence) pair wins:
-- a stated fact (source filter, column, document) beats a derived one (model, regex) from any source;
-- then the source order decides, and within one call the model beats the regex.
-- A code that nobody states is absent: the application reads that as unknown, not as passed.
DROP MATERIALIZED VIEW IF EXISTS gold.mart_criterion;

CREATE MATERIALIZED VIEW gold.mart_criterion AS
WITH listing AS (
    SELECT n.call_number,
           n.offer_id,
           n.last_seen_at,
           silver.source_priority(n.source) AS source_rank
    FROM silver.call n
    WHERE n.offer_id IS NOT NULL
),
present AS (
    SELECT l.offer_id, l.call_number, l.source_rank, l.last_seen_at, k.code, k.confidence,
           silver.confidence_rank(k.confidence) AS confidence_rank
    FROM listing l
    JOIN silver.criterion k ON k.call_number = l.call_number
),
chosen AS (
    SELECT DISTINCT ON (offer_id, code) offer_id, code, call_number, confidence
    FROM present
    ORDER BY offer_id, code, confidence_rank > silver.confidence_rank('document'), source_rank,
             confidence_rank, last_seen_at DESC, call_number
)
SELECT c.offer_id,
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
JOIN silver.criterion k ON k.call_number = c.call_number AND k.code = c.code AND k.confidence = c.confidence;

CREATE UNIQUE INDEX ON gold.mart_criterion (
    offer_id, call_number, code, operator, value_text, value_num, value_num_to
) NULLS NOT DISTINCT;
