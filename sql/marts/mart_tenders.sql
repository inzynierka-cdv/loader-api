-- Public procurement notices that concern Poland, from BZP and TED.
DROP MATERIALIZED VIEW IF EXISTS gold.mart_tenders;

CREATE MATERIALIZED VIEW gold.mart_tenders AS
SELECT p.source || ':' || p.notice_number AS tender_id,
       p.source,
       p.notice_number,
       p.bzp_number,
       p.title,
       p.notice_type,
       p.order_kind,
       p.buyer_name,
       p.buyer_nip,
       p.buyer_city,
       p.buyer_voivodeship,
       -- BZP writes PL, TED writes POL
       CASE WHEN p.buyer_country IN ('PL', 'POL') THEN 'PL' ELSE p.buyer_country END AS buyer_country,
       p.cpv_codes,
       p.main_cpv,
       p.published_at,
       p.submission_deadline,
       CASE
           WHEN p.submission_deadline IS NULL THEN 'unknown'
           WHEN p.submission_deadline >= now() THEN 'open'
           ELSE 'closed'
       END                                    AS status,
       p.url,
       p.last_seen_at
FROM silver.tender p
WHERE (p.buyer_country IN ('PL', 'POL') OR 'POL' = ANY (p.performance_places))
  AND (
        p.submission_deadline >= now() - interval '30 days'
        OR (p.submission_deadline IS NULL AND p.published_at >= now() - interval '60 days')
      );

CREATE UNIQUE INDEX ON gold.mart_tenders (tender_id);
CREATE INDEX ON gold.mart_tenders (status, submission_deadline);
CREATE INDEX ON gold.mart_tenders USING gin (cpv_codes);
