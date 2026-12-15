-- Documents of gov.pl call pages (reader app/core/parsers/sites/govpl.py). The portal lists every file of a call
-- under one heading, "Materiały", so the reader gives them the section 'materials' and the role comes from the
-- title alone, by its start: the institutions name each file by what it is (25 pages of NFOŚiGW, December 2026):
--   * regulation: "Regulamin naboru ...", "03_Regulamin_naboru_ciągłego ...", "Regulamin Wyboru Projektów ... zmiana"
--     (an amended regulamin is the one in force here, not a notice of the change), but not the committee's rules;
--     or the priority programme ("Program priorytetowy ...", "4 Program Priorytetowy ...", "PP_Edukacja ..."), which
--     sets who may apply and the share of the costs in NFOŚiGW's own programmes;
--   * criteria: a title that starts by naming criteria ("Kryteria wyboru przedsięwzięć").
-- Not "Załącznik nr 1 do Regulaminu", "zał_2_do_Regulaminu Ogłoszenie", "Lista załączników", "Zmiany ...": these
-- start with something else. The other sections are read as in 020.
CREATE OR REPLACE FUNCTION silver.document_role(section text, title text, file_type text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    WITH t AS (SELECT translate(replace(COALESCE(title, ''), chr(37) || '20', ' '), '_', ' ') AS title)
    SELECT CASE
        WHEN file_type IS NULL OR file_type NOT IN ('pdf', 'docx') THEN NULL
        WHEN section = 'materials' THEN CASE
            WHEN t.title ~* '^\W*(\d+\W*)?regulamin'
                 AND t.title !~* '\m(kop|komisj\w*)\M|regulamin\w*\s+pracy' THEN 'regulation'
            WHEN t.title ~* '^\W*(\d+\W*)?(program\w*\s+priorytetow\w*|pp)\M' THEN 'regulation'
            WHEN t.title ~* '^\W*(\d+\W*)?kryteri(a|ów|ow)(?![[:alpha:]])' THEN 'criteria'
        END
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

-- A page that lists both the regulamin and the priority programme gives the regulamin: the rules of this call. The
-- programme is read when the page has no regulamin. Otherwise as in 020: the first in the page's order.
CREATE OR REPLACE VIEW silver.v_page_document_choice AS
SELECT url, role, ordinal, doc_url, title, file_type
FROM (
    SELECT d.url, r.role, d.ordinal, d.doc_url, d.title, d.file_type,
           row_number() OVER (
               PARTITION BY d.url, r.role
               ORDER BY r.role = 'regulation' AND d.title !~* 'regulamin', d.ordinal
           ) AS n
    FROM silver.v_page_document d
    CROSS JOIN LATERAL (SELECT silver.document_role(d.section, d.title, d.file_type) AS role) r
    WHERE d.is_current AND r.role IS NOT NULL
) chosen
WHERE (role = 'regulation' AND n = 1) OR (role = 'criteria' AND n <= 2);
