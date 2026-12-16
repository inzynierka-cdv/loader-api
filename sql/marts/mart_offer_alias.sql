-- Offers merged into another (silver.offer_alias): GET /offers/{id} answers an old id with the offer it joined, and the
-- backend rewrites saved ids it finds here. Chains are flat, so an alias always names a live offer.
DROP MATERIALIZED VIEW IF EXISTS gold.mart_offer_alias;

CREATE MATERIALIZED VIEW gold.mart_offer_alias AS
SELECT alias_id,
       offer_id,
       merged_at
FROM silver.offer_alias;

CREATE UNIQUE INDEX ON gold.mart_offer_alias (alias_id);
