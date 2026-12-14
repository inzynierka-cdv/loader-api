-- Grant offers for the business layers: one row per call, the same call listed by several sources is merged.
-- The file is applied again by scripts/migrate.py whenever its content changes, hence the DROP.
DROP MATERIALIZED VIEW IF EXISTS gold.mart_offers;

CREATE MATERIALIZED VIEW gold.mart_offers AS
WITH keyed AS (
    SELECT n.*,
           -- The same call has the same canonical link in every source that links to it
           COALESCE(n.canonical_url, n.call_number) AS dedup_key
    FROM silver.call n
),
ranked AS (
    SELECT k.*,
           ROW_NUMBER() OVER (
               PARTITION BY k.dedup_key
               -- The source closest to the call wins; among equals, the one seen last
               ORDER BY CASE k.source
                            WHEN 'parp_calls' THEN 1
                            WHEN 'portal' THEN 2
                            WHEN 'xlsx' THEN 3
                            WHEN 'feng' THEN 4
                            WHEN 'govpl' THEN 5
                            WHEN 'sedia' THEN 6
                            ELSE 9
                        END,
                        k.last_seen_at DESC,
                        k.call_number
           ) AS winner_rank,
           s.sources
    FROM keyed k
    JOIN (
        SELECT dedup_key, ARRAY_AGG(DISTINCT source ORDER BY source) AS sources
        FROM keyed
        GROUP BY dedup_key
    ) s USING (dedup_key)
)
SELECT r.call_number                                          AS offer_id,
       r.source,
       r.sources,
       r.title,
       COALESCE(i.name, r.institution_name)                   AS institution,
       r.program,
       r.measure,
       r.region,
       r.support_form,
       r.opens_at,
       r.closes_at,
       r.approximate_deadline,
       -- Status comes from the dates, not from what the source claims
       CASE
           WHEN r.opens_at IS NULL AND r.closes_at IS NULL THEN 'unknown'
           WHEN r.opens_at IS NOT NULL AND now() < r.opens_at THEN 'announced'
           WHEN r.closes_at IS NOT NULL AND now() > r.closes_at THEN 'closed'
           ELSE 'open'
       END                                                     AS status,
       r.budget_pln,
       r.amount_min,
       r.amount_max,
       r.currency,
       r.for_sme,
       r.for_sme_origin,
       r.url,
       r.last_seen_at,
       -- A call that no source has listed for a month may be gone
       r.last_seen_at < now() - interval '30 days'        AS stale
FROM ranked r
LEFT JOIN silver.institution i ON i.code = r.institution_code
WHERE r.winner_rank = 1
  AND (r.closes_at IS NULL OR r.closes_at >= now() - interval '90 days');

CREATE UNIQUE INDEX ON gold.mart_offers (offer_id);
CREATE INDEX ON gold.mart_offers (status, closes_at);
CREATE INDEX ON gold.mart_offers (for_sme) WHERE for_sme;
