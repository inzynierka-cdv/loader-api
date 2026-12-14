-- The documents of a call that say who may apply and on what terms (source call_document): its regulamin and its
-- criteria, as the call's page lists them (silver.call_page_document, 019). The loader picks them and publishes
-- their URLs (control/call_document_targets.json); ingest lands each as the file the server sent and the loader
-- keeps its text. The text is the model's best evidence: a fact quoted from it may exclude (stage 4 of the plan).

SELECT ops.create_raw_table('call_document');

-- One row per content (content-addressed, like git's objects): the SHA-256 of the file's bytes. Institutions upload one
-- document once per call, each time under a new address, so one text often has several URLs. Which content a URL
-- serves is in ops.files (silver.v_document_url): a file whose bytes another URL already brought is skipped as a
-- duplicate, but its registration keeps its URL and its hash.
CREATE TABLE silver.call_document (
    sha256       text        PRIMARY KEY,
    file_type    text        NOT NULL CHECK (file_type IN ('pdf', 'docx')),
    -- Pages of a PDF; NULL for DOCX, which has none until it is laid out
    pages        integer,
    -- PDF: each page after a marker [s. N]; DOCX: paragraphs and table rows in the order of the body
    text         text        NOT NULL,
    last_run_id  text        NOT NULL,
    last_seen_at timestamptz NOT NULL,
    _file_id     bigint      NOT NULL REFERENCES ops.files (id),
    _row_hash    text        NOT NULL,
    _updated_at  timestamptz NOT NULL DEFAULT now()
);

-- What a document a page lists is for the facts: 'regulation' (the regulamin itself), 'criteria' (selection
-- criteria) or NULL (anything else: annexes, templates, notices of a change, the evaluation committee's rules).
-- Read from the page's section and the link's title (underscores and percent-encoded spaces count as spaces; the
-- encoding is written chr(37) || '20', as the migration runner takes a percent sign for a parameter). Only PDF and DOCX:
-- a ZIP of annexes or an old .doc has no reader.
--   * regulation: in the section of the regulamin, a title naming it ("Regulamin wyboru projektów", "Zal_1_
--     Regulamin_wyboru...", "Załącznik nr 2 do uchwały ... Regulamin ..."), but not a notice or list of changes
--     ("Komunikat zmiana Regulaminu", "Wykaz zmian", "Rejestr zmian", "Uchwała w sprawie zmiany Regulaminu"),
--     not the committee's rules ("Regulamin pracy KOP") and not an annex to it ("Załącznik nr 5 do Regulaminu");
--   * criteria: any file of the criteria section, or one of the regulamin's section whose title names criteria
--     ("Załącznik nr 1 Kryteria oceny"); in both not a notice, a declaration or an evaluation sheet.
CREATE FUNCTION silver.document_role(section text, title text, file_type text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    WITH t AS (SELECT translate(replace(COALESCE(title, ''), chr(37) || '20', ' '), '_', ' ') AS title)
    SELECT CASE
        WHEN file_type IS NULL OR file_type NOT IN ('pdf', 'docx') THEN NULL
        WHEN section = 'regulation'
             AND t.title ~* 'regulamin'
             AND t.title !~* (
                 '\m(komunikat\w*|zmian(a|y)?|wykaz\w*|rejestr\w*|tabel\w*|harmonogram\w*|kop|komisj\w*)\M'
                 '|regulamin\w*\s+pracy|za[łl][aą]czniki\s+do|\mdo\s+(\w+\s+)?regulamin'
             ) THEN 'regulation'
        WHEN (section = 'criteria' OR (section = 'regulation' AND t.title ~* 'kryteri(a|ów|ow)(?![[:alpha:]])'))
             AND t.title !~* '\m(komunikat\w*|wyja[śs]ni\w*|o[śs]wiadcz\w*|kart\w*\s+ocen\w*)\M' THEN 'criteria'
    END
    FROM t
$$;

-- The documents of each page worth reading: its first regulamin and its first two documents of criteria, in the
-- page's order, among those not marked outdated. A page lists the version in force first ("Regulamin naboru -
-- aktualizacja z 21.11.2026" before "Regulamin naboru").
CREATE VIEW silver.v_page_document_choice AS
SELECT url, role, ordinal, doc_url, title, file_type
FROM (
    SELECT d.url, r.role, d.ordinal, d.doc_url, d.title, d.file_type,
           row_number() OVER (PARTITION BY d.url, r.role ORDER BY d.ordinal) AS n
    FROM silver.v_page_document d
    CROSS JOIN LATERAL (SELECT silver.document_role(d.section, d.title, d.file_type) AS role) r
    WHERE d.is_current AND r.role IS NOT NULL
) chosen
WHERE (role = 'regulation' AND n = 1) OR (role = 'criteria' AND n <= 2);

-- What ingest should fetch: the chosen documents of pages of calls still open or announced. Published to the bucket
-- after each mart refresh (app/core/page_targets.py). Ingest fetches a URL once and checks it again after weeks:
-- an amended regulamin comes as a new file, which the page then lists first.
CREATE VIEW silver.v_call_document_target AS
SELECT DISTINCT c.doc_url AS url
FROM silver.v_page_document_choice c
JOIN silver.v_call_page_target t ON t.url = c.url;

-- What each URL serves now: the content of the newest file landed from it that was read or skipped as a duplicate of
-- one that was. ingest sets source_url to the URL as the loader listed it.
CREATE INDEX files_call_document_url_idx ON ops.files ((object_metadata ->> 'source_url'))
    WHERE source = 'call_document';

CREATE VIEW silver.v_document_url AS
SELECT DISTINCT ON (object_metadata ->> 'source_url')
       object_metadata ->> 'source_url' AS url, sha256::text AS sha256, COALESCE(landed_at, received_at) AS landed_at
FROM ops.files
WHERE source = 'call_document'
  AND status IN ('CORE_MERGED', 'PUBLISHED', 'SKIPPED_DUPLICATE')
  AND object_metadata ->> 'source_url' IS NOT NULL
ORDER BY object_metadata ->> 'source_url', COALESCE(landed_at, received_at) DESC, id DESC;

-- The documents of each call, once their text is in (silver.v_call_page: a page of one offer only)
CREATE VIEW silver.v_call_document AS
SELECT p.call_number, p.offer_id, c.role, c.ordinal, c.doc_url AS url, c.title, d.sha256, d.file_type, d.pages,
       d.text, u.landed_at
FROM silver.v_call_page p
JOIN silver.v_page_document_choice c ON c.url = p.url
JOIN silver.v_document_url u ON u.url = c.doc_url
JOIN silver.call_document d ON d.sha256 = u.sha256;

-- Chosen documents of open calls whose text is not in: not fetched yet, failed in ingest (see its run log), or
-- quarantined here (a scan, a password).
CREATE VIEW ops.v_missing_call_documents AS
SELECT DISTINCT c.url AS page_url, c.role, c.doc_url, c.title,
       f.status AS last_file_status, f.error AS last_file_error
FROM silver.v_page_document_choice c
JOIN silver.v_call_page_target t ON t.url = c.url
LEFT JOIN silver.v_document_url u ON u.url = c.doc_url
LEFT JOIN silver.call_document d ON d.sha256 = u.sha256
LEFT JOIN LATERAL (
    SELECT status, error FROM ops.files
    WHERE source = 'call_document' AND object_metadata ->> 'source_url' = c.doc_url
    ORDER BY id DESC LIMIT 1
) f ON true
WHERE d.sha256 IS NULL;
