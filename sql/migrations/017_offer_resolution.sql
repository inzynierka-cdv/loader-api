-- One offer is one call, whichever sources list it (entity resolution).
--
-- Until now an offer was COALESCE(canonical_url, call_number). The FENG schedule, the national XLSX table and the funds
-- portal each link the same call differently, so one call made two or three offers and a company saw it as many times.
-- An offer is now a connected component of a graph: listings (silver.call rows) are the nodes and silver.v_offer_edge
-- gives the edges, strongest first:
--   1. the same official call number (call_code);
--   2. the same canonical link;
--   3. a match of attributes (silver.v_call_match): programme, action, deadlines within three days, institution, and
--      no other candidate on either side.
-- Two listings with different call numbers never share an offer, whatever links them (a cannot-link constraint).
-- app/core/offer_resolution.py finds the components (union-find) at the start of every refresh_marts, so the marts
-- always group listings by them. Between two refreshes the trigger gives a new listing a provisional offer.

-- The 2021-2027 programmes as the sources write them. The national XLSX table and the portal call every regional
-- programme "RP", so a regional call is told apart by its voivodeship: its key is RP:<voivodeship>.
CREATE TABLE silver.programme (
    code         text PRIMARY KEY,
    region_code  text REFERENCES silver.region,
    -- Case-insensitive pattern for the programme's name in the `program` column; a call number's prefix comes first
    name_pattern text NOT NULL
);

INSERT INTO silver.programme (code, region_code, name_pattern) VALUES
    ('FENG', NULL, '\mFENG\M|Nowoczesn\w* Gospodark'),
    ('FERS', NULL, '\mFERS\M|Rozw[oó]j\w* Społeczn'),
    ('FENX', NULL, '\mFENX\M|\mFEnIKS\M|Infrastruktur\w*,? Klimat'),
    ('FEPW', NULL, '\mFEPW\M|Polsk\w* Wschodni'),
    ('FERC', NULL, '\mFERC\M|Rozw[oó]j\w* Cyfrow'),
    -- The portal shortens Fundusze Europejskie dla Rybactwa to FER; its call numbers start with FEDR
    ('FEDR', NULL, '\mFEDR\M|^FER$|Rybactw'),
    ('RP', NULL, '^(RP|Regional programmes|Program\w* regionaln\w*)$'),
    ('FEDS', 'dolnośląskie', '\mFEDS\M|dla Dolnego Śląska'),
    ('FEKP', 'kujawsko-pomorskie', '\mFEKP\M|dla Kujaw i Pomorza'),
    ('FELU', 'lubelskie', '\mFELU\M|dla Lubelskiego'),
    ('FELB', 'lubuskie', '\mFELB\M|dla Lubuskiego'),
    ('FELD', 'łódzkie', '\mFELD\M|dla Łódzkiego'),
    ('FEMP', 'małopolskie', '\mFEMP\M|dla Małopolski'),
    ('FEMA', 'mazowieckie', '\mFEMA\M|dla Mazowsza'),
    ('FEOP', 'opolskie', '\mFEOP\M|dla Opolskiego'),
    ('FEPK', 'podkarpackie', '\mFEPK\M|dla Podkarpacia'),
    ('FEPD', 'podlaskie', '\mFEPD\M|dla Podlaskiego'),
    ('FEPM', 'pomorskie', '\mFEPM\M|dla Pomorza(?! Zachodniego)'),
    ('FESL', 'śląskie', '\mFESL\M|dla Śląskiego'),
    ('FESW', 'świętokrzyskie', '\mFESW\M|dla Świętokrzyskiego'),
    ('FEWM', 'warmińsko-mazurskie', '\mFEWM\M|dla Warmii i Mazur'),
    ('FEWP', 'wielkopolskie', '\mFEWP\M|dla Wielkopolski'),
    ('FEPZ', 'zachodniopomorskie', '\mFEPZ\M|dla Pomorza Zachodniego');

-- The programme a listing belongs to: from its call number's prefix, else from the programme's name. A listing that
-- says only "RP" takes its single voivodeship (`region`); with none or several it has no key. NULL: not a Polish
-- 2021-2027 programme (an NFOŚiGW programme, an EU one), so it is never matched by attributes.
CREATE FUNCTION silver.programme_key(program text, call_code text, region text) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN p.code = 'RP' THEN 'RP:' || region
        WHEN p.region_code IS NOT NULL THEN 'RP:' || p.region_code
        ELSE p.code
    END
    FROM silver.programme p
    WHERE CASE
        WHEN call_code IS NOT NULL THEN p.code = substring(call_code FROM '^[A-Z]+')
        ELSE program ~* p.name_pattern
    END
    ORDER BY p.code
    LIMIT 1
$$;

-- The programme's action as two numbers without leading zeros: "Działanie 02.06", "2.6 Granty" and FENG.02.06-IP…
-- are all 2.6. The call number comes first, because the measure column is free text.
CREATE FUNCTION silver.action_code(measure text, call_code text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT m[1]::int || '.' || m[2]::int
    FROM (VALUES (COALESCE(
        regexp_match(call_code, '^[A-Z]+\.(\d{2})\.(\d{2})-'),
        regexp_match(measure, '(?:^|\D)(\d{1,2})\.(\d{1,2})(?!\d)')
    ))) AS v(m)
$$;

-- An institution's name for comparison: lower case, without the remarks in parentheses the FENG schedule adds and
-- without punctuation. Abbreviations are not expanded: no source writes PARP where another writes the full name.
CREATE FUNCTION silver.institution_key(name text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT NULLIF(btrim(regexp_replace(
        regexp_replace(lower(name), '\([^)]*\)', ' ', 'g'),
        '[^[:alnum:]]+', ' ', 'g'
    )), '')
$$;

-- What each listing says about which call it is, in a form that compares across sources
CREATE VIEW silver.v_call_identity AS
SELECT c.call_number,
       c.source,
       c.call_code,
       silver.programme_key(c.program, c.call_code, r.region_code) AS programme,
       silver.action_code(c.measure, c.call_code) AS action,
       silver.institution_key(c.institution_name) AS institution,
       (c.opens_at AT TIME ZONE 'Europe/Warsaw')::date AS opens_on,
       (c.closes_at AT TIME ZONE 'Europe/Warsaw')::date AS closes_on,
       COALESCE(c.approximate_deadline, false) AS approximate_deadline
FROM silver.call c
LEFT JOIN LATERAL (
    SELECT min(x.region_code) AS region_code
    FROM silver.call_region x
    WHERE x.call_number = c.call_number AND x.region_code NOT IN ('country', 'eu')
    HAVING count(*) = 1
) r ON true;

-- Pairs of listings from different sources that describe the same call though neither has the other's number or
-- link: the FENG schedule and the national table both list "2.33" of BGK from 28.10 to 28.01. Precision comes first:
-- both deadlines must be known and exact (a quarter is not a date), an institution given on both sides must agree,
-- and each listing must be the only candidate in the other's source, so two rounds of one action never merge.
CREATE VIEW silver.v_call_match AS
WITH identity AS (
    SELECT *
    FROM silver.v_call_identity
    WHERE programme IS NOT NULL
      AND action IS NOT NULL
      AND closes_on IS NOT NULL
      AND NOT approximate_deadline
), pair AS (
    SELECT a.call_number AS a, b.call_number AS b, a.source AS a_source, b.source AS b_source
    FROM identity a
    JOIN identity b
      ON b.programme = a.programme
     AND b.action = a.action
     AND b.source <> a.source
     AND abs(b.closes_on - a.closes_on) <= 3
     AND (a.opens_on IS NULL OR b.opens_on IS NULL OR abs(b.opens_on - a.opens_on) <= 3)
     AND (a.institution IS NULL OR b.institution IS NULL OR b.institution = a.institution)
     AND (a.call_code IS NULL OR b.call_code IS NULL OR b.call_code = a.call_code)
), counted AS (
    SELECT a, b,
           count(*) OVER (PARTITION BY a, b_source) AS a_candidates,
           count(*) OVER (PARTITION BY b, a_source) AS b_candidates
    FROM pair
)
SELECT a, b
FROM counted
WHERE a < b AND a_candidates = 1 AND b_candidates = 1;

-- The graph's edges, strongest first. A group sharing a number or a link is joined to its first listing (a star), so
-- the edges grow with the listings, not with their pairs.
CREATE VIEW silver.v_offer_edge AS
SELECT 1 AS strength, first AS a, call_number AS b
FROM (
    SELECT call_number, min(call_number) OVER (PARTITION BY call_code) AS first
    FROM silver.call
    WHERE call_code IS NOT NULL
) same_code
WHERE call_number <> first
UNION ALL
SELECT 2, first, call_number
FROM (
    SELECT call_number, min(call_number) OVER (PARTITION BY canonical_url) AS first
    FROM silver.call
    WHERE canonical_url IS NOT NULL
) same_link
WHERE call_number <> first
UNION ALL
SELECT 3, a, b
FROM silver.v_call_match;

-- An offer merged into another is gone, but its id may sit in a user's shortlist or a shared link: it answers under
-- the id it joined. Chains are kept flat, so one lookup is enough.
CREATE TABLE silver.offer_alias (
    alias_id  bigint      PRIMARY KEY,
    offer_id  bigint      NOT NULL REFERENCES silver.offer ON DELETE CASCADE,
    merged_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON silver.offer_alias (offer_id);

-- A new listing's provisional offer until the next resolution: the offer of a listing with the same call number, else
-- of one with the same link (unless that offer has another number), else a new one. A listing whose number and link
-- did not change keeps its offer, which is how resolution's own updates pass through.
CREATE OR REPLACE FUNCTION silver.assign_offer() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    found_offer bigint;
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.offer_id IS NOT NULL
       AND NEW.call_code IS NOT DISTINCT FROM OLD.call_code
       AND NEW.canonical_url IS NOT DISTINCT FROM OLD.canonical_url THEN
        RETURN NEW;
    END IF;

    -- An upsert fires BEFORE INSERT for a row that exists and is then updated instead; the update decides
    IF TG_OP = 'INSERT' THEN
        SELECT offer_id INTO found_offer FROM silver.call WHERE call_number = NEW.call_number;
        IF FOUND THEN
            NEW.offer_id := found_offer;
            RETURN NEW;
        END IF;
    END IF;

    IF NEW.call_code IS NOT NULL THEN
        SELECT min(offer_id) INTO found_offer
        FROM silver.call
        WHERE call_code = NEW.call_code AND call_number <> NEW.call_number;
    END IF;

    IF found_offer IS NULL AND NEW.canonical_url IS NOT NULL THEN
        SELECT min(c.offer_id) INTO found_offer
        FROM silver.call c
        WHERE c.canonical_url = NEW.canonical_url
          AND c.call_number <> NEW.call_number
          AND NOT EXISTS (
              SELECT 1 FROM silver.call o
              WHERE o.offer_id = c.offer_id AND o.call_code <> NEW.call_code
          );
    END IF;

    IF found_offer IS NULL AND TG_OP = 'UPDATE' THEN
        found_offer := OLD.offer_id;
    END IF;

    IF found_offer IS NULL THEN
        INSERT INTO silver.offer (title, url, first_seen_at, last_seen_at)
        VALUES (NEW.title, NEW.url, NEW.last_seen_at, NEW.last_seen_at)
        RETURNING offer_id INTO found_offer;
    END IF;

    NEW.offer_id := found_offer;
    RETURN NEW;
END
$$;

-- The offer's title, link and dates are set by resolution in one statement, not by a trigger per deleted listing
DROP TRIGGER IF EXISTS call_refresh_offer_after_delete ON silver.call;
DROP FUNCTION IF EXISTS silver.on_call_delete();
DROP FUNCTION IF EXISTS silver.refresh_offer_meta(text);
ALTER TABLE silver.offer DROP COLUMN IF EXISTS canonical_key;

-- sync_call_derived rebuilds a listing's regions, groups, themes and criteria. Moving the listing to another offer
-- changes none of them, so that update skips it: resolution moves many listings at once. An update that changes
-- nothing at all still runs it, as before.
DROP TRIGGER call_sync_derived ON silver.call;
CREATE TRIGGER call_sync_derived
    AFTER INSERT ON silver.call
    FOR EACH ROW EXECUTE FUNCTION silver.sync_call_derived();
CREATE TRIGGER call_sync_derived_on_update
    AFTER UPDATE ON silver.call
    FOR EACH ROW
    WHEN (OLD.offer_id IS NOT DISTINCT FROM NEW.offer_id
          OR to_jsonb(OLD) - 'offer_id' IS DISTINCT FROM to_jsonb(NEW) - 'offer_id')
    EXECUTE FUNCTION silver.sync_call_derived();
