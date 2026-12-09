-- One current canonical offer. The same call listed by several sources shares offer_id.
-- Status comes from the dates. A missing region, PKD, theme or applicant group stays an empty array.
DROP MATERIALIZED VIEW IF EXISTS gold.mart_offer;

CREATE MATERIALIZED VIEW gold.mart_offer AS
WITH ranked AS (
    SELECT n.*,
           silver.source_priority(n.source) AS source_rank,
           ROW_NUMBER() OVER (
               PARTITION BY n.offer_id
               ORDER BY silver.source_priority(n.source), n.last_seen_at DESC
           ) AS winner_rank
    FROM silver.call n
    WHERE n.offer_id IS NOT NULL
),
winner AS (
    SELECT * FROM ranked WHERE winner_rank = 1
),
sources AS (
    SELECT offer_id, ARRAY_AGG(DISTINCT source ORDER BY source) AS sources
    FROM ranked
    GROUP BY offer_id
),
region_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number
    FROM ranked n
    JOIN silver.call_region r ON r.call_number = n.call_number
    ORDER BY n.offer_id, n.source_rank, n.last_seen_at DESC
),
regions AS (
    SELECT s.offer_id, ARRAY_AGG(DISTINCT r.region_code ORDER BY r.region_code) AS regions
    FROM region_src s
    JOIN silver.call_region r ON r.call_number = s.call_number
    GROUP BY s.offer_id
),
pkd_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number
    FROM ranked n
    JOIN silver.call_pkd p ON p.call_number = n.call_number AND p.polarity = 'allowed'
    ORDER BY n.offer_id, n.source_rank, n.last_seen_at DESC
),
pkd AS (
    SELECT s.offer_id, ARRAY_AGG(DISTINCT p.pkd_code ORDER BY p.pkd_code) AS pkd
    FROM pkd_src s
    JOIN silver.call_pkd p ON p.call_number = s.call_number AND p.polarity = 'allowed'
    GROUP BY s.offer_id
),
theme_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number
    FROM ranked n
    JOIN silver.call_theme t ON t.call_number = n.call_number
    ORDER BY n.offer_id, n.source_rank, n.last_seen_at DESC
),
themes AS (
    SELECT s.offer_id, ARRAY_AGG(DISTINCT t.theme_code ORDER BY t.theme_code) AS themes
    FROM theme_src s
    JOIN silver.call_theme t ON t.call_number = s.call_number
    GROUP BY s.offer_id
),
group_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number
    FROM ranked n
    JOIN silver.call_group g ON g.call_number = n.call_number
    ORDER BY n.offer_id, n.source_rank, n.last_seen_at DESC
),
groups AS (
    SELECT s.offer_id, ARRAY_AGG(DISTINCT g.group_code ORDER BY g.group_code) AS groups
    FROM group_src s
    JOIN silver.call_group g ON g.call_number = s.call_number
    GROUP BY s.offer_id
)
SELECT w.offer_id,
       w.source,
       s.sources,
       w.title,
       COALESCE(i.name, w.institution_name) AS institution,
       w.program,
       w.measure,
       COALESCE(silver.support_form_code(w.support_form), w.support_form) AS support_form,
       w.opens_at,
       w.closes_at,
       w.approximate_deadline,
       CASE
           WHEN w.opens_at IS NULL AND w.closes_at IS NULL THEN 'unknown'
           WHEN w.opens_at IS NOT NULL AND now() < w.opens_at THEN 'announced'
           WHEN w.closes_at IS NOT NULL AND now() > w.closes_at THEN 'closed'
           ELSE 'open'
       END AS status,
       w.budget_pln,
       w.amount_min,
       w.amount_max,
       w.currency,
       w.for_sme,
       w.for_sme_origin AS dla_sme_pewnosc,
       COALESCE(rg.regions, '{}') AS regions,
       COALESCE(pk.pkd, '{}') AS pkd,
       COALESCE(tm.themes, '{}') AS themes,
       COALESCE(gr.groups, '{}') AS groups,
       w.description,
       w.url,
       w.last_seen_at,
       w.last_seen_at < now() - interval '30 days' AS stale
FROM winner w
JOIN sources s USING (offer_id)
LEFT JOIN silver.institution i ON i.code = w.institution_code
LEFT JOIN regions rg USING (offer_id)
LEFT JOIN pkd pk USING (offer_id)
LEFT JOIN themes tm USING (offer_id)
LEFT JOIN groups gr USING (offer_id)
WHERE w.closes_at IS NULL OR w.closes_at >= now() - interval '90 days';

CREATE UNIQUE INDEX ON gold.mart_offer (offer_id);
CREATE INDEX ON gold.mart_offer (status, closes_at);
