-- Facts the listings already hold but silver did not keep.

-- eligibility_text: who may apply and on what terms, in the source's words (EU topics: topicConditions, cascade
-- calls: beneficiaryAdministration). Only the model reads it; the regexes of the trigger do not.
-- call_code: the call's official number (FENG.01.01-IP.01-004/26), from its title or link (cleaning step
-- `call_code`). Every source that lists the call gives the same number, so it can merge them. A project's number
-- has four digits after the institution (FENG.02.24-IP.07-0001/23) and is never taken for a call's.
ALTER TABLE silver.call
    ADD COLUMN eligibility_text text,
    ADD COLUMN call_code text
        CHECK (call_code ~ '^(FE[A-Z]{2,4}|KPO[A-Z]{0,2})\.\d{2}\.\d{2}-[A-Z]{2}\.\d{2}-\d{3}/\d{2}$');
CREATE INDEX ON silver.call (call_code) WHERE call_code IS NOT NULL;

-- How applications are chosen, from the call type as the sources write it ('nabór konkurencyjny', 'konkuencyjny',
-- 'niekonkurencyjny', 'ciągły', 'konkurs'). A non-competitive call names its applicant up front (a ministry, a road
-- authority), so for anybody else it is out of reach unless the applicant hands the money on. NULL: not stated.
CREATE FUNCTION silver.selection_mode(call_type text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN call_type ~* 'niekonku|non.?competitive' THEN 'non_competitive'
        WHEN call_type ~* 'ciągł|ciagl|rolling|continuous' THEN 'rolling'
        WHEN call_type ~* 'konku|competitive' THEN 'competitive'
    END
$$;

-- 012 took the page from COALESCE(canonical_url, url). A cascade call's canonical_url is its EU portal page, which
-- ingest does not fetch, while url is the project's own call page; for every other source the two are equal or
-- canonical_url is empty. So the call's page is now its link.
CREATE OR REPLACE VIEW silver.v_call_page_url AS
SELECT url, min(offer_id) AS offer_id
FROM silver.call
WHERE offer_id IS NOT NULL
  AND url ~ '^https?://\S+$'
GROUP BY url
HAVING count(DISTINCT offer_id) = 1;

CREATE OR REPLACE VIEW silver.v_call_page AS
SELECT c.call_number, c.offer_id, p.url, p.title, p.text, p.last_seen_at
FROM silver.call c
JOIN silver.v_call_page_url u ON u.url = c.url
JOIN silver.call_page p ON p.url = u.url;

CREATE OR REPLACE VIEW silver.v_call_page_target AS
SELECT DISTINCT u.url
FROM silver.v_call_page_url u
JOIN silver.call c ON c.url = u.url
WHERE c.closes_at IS NULL OR c.closes_at >= now();

-- Same as 012 plus the terms of participation. concat_ws skips NULLs, so the text and its hash change only for
-- calls that have them, and only those are read by the model again.
CREATE OR REPLACE VIEW silver.v_extraction_input AS
SELECT c.call_number,
       t.body AS input_text,
       encode(sha256(convert_to(t.body, 'UTF8')), 'hex') AS text_hash
FROM silver.call c
LEFT JOIN silver.v_call_page p ON p.call_number = c.call_number
CROSS JOIN LATERAL (
    SELECT concat_ws(E'\n',
        'Tytuł: ' || NULLIF(btrim(c.title), ''),
        'Program: ' || NULLIF(btrim(c.program), ''),
        'Działanie: ' || NULLIF(btrim(c.measure), ''),
        'Instytucja: ' || NULLIF(btrim(c.institution_name), ''),
        'Region: ' || NULLIF(btrim(c.region), ''),
        'Typ naboru: ' || NULLIF(btrim(c.call_type), ''),
        'Forma wsparcia: ' || NULLIF(btrim(c.support_form), ''),
        'Dla kogo: ' || NULLIF(array_to_string(c.audience, '; '), ''),
        'Obszar: ' || NULLIF(btrim(c.area), ''),
        'Opis: ' || NULLIF(btrim(c.description), ''),
        'Warunki udziału: ' || NULLIF(left(btrim(c.eligibility_text), 20000), ''),
        E'\nStrona naboru:\n' || NULLIF(left(p.text, 40000), '')
    ) AS body
) t
WHERE c.closes_at IS NULL OR c.closes_at >= now();
