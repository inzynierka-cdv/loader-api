-- Current checklist rows of the application template. Offers without a parsed form have none.
DROP MATERIALIZED VIEW IF EXISTS gold.mart_checklist;

CREATE MATERIALIZED VIEW gold.mart_checklist AS
SELECT n.offer_id,
       w.call_number,
       w.section,
       w.title,
       w.code,
       w.requirement_title,
       w.mandatory,
       w.application_section,
       w.valid_from
FROM silver.requirement w
JOIN silver.call n ON n.call_number = w.call_number
WHERE w.valid_to IS NULL
  AND n.offer_id IS NOT NULL;

CREATE UNIQUE INDEX ON gold.mart_checklist (offer_id, call_number, section, title, code);
