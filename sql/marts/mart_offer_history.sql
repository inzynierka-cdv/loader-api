-- Episode per listing content change. Status is as of valid_from, so a later refresh does not rewrite the past.
DROP MATERIALIZED VIEW IF EXISTS gold.mart_offer_history;

CREATE MATERIALIZED VIEW gold.mart_offer_history AS
SELECT n.offer_id,
       z.call_number,
       z.valid_from,
       z.valid_to,
       z.title,
       z.opens_at,
       z.closes_at,
       z.amount_min,
       z.amount_max,
       z.currency,
       z.budget_pln,
       z.for_sme,
       z.support_form,
       z._row_hash,
       CASE
           WHEN z.opens_at IS NULL AND z.closes_at IS NULL THEN 'unknown'
           WHEN z.opens_at IS NOT NULL AND z.valid_from < z.opens_at THEN 'announced'
           WHEN z.closes_at IS NOT NULL AND z.valid_from > z.closes_at THEN 'closed'
           ELSE 'open'
       END AS status
FROM silver.call_change z
JOIN silver.call n ON n.call_number = z.call_number
WHERE n.offer_id IS NOT NULL;

CREATE UNIQUE INDEX ON gold.mart_offer_history (call_number, valid_from);
