-- The page of each call (source call_page): ingest fetches the URLs the loader publishes, the loader keeps
-- the readable text. The description there feeds the LLM extraction (011) and the call's page in the app.

SELECT ops.create_raw_table('call_page');

-- One row per page URL, as listed by the calls. Not per call: a portal call and an XLSX row of the same
-- call share the page, and it is fetched once.
CREATE TABLE silver.call_page (
    url          text        PRIMARY KEY,
    title        text,
    text         text        NOT NULL,
    last_run_id  text        NOT NULL,
    last_seen_at timestamptz NOT NULL,
    _file_id     bigint      NOT NULL REFERENCES ops.files (id),
    _row_hash    text        NOT NULL,
    _updated_at  timestamptz NOT NULL DEFAULT now()
);

-- A URL is a call's own page only when no other offer links to it. gov.pl rows without a link point at
-- the schedule page of the whole programme: its text would describe every call, so it describes none.
CREATE VIEW silver.v_call_page_url AS
SELECT COALESCE(canonical_url, url) AS url, min(offer_id) AS offer_id
FROM silver.call
WHERE offer_id IS NOT NULL
  AND COALESCE(canonical_url, url) ~ '^https?://\S+$'
GROUP BY COALESCE(canonical_url, url)
HAVING count(DISTINCT offer_id) = 1;

-- The page of each call, when it has been fetched
CREATE VIEW silver.v_call_page AS
SELECT c.call_number, c.offer_id, p.url, p.title, p.text, p.last_seen_at
FROM silver.call c
JOIN silver.v_call_page_url u ON u.url = COALESCE(c.canonical_url, c.url)
JOIN silver.call_page p ON p.url = u.url;

-- What ingest should fetch: the pages of calls still open or announced. Published to the bucket after
-- each mart refresh (app/core/page_targets.py).
CREATE VIEW silver.v_call_page_target AS
SELECT DISTINCT u.url
FROM silver.v_call_page_url u
JOIN silver.call c ON COALESCE(c.canonical_url, c.url) = u.url
WHERE c.closes_at IS NULL OR c.closes_at >= now();

-- Same as 011 plus the page text: when a page arrives the hash changes and the model reads the call again.
-- The page is cut to keep one call's prompt small; the listing's own fields come first.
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
        E'\nStrona naboru:\n' || NULLIF(left(p.text, 40000), '')
    ) AS body
) t
WHERE c.closes_at IS NULL OR c.closes_at >= now();
