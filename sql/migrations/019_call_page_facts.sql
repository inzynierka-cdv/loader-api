-- Facts and documents that a site's own reader (app/core/parsers/sites/) takes from a call page's fixed places, and
-- the first use of them: the call's page checks what the portal's beneficiary filter says about company size.
--
-- A page's facts belong to the file that brought them. When a newer version of the page lands, the facts it no longer
-- has keep the older file's id, and the views below leave them out: the page row always carries its newest file. So a
-- section that disappears takes its fact with it, which a snapshot of the facts could not do once none were left.

-- The reader that read the page (contracts/call_page.yaml, parser.page.sites); NULL: the generic reading only
ALTER TABLE silver.call_page ADD COLUMN site text;

CREATE TABLE silver.call_page_fact (
    url          text        NOT NULL REFERENCES silver.call_page (url) ON DELETE CASCADE,
    -- One of FIELDS in app/core/parsers/sites/base.py
    field        text        NOT NULL,
    -- Position among the values of one field; 1 for a field with one value
    ordinal      integer     NOT NULL,
    value        text        NOT NULL,
    last_seen_at timestamptz NOT NULL,
    _file_id     bigint      NOT NULL REFERENCES ops.files (id),
    PRIMARY KEY (url, field, ordinal)
);

CREATE TABLE silver.call_page_document (
    url          text        NOT NULL REFERENCES silver.call_page (url) ON DELETE CASCADE,
    -- Position on the page
    ordinal      integer     NOT NULL,
    doc_url      text        NOT NULL,
    title        text,
    -- The page's section that lists it (regulation, criteria, application_form, agreement, links)
    section      text        NOT NULL,
    -- pdf, docx, zip, ...; NULL for a web page
    file_type    text,
    -- false once the page marks it outdated
    is_current   boolean     NOT NULL,
    last_seen_at timestamptz NOT NULL,
    _file_id     bigint      NOT NULL REFERENCES ops.files (id),
    PRIMARY KEY (url, ordinal)
);

-- What each page says in its newest version
CREATE VIEW silver.v_page_fact AS
SELECT f.url, p.site, f.field, f.ordinal, f.value
FROM silver.call_page_fact f
JOIN silver.call_page p ON p.url = f.url AND p._file_id = f._file_id;

CREATE VIEW silver.v_page_document AS
SELECT d.url, p.site, d.ordinal, d.doc_url, d.title, d.section, d.file_type, d.is_current
FROM silver.call_page_document d
JOIN silver.call_page p ON p.url = d.url AND p._file_id = d._file_id;

-- ... for the calls whose page it is (silver.v_call_page: a URL of one offer only)
CREATE VIEW silver.v_call_page_fact AS
SELECT c.call_number, c.offer_id, f.url, f.site, f.field, f.ordinal, f.value
FROM silver.v_call_page c
JOIN silver.v_page_fact f USING (url);

-- Whether a text on who may apply lets companies in, in so many words: by name (przedsiębiorstwa, przedsiębiorcy, MŚP,
-- firmy), by what they do (prowadzący działalność gospodarczą), by legal form (spółki; osoby prawne, but not those of
-- a church), or as anyone (każdy podmiot, wszystkie podmioty). "Osobowość prawna" names no legal person: associations
-- have it too. Generous on purpose: for a list saying "not for companies" the page can only take the fact away, so a
-- word too many costs a fact, never makes a wrong exclusion.
CREATE FUNCTION silver.admits_companies(body text) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
    SELECT body ~* (
        'przedsi[eę]bior|\mm[śs]p\M|\mfirm|działalno[śs]\w*\s+gospodarcz|\mspół(k|ek)'
        '|\m(osob(a|y|ie|ę|ą|om|ami|ach)|osób)\s+prawn\w*\M(?!\s+(kości|związk))'
        '|każd\w*\s+podmiot|wszystki\w*\s+podmiot|mid-?caps?'
    )
$$;

-- Whether a text names a group that companies may be part of without the text saying so, or companies of a trade
-- rather than of a size. These follow the portal's own types that may be companies (beneficiary_type.business =
-- 'maybe'):
--   * providers of services (public, social, transport);
--   * health care (podmioty lecznicze, instytucje ochrony zdrowia, uzdrowiska);
--   * business support (instytucje otoczenia biznesu, parki, inkubatory, klastry);
--   * the portal's general types Partnerstwa, Służby publiczne, Instytucje nauki i edukacji;
--   * operators and carriers, private and non-public bodies;
--   * social housing (TBS, SIM), the social economy;
--   * farmers and fishers, financial institutions, school owners;
--   * anyone conducting an activity other than a business (which admits_companies counts);
--   * companies of a trade (przedsiębiorstwa wodociągowo-kanalizacyjne, realizujące cele publiczne; spółki prawa
--     handlowego).
-- A page naming one can confirm neither that a call is not for companies nor that the sizes it names are all the
-- companies it admits. A place's name is no group: Uzdrowiskowa Gmina Miejska, OF Partnerstwa Lider Pojezierzy.
CREATE FUNCTION silver.may_admit_companies(body text) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
    SELECT body ~* (
        'świadcz\w*\s+usług|lecznicz|ochron\w*\s+zdrowia|\muzdrowisk(o|a|u|iem|om|ami|ach)?\M'
        '|otoczeni\w*\s+biznes|wspieraj\w*\s+biznes|inkubator|\mpark\w*\s+(naukow|technolog|przemysł)|\mklast(er|r)'
        '|(^|[•:;,–−-])\s*partnerstw(a|o)\M(?!\s+(lider|powiat))|służb\w*\s+publiczn|nauki\s+i\s+edukacji'
        '|\moperator|przewoźni|prywatn|niepubliczn|towarzyst\w*\s+budownictw|inicjatyw\w*\s+mieszkaniow'
        '|ekonomii\s+społ|spółdziel\w*\s+(socjaln|pracy|produkc)|\mrolni(k|cy|ków|kom|kami)\M'
        '|\mryba(k|cy|ków|kom|kami)\M|do\s+rybactwa|instytucj\w*\s+finansow|\mbank|pożyczkow|poręczeniow'
        '|organ\w*\s+prowadząc|prowadząc\w*\s+działalno\w*\M(?!\s+gospodarcz)'
        '|przedsiębiorstw\w*\s+(wodociąg|wodno|realizując|świadcząc|kolej|energet|ciepłow|komunal|transport'
        '|komunikac|przewoz|gospodark|użyteczn)|spół(k|ek)\w*\s+(prawa\s+handlowego|komunal|kolej|wodn)'
    )
$$;

-- The company sizes a text on who may apply names: mikro-, małe, średnie, duże przedsiębiorstwa; MŚP is micro, small
-- and medium; mid-caps, "MŚP lub duże" and "inne niż MŚP" are large. A size word counts only a few words before
-- "przedsiębior...", so "Gmina Dobrzyniewo Duże" is no large company.
CREATE FUNCTION silver.sizes_named(body text) RETURNS text[]
LANGUAGE sql IMMUTABLE AS $$
    SELECT array_remove(ARRAY[
        CASE WHEN body ~* '\mmikro|\mm[śs]p\M' THEN 'micro' END,
        CASE WHEN body ~* '\mma[łl](e|ych|ym|ego|ymi|a)\M[^.;:]{0,40}?przedsi[eę]bior|\mm[śs]p\M' THEN 'small' END,
        CASE WHEN body ~* '\mśredni(e|ch|m|ego|mi|a)\M[^.;:]{0,30}?przedsi[eę]bior|\mm[śs]p\M' THEN 'medium' END,
        CASE WHEN body ~* (
            '\mduż(e|ych|ym|ego|ymi|a)\M[^.;:]{0,30}?przedsi[eę]bior|\mm[śs]p\M\s*(lub|i|oraz|albo|,)\s*duż'
            '|mid-?caps?|\minn\w*\s+niż\s+(mikro|ma[łl]|m[śs]p)'
        ) THEN 'large' END
    ], NULL)
$$;

-- What the call page's section on who may apply says to a claim of a list of beneficiary types (claimed: the sizes the
-- list admits; NULL: the list says the call is not for companies):
--   confirmed     the page says the same: for NULL, no company and no group that may hold one; for sizes, companies
--                 at all when the list admits every size, else only sizes the list admits and no other companies;
--   contradicted  the page says otherwise: companies for NULL, or a size the list does not admit;
--   unconfirmed   no page yet; for NULL, a page naming a group that may hold companies; for sizes, a page naming no
--                 company, companies without their size, or beside its sizes other companies or such a group.
CREATE FUNCTION silver.page_verdict(claimed text[], who_may_apply text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN who_may_apply IS NULL THEN 'unconfirmed'
        WHEN claimed IS NULL THEN
            CASE
                WHEN silver.admits_companies(who_may_apply) THEN 'contradicted'
                WHEN silver.may_admit_companies(who_may_apply) THEN 'unconfirmed'
                ELSE 'confirmed'
            END
        WHEN NOT silver.sizes_named(who_may_apply) <@ claimed THEN 'contradicted'
        WHEN NOT silver.admits_companies(who_may_apply) THEN 'unconfirmed'
        WHEN claimed @> ARRAY['micro', 'small', 'medium', 'large'] THEN 'confirmed'
        WHEN cardinality(silver.sizes_named(who_may_apply)) > 0
             AND NOT silver.may_admit_companies(who_may_apply) THEN 'confirmed'
        ELSE 'unconfirmed'
    END
$$;

-- One claim about company size per list of beneficiary types (one call, scheme and confidence), and what the call's
-- own page says to it. The portal tags calls by hand and sometimes wrongly (a call for small and medium companies
-- tagged as central administration only), so a list excludes for sure only when the page agrees. A list with no
-- company type but one that may be companies (health care, partnerships) claims nothing: no page can contradict it.
CREATE VIEW silver.v_beneficiary_size_claim AS
WITH statement AS (
    SELECT call_number, scheme, confidence, business, sizes, beneficiary IS NULL AS unmapped
    FROM silver.v_call_beneficiary_statement
),
list AS (
    SELECT call_number, scheme, confidence,
           bool_or(unmapped OR business = 'maybe') AS open_question
    FROM statement
    GROUP BY call_number, scheme, confidence
),
admitted AS (
    SELECT DISTINCT s.call_number, s.scheme, s.confidence, size
    FROM statement s
    CROSS JOIN LATERAL unnest(COALESCE(s.sizes, ARRAY['micro', 'small', 'medium', 'large'])) AS size
    WHERE s.business = 'yes'
),
claim AS (
    SELECT l.call_number, l.scheme, l.confidence, l.open_question,
           array_agg(a.size ORDER BY a.size) FILTER (WHERE a.size IS NOT NULL) AS sizes
    FROM list l
    LEFT JOIN admitted a USING (call_number, scheme, confidence)
    GROUP BY l.call_number, l.scheme, l.confidence, l.open_question
)
SELECT c.call_number, c.scheme, c.confidence, c.open_question, c.sizes,
       w.url AS page_url, w.value AS who_may_apply,
       silver.page_verdict(c.sizes, w.value) AS verdict
FROM claim c
LEFT JOIN silver.v_call_page_fact w
       ON w.call_number = c.call_number AND w.field = 'who_may_apply' AND w.ordinal = 1
WHERE c.sizes IS NOT NULL OR NOT c.open_question;

-- 018 took a list at its word. Now, as SIZE criteria:
--   * the sizes a list admits; hard only when nothing else on the list is open and the page confirms them;
--   * not for companies (SIZE flag 'no') when the list admits no company and nothing on it is open; hard only when the
--     page confirms it;
--   * nothing when the page contradicts the list (ops.v_beneficiary_conflicts): unknown, not excluded.
CREATE OR REPLACE VIEW silver.v_beneficiary_size AS
SELECT c.call_number, 'SIZE'::text AS code, 'in'::text AS operator, size AS value_text,
       NULL::numeric AS value_num, NULL::numeric AS value_num_to,
       CASE WHEN NOT c.open_question AND c.verdict = 'confirmed' THEN 'hard' ELSE 'soft' END AS strictness,
       c.confidence, c.scheme AS value_origin
FROM silver.v_beneficiary_size_claim c
CROSS JOIN LATERAL unnest(c.sizes) AS size
WHERE c.verdict <> 'contradicted'
UNION ALL
SELECT c.call_number, 'SIZE', 'flag', 'no', NULL, NULL,
       CASE WHEN c.verdict = 'confirmed' THEN 'hard' ELSE 'soft' END, c.confidence, c.scheme
FROM silver.v_beneficiary_size_claim c
WHERE c.sizes IS NULL AND NOT c.open_question AND c.verdict <> 'contradicted';

-- Lists of beneficiary types the call's own page contradicts. One of the two is wrong, and neither excludes anybody
-- until someone looks: a wrong alias is fixed in a migration, a wrong tag waits for the portal.
CREATE VIEW ops.v_beneficiary_conflicts AS
SELECT call_number, scheme, sizes AS claimed_sizes, silver.sizes_named(who_may_apply) AS page_sizes,
       page_url, left(who_may_apply, 500) AS who_may_apply
FROM silver.v_beneficiary_size_claim
WHERE verdict = 'contradicted';

-- Pages of a site with a reader on which the reader missed what that site always has: the template changed, or the
-- page is no call (an error page, a redirect to a list). Its facts are then missing, never wrong.
CREATE VIEW ops.v_parser_drift AS
WITH required (site, field) AS (
    VALUES ('funduszeunijne', 'who_may_apply'), ('funduszeunijne', 'status')
)
SELECT p.site, p.url, r.field AS missing, p.last_seen_at
FROM silver.call_page p
JOIN required r ON r.site = p.site
WHERE NOT EXISTS (SELECT 1 FROM silver.v_page_fact f WHERE f.url = p.url AND f.field = r.field);
