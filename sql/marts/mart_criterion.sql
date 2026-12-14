-- One row per offer, criterion code and value. For each code one (call, confidence) pair wins:
--   1. what a source states in its own columns or filters (source_filter, column), from the best source;
--   2. what the model quoted from the call's regulamin or criteria (document);
--   3. what the model read elsewhere or a regex derived (llm, heuristic).
-- A source's column beats the regulamin: when they disagree, ops.v_fact_conflicts shows it. Within one call the model
-- beats the regex. A code that nobody states is absent: the application reads that as unknown, not as passed.
-- Next to the listings' own criteria come the size facts that lists of applicant types imply
-- (silver.v_beneficiary_size: the funds portal's beneficiary filter, the model's list of applicants). When a call states
-- its size both ways with the same confidence, the list of types wins: the listing's flag or audience text says less.
-- evidence and document_url: the quote behind a model fact, and the document it is in.
-- Corrections by hand (silver.v_fact_override) come first: a blocked code has no fact on the offer, and a set value
-- replaces every other, as a hard 'column' fact with value_origin 'correction' and the person's note as evidence.
DROP MATERIALIZED VIEW IF EXISTS gold.mart_criterion;

CREATE MATERIALIZED VIEW gold.mart_criterion AS
WITH stated AS (
    SELECT call_number, code, operator, value_text, value_num, value_num_to, strictness, confidence, value_origin,
           evidence, document_url, 'listing'::text AS derived_from
    FROM silver.criterion
    UNION ALL
    SELECT s.call_number, s.code, s.operator, s.value_text, s.value_num, s.value_num_to, s.strictness, s.confidence,
           s.value_origin, b.evidence, b.document_url, 'beneficiaries'
    FROM silver.v_beneficiary_size s
    -- The model's list has one quote for all its types
    LEFT JOIN LATERAL (
        SELECT e.evidence, e.document_url
        FROM silver.call_extracted_beneficiary e
        WHERE s.value_origin = 'extraction' AND e.call_number = s.call_number AND e.confidence = s.confidence
        ORDER BY e.beneficiary
        LIMIT 1
    ) b ON true
),
criterion AS (
    SELECT s.*
    FROM stated s
    JOIN silver.call c USING (call_number)
    WHERE NOT EXISTS (SELECT 1 FROM silver.v_fact_override o WHERE o.offer_id = c.offer_id AND o.code = s.code)
    UNION ALL
    SELECT call_number, code, operator, value_text, value_num, value_num_to, 'hard', 'column', 'correction',
           note, NULL, 'listing'
    FROM silver.v_fact_override
    WHERE action = 'set'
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
    ORDER BY offer_id, code,
             CASE WHEN confidence_rank < silver.confidence_rank('document') THEN 0
                  WHEN confidence_rank = silver.confidence_rank('document') THEN 1
                  ELSE 2 END,
             source_rank, confidence_rank, last_seen_at DESC, call_number, derived_from = 'beneficiaries' DESC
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
       k.value_origin,
       k.evidence,
       k.document_url
FROM chosen c
JOIN criterion k
  ON k.call_number = c.call_number AND k.code = c.code AND k.confidence = c.confidence
 AND k.derived_from = c.derived_from
ORDER BY c.offer_id, k.call_number, k.code, k.operator, k.value_text, k.value_num, k.value_num_to,
         k.strictness = 'hard' DESC;

CREATE UNIQUE INDEX ON gold.mart_criterion (
    offer_id, call_number, code, operator, value_text, value_num, value_num_to
) NULLS NOT DISTINCT;
