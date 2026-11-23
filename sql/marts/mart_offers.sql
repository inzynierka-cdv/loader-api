-- Grant offers for the business layers: one row per call, the same call listed by several sources is merged.
-- The file is applied again by scripts/migrate.py whenever its content changes, hence the DROP.
DROP MATERIALIZED VIEW IF EXISTS marts.mart_offers;

CREATE MATERIALIZED VIEW marts.mart_offers AS
WITH keyed AS (
    SELECT n.*,
           -- The same call has the same canonical link in every source that links to it
           COALESCE(n.url_kanoniczny, n.numer_naboru) AS dedup_klucz
    FROM core.nabor n
),
ranked AS (
    SELECT k.*,
           ROW_NUMBER() OVER (
               PARTITION BY k.dedup_klucz
               -- The source closest to the call wins; among equals, the one seen last
               ORDER BY CASE k.zrodlo
                            WHEN 'parp_nabory' THEN 1
                            WHEN 'portal' THEN 2
                            WHEN 'xlsx' THEN 3
                            WHEN 'feng' THEN 4
                            WHEN 'govpl' THEN 5
                            WHEN 'sedia' THEN 6
                            ELSE 9
                        END,
                        k.ostatnio_widziany DESC
           ) AS pozycja,
           s.zrodla
    FROM keyed k
    JOIN (
        SELECT dedup_klucz, ARRAY_AGG(DISTINCT zrodlo ORDER BY zrodlo) AS zrodla
        FROM keyed
        GROUP BY dedup_klucz
    ) s USING (dedup_klucz)
)
SELECT r.numer_naboru                                          AS oferta_id,
       r.zrodlo,
       r.zrodla,
       r.tytul,
       COALESCE(i.nazwa, r.instytucja_nazwa)                   AS instytucja,
       r.program,
       r.dzialanie,
       r.region,
       r.forma_wsparcia,
       r.nabor_od,
       r.nabor_do,
       r.termin_przyblizony,
       -- Status comes from the dates, not from what the source claims
       CASE
           WHEN r.nabor_od IS NULL AND r.nabor_do IS NULL THEN 'nieznany'
           WHEN r.nabor_od IS NOT NULL AND now() < r.nabor_od THEN 'zapowiedziany'
           WHEN r.nabor_do IS NOT NULL AND now() > r.nabor_do THEN 'zamkniety'
           ELSE 'otwarty'
       END                                                     AS status,
       r.budzet_pln,
       r.kwota_min,
       r.kwota_max,
       r.waluta,
       r.dla_sme,
       r.dla_sme_zrodlo,
       r.url,
       r.ostatnio_widziany,
       -- A call that no source has listed for a month may be gone
       r.ostatnio_widziany < now() - interval '30 days'        AS nieaktualny
FROM ranked r
LEFT JOIN core.instytucja i ON i.kod = r.instytucja_kod
WHERE r.pozycja = 1
  AND (r.nabor_do IS NULL OR r.nabor_do >= now() - interval '90 days');

CREATE UNIQUE INDEX ON marts.mart_offers (oferta_id);
CREATE INDEX ON marts.mart_offers (status, nabor_do);
CREATE INDEX ON marts.mart_offers (dla_sme) WHERE dla_sme;
