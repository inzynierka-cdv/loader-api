-- Public procurement notices that concern Poland, from BZP and TED.
DROP MATERIALIZED VIEW IF EXISTS marts.mart_tenders;

CREATE MATERIALIZED VIEW marts.mart_tenders AS
SELECT p.zrodlo || ':' || p.numer_ogloszenia AS przetarg_id,
       p.zrodlo,
       p.numer_ogloszenia,
       p.numer_bzp,
       p.tytul,
       p.typ_ogloszenia,
       p.rodzaj_zamowienia,
       p.zamawiajacy_nazwa,
       p.zamawiajacy_nip,
       p.zamawiajacy_miasto,
       p.zamawiajacy_wojewodztwo,
       -- BZP writes PL, TED writes POL
       CASE WHEN p.zamawiajacy_kraj IN ('PL', 'POL') THEN 'PL' ELSE p.zamawiajacy_kraj END AS zamawiajacy_kraj,
       p.cpv_kody,
       p.cpv_glowny,
       p.data_publikacji,
       p.termin_skladania_ofert,
       CASE
           WHEN p.termin_skladania_ofert IS NULL THEN 'nieznany'
           WHEN p.termin_skladania_ofert >= now() THEN 'otwarty'
           ELSE 'zamkniety'
       END                                    AS status,
       p.url,
       p.ostatnio_widziany
FROM core.przetarg p
WHERE (p.zamawiajacy_kraj IN ('PL', 'POL') OR 'POL' = ANY (p.miejsce_wykonania))
  AND (
        p.termin_skladania_ofert >= now() - interval '30 days'
        OR (p.termin_skladania_ofert IS NULL AND p.data_publikacji >= now() - interval '60 days')
      );

CREATE UNIQUE INDEX ON marts.mart_tenders (przetarg_id);
CREATE INDEX ON marts.mart_tenders (status, termin_skladania_ofert);
CREATE INDEX ON marts.mart_tenders USING gin (cpv_kody);
