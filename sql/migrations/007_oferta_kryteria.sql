-- Canonical offer above the source listing, plus the eligibility rules and the application
-- checklist the assistant reads. The loader still upserts silver.call by call_number.
-- Triggers fill offer_id, the bridges and the criteria from columns that already land.

CREATE TABLE silver.offer (
    offer_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    canonical_key   text        NOT NULL UNIQUE,
    title              text        NOT NULL,
    url                text        NOT NULL,
    first_seen_at  timestamptz NOT NULL,
    last_seen_at  timestamptz NOT NULL
);

ALTER TABLE silver.call
    ADD COLUMN offer_id bigint REFERENCES silver.offer;
CREATE INDEX ON silver.call (offer_id);

CREATE TABLE silver.region (
    code    text PRIMARY KEY,
    name  text NOT NULL,
    level text NOT NULL CHECK (level IN ('voivodeship', 'country', 'eu'))
);

INSERT INTO silver.region (code, name, level) VALUES
    ('dolnośląskie', 'dolnośląskie', 'voivodeship'),
    ('kujawsko-pomorskie', 'kujawsko-pomorskie', 'voivodeship'),
    ('lubelskie', 'lubelskie', 'voivodeship'),
    ('lubuskie', 'lubuskie', 'voivodeship'),
    ('łódzkie', 'łódzkie', 'voivodeship'),
    ('małopolskie', 'małopolskie', 'voivodeship'),
    ('mazowieckie', 'mazowieckie', 'voivodeship'),
    ('opolskie', 'opolskie', 'voivodeship'),
    ('podkarpackie', 'podkarpackie', 'voivodeship'),
    ('podlaskie', 'podlaskie', 'voivodeship'),
    ('pomorskie', 'pomorskie', 'voivodeship'),
    ('śląskie', 'śląskie', 'voivodeship'),
    ('świętokrzyskie', 'świętokrzyskie', 'voivodeship'),
    ('warmińsko-mazurskie', 'warmińsko-mazurskie', 'voivodeship'),
    ('wielkopolskie', 'wielkopolskie', 'voivodeship'),
    ('zachodniopomorskie', 'zachodniopomorskie', 'voivodeship'),
    ('country', 'Poland', 'country'),
    ('eu', 'European Union', 'eu');

CREATE TABLE silver.support_form (
    code       text PRIMARY KEY,
    frontend_code text NOT NULL,
    name     text NOT NULL
);

INSERT INTO silver.support_form (code, frontend_code, name) VALUES
    ('grant', 'GRANT', 'Grant'),
    ('lump_sum', 'LUMP_SUM', 'Lump sum'),
    ('cascade_grant', 'CASCADE_GRANT', 'Cascade grant'),
    ('loan', 'LOAN', 'Loan'),
    ('voucher', 'VOUCHER', 'Voucher'),
    ('other', 'OTHER', 'Other');

CREATE TABLE silver.theme (
    code   text PRIMARY KEY,
    name text NOT NULL
);

INSERT INTO silver.theme (code, name) VALUES
    ('DIGITALISATION', 'Cyfryzacja'),
    ('R_AND_D', 'Badania i rozwój (B+R)'),
    ('ENERGY_EFFICIENCY', 'Efektywność energetyczna'),
    ('RENEWABLES', 'Odnawialne źródła energii'),
    ('EXPORT', 'Eksport i ekspansja zagraniczna'),
    ('TRAINING', 'Szkolenia pracowników'),
    ('INVESTMENT', 'Inwestycje (maszyny, budynki)'),
    ('STARTUP', 'Start działalności'),
    ('OTHER', 'Inne');

-- Empty until a source actually publishes PKD codes. The bridge stays unused until then.
CREATE TABLE silver.pkd (
    code    text PRIMARY KEY,
    name  text,
    dzial  text,
    section text
);

CREATE TABLE silver.call_region (
    call_number text NOT NULL REFERENCES silver.call ON DELETE CASCADE,
    region_code   text NOT NULL REFERENCES silver.region,
    PRIMARY KEY (call_number, region_code)
);

CREATE TABLE silver.call_pkd (
    call_number text NOT NULL REFERENCES silver.call ON DELETE CASCADE,
    pkd_code      text NOT NULL REFERENCES silver.pkd,
    polarity         text NOT NULL CHECK (polarity IN ('allowed', 'excluded')),
    PRIMARY KEY (call_number, pkd_code, polarity)
);

CREATE TABLE silver.call_group (
    call_number text NOT NULL REFERENCES silver.call ON DELETE CASCADE,
    group_code    text NOT NULL CHECK (group_code IN (
        'sme', 'micro', 'small', 'medium', 'large',
        'consortium', 'startup', 'research_body', 'local_authority', 'other'
    )),
    PRIMARY KEY (call_number, group_code)
);

CREATE TABLE silver.call_theme (
    call_number text NOT NULL REFERENCES silver.call ON DELETE CASCADE,
    theme_code    text NOT NULL REFERENCES silver.theme,
    confidence      text NOT NULL CHECK (confidence IN ('source_filter', 'column', 'heuristic', 'document', 'unknown')),
    PRIMARY KEY (call_number, theme_code)
);

-- Nullable value columns cannot sit in a primary key: NULL is distinct from NULL.
CREATE TABLE silver.criterion (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    call_number   text    NOT NULL REFERENCES silver.call ON DELETE CASCADE,
    code            text    NOT NULL,
    operator       text    NOT NULL CHECK (operator IN ('eq', 'lte', 'gte', 'between', 'in', 'not_in', 'flag')),
    value_text  text,
    value_num    numeric,
    value_num_to numeric,
    strictness       text    NOT NULL CHECK (strictness IN ('hard', 'soft')),
    confidence        text    NOT NULL CHECK (confidence IN ('source_filter', 'column', 'heuristic', 'document', 'unknown')),
    value_origin    text
);

CREATE UNIQUE INDEX criterion_grain ON silver.criterion (
    call_number, code, operator, value_text, value_num, value_num_to
) NULLS NOT DISTINCT;
CREATE INDEX ON silver.criterion (call_number, code);

CREATE TABLE silver.requirement (
    call_number   text        NOT NULL,
    section         text        NOT NULL,
    title          text        NOT NULL,
    code            text        NOT NULL CHECK (code IN ('attachment', 'field', 'declaration', 'indicator')),
    valid_from     timestamptz NOT NULL,
    valid_to       timestamptz,
    requirement_title   text        NOT NULL,
    mandatory    boolean     NOT NULL DEFAULT true,
    application_section text        CHECK (application_section IN (
        'applicant', 'project', 'costs', 'schedule', 'indicators', 'declarations'
    )),
    PRIMARY KEY (call_number, section, title, code, valid_from),
    FOREIGN KEY (call_number, section, title, valid_from)
        REFERENCES silver.document_version (call_number, section, title, valid_from) ON DELETE CASCADE,
    FOREIGN KEY (call_number, section, title)
        REFERENCES silver.document (call_number, section, title) ON DELETE CASCADE
);
CREATE UNIQUE INDEX requirement_open ON silver.requirement (call_number, section, title, code) WHERE valid_to IS NULL;

-- One episode per content hash change. The key is (listing, valid_from), same as document_version:
-- the same hash can come back later and must not reuse the earlier interval.
CREATE TABLE silver.call_change (
    call_number   text        NOT NULL REFERENCES silver.call ON DELETE CASCADE,
    valid_from     timestamptz NOT NULL,
    valid_to       timestamptz,
    _row_hash      text        NOT NULL,
    title          text        NOT NULL,
    opens_at       timestamptz,
    closes_at       timestamptz,
    amount_min      numeric(18,2),
    amount_max      numeric(18,2),
    currency         char(3),
    budget_pln     numeric(16,2),
    for_sme        boolean,
    support_form text,
    PRIMARY KEY (call_number, valid_from)
);
CREATE UNIQUE INDEX call_change_open ON silver.call_change (call_number) WHERE valid_to IS NULL;

CREATE FUNCTION silver.source_priority(source text) RETURNS integer
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE source
        WHEN 'parp_calls' THEN 1
        WHEN 'portal' THEN 2
        WHEN 'xlsx' THEN 3
        WHEN 'feng' THEN 4
        WHEN 'govpl' THEN 5
        WHEN 'sedia' THEN 6
        ELSE 9
    END
$$;

CREATE FUNCTION silver.region_code(raw text) RETURNS text
LANGUAGE sql STABLE AS $$
    WITH cleaned AS (
        SELECT lower(btrim(regexp_replace(raw, '^(województwo|voivodeship)\s+', '', 'i'))) AS v
    )
    SELECT CASE
        WHEN v IN ('polska', 'kraj', 'cała polska', 'cala polska', 'ogólnopolski', 'ogolnopolski', 'cały kraj', 'country') THEN 'country'
        WHEN v IN ('ue', 'eu', 'unia europejska') THEN 'eu'
        ELSE (SELECT r.code FROM silver.region r WHERE r.code = cleaned.v)
    END
    FROM cleaned
    WHERE v IS NOT NULL AND v <> ''
$$;

CREATE FUNCTION silver.support_form_code(raw text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE lower(btrim(raw))
        WHEN 'dotacja' THEN 'grant'
        WHEN 'grant' THEN 'grant'
        WHEN 'dotacja_ryczaltowa' THEN 'lump_sum'
        WHEN 'dotacja ryczałtowa' THEN 'lump_sum'
        WHEN 'dotacja ryczaltowa' THEN 'lump_sum'
        WHEN 'lump_sum' THEN 'lump_sum'
        WHEN 'grant_kaskadowy' THEN 'cascade_grant'
        WHEN 'cascade_grant' THEN 'cascade_grant'
        WHEN 'pozyczka' THEN 'loan'
        WHEN 'pożyczka' THEN 'loan'
        WHEN 'loan' THEN 'loan'
        WHEN 'bon' THEN 'voucher'
        WHEN 'voucher' THEN 'voucher'
        WHEN 'inne' THEN 'other'
        WHEN 'other' THEN 'other'
        ELSE CASE WHEN raw IS NULL OR btrim(raw) = '' THEN NULL ELSE 'other' END
    END
$$;

-- Size words and a few applicant kinds we can see in audience. Unrecognised text becomes `inne`.
CREATE FUNCTION silver.call_groups(for_sme boolean, audience text[]) RETURNS SETOF text
LANGUAGE plpgsql STABLE AS $$
DECLARE
    item text;
    folded text;
    matched boolean;
    bucket text[] := '{}';
BEGIN
    IF audience IS NOT NULL THEN
        FOREACH item IN ARRAY audience LOOP
            folded := lower(btrim(item));
            IF folded IS NULL OR folded = '' THEN
                CONTINUE;
            END IF;
            matched := false;
            IF folded ~ 'konsorc' THEN
                bucket := array_append(bucket, 'consortium');
                matched := true;
            END IF;
            IF folded ~ 'start-?up' OR folded ~ 'start up' THEN
                bucket := array_append(bucket, 'startup');
                matched := true;
            END IF;
            IF folded ~ 'nauk' THEN
                bucket := array_append(bucket, 'research_body');
                matched := true;
            END IF;
            IF folded ~ '\mjst\M' OR folded ~ 'samorz' THEN
                bucket := array_append(bucket, 'local_authority');
                matched := true;
            END IF;
            IF folded ~ 'mikro' THEN
                bucket := array_append(bucket, 'micro');
                matched := true;
            END IF;
            IF folded ~ 'mał' OR folded ~ '\mmale\M' OR folded ~ '\mmalych\M' THEN
                bucket := array_append(bucket, 'small');
                matched := true;
            END IF;
            IF folded ~ 'średn' OR folded ~ 'sredn' THEN
                bucket := array_append(bucket, 'medium');
                matched := true;
            END IF;
            IF folded ~ 'duż' OR folded ~ '\mduze\M' OR folded ~ '\mduzych\M' THEN
                bucket := array_append(bucket, 'large');
                matched := true;
            END IF;
            IF NOT matched AND (folded ~ 'mśp' OR folded ~ '\mmsp\M' OR folded ~ 'przedsiębior' OR folded ~ 'przedsiebior') THEN
                bucket := array_append(bucket, 'sme');
                matched := true;
            END IF;
            IF NOT matched THEN
                bucket := array_append(bucket, 'other');
            END IF;
        END LOOP;
    END IF;
    IF for_sme IS TRUE AND NOT (
        'sme' = ANY (bucket) OR 'micro' = ANY (bucket) OR 'small' = ANY (bucket) OR 'medium' = ANY (bucket)
    ) THEN
        bucket := array_append(bucket, 'sme');
    END IF;
    RETURN QUERY SELECT DISTINCT unnest(bucket);
END
$$;

CREATE FUNCTION silver.refresh_offer_meta(canon_key text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    win record;
BEGIN
    SELECT s.title, s.url, s.last_seen_at
    INTO win
    FROM (
        SELECT title, url, last_seen_at, silver.source_priority(source) AS source_rank
        FROM silver.call
        WHERE COALESCE(canonical_url, call_number) = canon_key
    ) s
    ORDER BY s.source_rank, s.last_seen_at DESC
    LIMIT 1;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    UPDATE silver.offer
    SET title = win.title,
        url = win.url,
        last_seen_at = GREATEST(last_seen_at, win.last_seen_at)
    WHERE canonical_key = canon_key;
END
$$;

-- The winning listing names the offer. Other listings of the same link share offer_id.
CREATE FUNCTION silver.assign_offer() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    canon_key text;
    oid bigint;
    win_title text;
    win_url text;
    win_seen timestamptz;
    first_seen timestamptz;
BEGIN
    IF pg_trigger_depth() > 1 THEN
        RETURN NEW;
    END IF;

    canon_key := COALESCE(NEW.canonical_url, NEW.call_number);

    SELECT MIN(v) INTO first_seen FROM (
        SELECT last_seen_at AS v
        FROM silver.call
        WHERE COALESCE(canonical_url, call_number) = canon_key
          AND call_number IS DISTINCT FROM NEW.call_number
        UNION ALL
        SELECT NEW.last_seen_at
    ) seen;

    SELECT s.title, s.url, s.last_seen_at
    INTO win_title, win_url, win_seen
    FROM (
        SELECT title, url, last_seen_at, silver.source_priority(source) AS source_rank
        FROM silver.call
        WHERE COALESCE(canonical_url, call_number) = canon_key
          AND call_number IS DISTINCT FROM NEW.call_number
        UNION ALL
        SELECT NEW.title, NEW.url, NEW.last_seen_at, silver.source_priority(NEW.source)
    ) s
    ORDER BY s.source_rank, s.last_seen_at DESC
    LIMIT 1;

    INSERT INTO silver.offer (canonical_key, title, url, first_seen_at, last_seen_at)
    VALUES (canon_key, win_title, win_url, first_seen, win_seen)
    ON CONFLICT (canonical_key) DO UPDATE SET
        title = EXCLUDED.title,
        url = EXCLUDED.url,
        first_seen_at = LEAST(silver.offer.first_seen_at, EXCLUDED.first_seen_at),
        last_seen_at = GREATEST(silver.offer.last_seen_at, EXCLUDED.last_seen_at)
    RETURNING offer_id INTO oid;

    NEW.offer_id := oid;

    UPDATE silver.call
    SET offer_id = oid
    WHERE COALESCE(canonical_url, call_number) = canon_key
      AND call_number IS DISTINCT FROM NEW.call_number
      AND offer_id IS DISTINCT FROM oid;

    IF TG_OP = 'UPDATE'
       AND COALESCE(OLD.canonical_url, OLD.call_number) IS DISTINCT FROM canon_key THEN
        PERFORM silver.refresh_offer_meta(COALESCE(OLD.canonical_url, OLD.call_number));
    END IF;
    RETURN NEW;
END
$$;

-- Codes this trigger owns. A later parser may insert DE_MINIMIS and the rest; those rows stay.
CREATE FUNCTION silver.sync_call_derived() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    ts timestamptz;
    size_strictness text;
    size_confidence text;
    size_origin text;
BEGIN
    IF pg_trigger_depth() > 1 THEN
        RETURN NEW;
    END IF;

    DELETE FROM silver.call_region WHERE call_number = NEW.call_number;
    INSERT INTO silver.call_region (call_number, region_code)
    SELECT NEW.call_number, silver.region_code(NEW.region)
    WHERE silver.region_code(NEW.region) IS NOT NULL;

    DELETE FROM silver.call_group WHERE call_number = NEW.call_number;
    INSERT INTO silver.call_group (call_number, group_code)
    SELECT NEW.call_number, group_name
    FROM silver.call_groups(NEW.for_sme, NEW.audience) AS group_name;

    DELETE FROM silver.criterion
    WHERE call_number = NEW.call_number
      AND code IN ('SIZE', 'REGION', 'AMOUNT', 'DEADLINE', 'SUPPORT_FORM', 'AID_INTENSITY', 'OWN_CONTRIBUTION');

    size_strictness := CASE WHEN NEW.for_sme_origin = 'heuristic' THEN 'soft' ELSE 'hard' END;
    size_confidence := COALESCE(NEW.for_sme_origin, 'column');
    size_origin := CASE WHEN NEW.audience IS NOT NULL THEN 'audience' ELSE 'for_sme' END;

    INSERT INTO silver.criterion (call_number, code, operator, value_text, strictness, confidence, value_origin)
    SELECT NEW.call_number, 'SIZE', 'in', g.group_code, size_strictness, size_confidence, size_origin
    FROM silver.call_group g
    WHERE g.call_number = NEW.call_number
      AND g.group_code IN ('micro', 'small', 'medium', 'large');

    IF NOT FOUND THEN
        IF NEW.for_sme IS TRUE OR EXISTS (
            SELECT 1 FROM silver.call_group g
            WHERE g.call_number = NEW.call_number AND g.group_code = 'sme'
        ) THEN
            INSERT INTO silver.criterion (call_number, code, operator, value_text, strictness, confidence, value_origin)
            SELECT NEW.call_number, 'SIZE', 'in', size_name, size_strictness, size_confidence, size_origin
            FROM unnest(ARRAY['micro', 'small', 'medium']) AS size_name;
        ELSIF NEW.for_sme IS FALSE THEN
            INSERT INTO silver.criterion (call_number, code, operator, value_text, strictness, confidence, value_origin)
            VALUES (NEW.call_number, 'SIZE', 'flag', 'no', size_strictness, size_confidence, 'for_sme');
        END IF;
    END IF;

    INSERT INTO silver.criterion (call_number, code, operator, value_text, strictness, confidence, value_origin)
    SELECT NEW.call_number, 'REGION', 'in', r.region_code, 'hard', 'column', 'region'
    FROM silver.call_region r
    WHERE r.call_number = NEW.call_number;

    IF NEW.amount_min IS NOT NULL AND NEW.amount_max IS NOT NULL THEN
        INSERT INTO silver.criterion (call_number, code, operator, value_text, value_num, value_num_to, strictness, confidence, value_origin)
        VALUES (NEW.call_number, 'AMOUNT', 'between', NEW.currency, NEW.amount_min, NEW.amount_max, 'hard', 'column', 'amount_min');
    ELSIF NEW.amount_min IS NOT NULL THEN
        INSERT INTO silver.criterion (call_number, code, operator, value_text, value_num, strictness, confidence, value_origin)
        VALUES (NEW.call_number, 'AMOUNT', 'gte', NEW.currency, NEW.amount_min, 'hard', 'column', 'amount_min');
    ELSIF NEW.amount_max IS NOT NULL THEN
        INSERT INTO silver.criterion (call_number, code, operator, value_text, value_num, strictness, confidence, value_origin)
        VALUES (NEW.call_number, 'AMOUNT', 'lte', NEW.currency, NEW.amount_max, 'hard', 'column', 'amount_max');
    END IF;

    IF NEW.opens_at IS NOT NULL THEN
        INSERT INTO silver.criterion (call_number, code, operator, value_text, strictness, confidence, value_origin)
        VALUES (
            NEW.call_number, 'DEADLINE', 'gte', NEW.opens_at::text,
            CASE WHEN NEW.approximate_deadline THEN 'soft' ELSE 'hard' END,
            CASE WHEN NEW.approximate_deadline THEN 'heuristic' ELSE 'column' END,
            'opens_at'
        );
    END IF;
    IF NEW.closes_at IS NOT NULL THEN
        INSERT INTO silver.criterion (call_number, code, operator, value_text, strictness, confidence, value_origin)
        VALUES (
            NEW.call_number, 'DEADLINE', 'lte', NEW.closes_at::text,
            CASE WHEN NEW.approximate_deadline THEN 'soft' ELSE 'hard' END,
            CASE WHEN NEW.approximate_deadline THEN 'heuristic' ELSE 'column' END,
            'closes_at'
        );
    END IF;

    IF silver.support_form_code(NEW.support_form) IS NOT NULL THEN
        INSERT INTO silver.criterion (call_number, code, operator, value_text, strictness, confidence, value_origin)
        VALUES (NEW.call_number, 'SUPPORT_FORM', 'eq', silver.support_form_code(NEW.support_form), 'soft', 'column', 'support_form');
    END IF;

    IF NEW.aid_intensity_min IS NOT NULL AND NEW.aid_intensity_max IS NOT NULL THEN
        INSERT INTO silver.criterion (call_number, code, operator, value_num, value_num_to, strictness, confidence, value_origin)
        VALUES (NEW.call_number, 'AID_INTENSITY', 'between', NEW.aid_intensity_min, NEW.aid_intensity_max, 'hard', 'column', 'aid_intensity_min');
    ELSIF NEW.aid_intensity_min IS NOT NULL THEN
        INSERT INTO silver.criterion (call_number, code, operator, value_num, strictness, confidence, value_origin)
        VALUES (NEW.call_number, 'AID_INTENSITY', 'gte', NEW.aid_intensity_min, 'hard', 'column', 'aid_intensity_min');
    ELSIF NEW.aid_intensity_max IS NOT NULL THEN
        INSERT INTO silver.criterion (call_number, code, operator, value_num, strictness, confidence, value_origin)
        VALUES (NEW.call_number, 'AID_INTENSITY', 'lte', NEW.aid_intensity_max, 'hard', 'column', 'aid_intensity_max');
    END IF;

    IF NEW.aid_intensity_max IS NOT NULL THEN
        INSERT INTO silver.criterion (call_number, code, operator, value_num, strictness, confidence, value_origin)
        VALUES (NEW.call_number, 'OWN_CONTRIBUTION', 'gte', 100 - NEW.aid_intensity_max, 'hard', 'column', 'aid_intensity_max');
    END IF;

    IF TG_OP = 'INSERT'
       OR NEW._row_hash IS DISTINCT FROM OLD._row_hash
       OR NOT EXISTS (SELECT 1 FROM silver.call_change z WHERE z.call_number = NEW.call_number) THEN
        IF NOT EXISTS (
            SELECT 1 FROM silver.call_change z
            WHERE z.call_number = NEW.call_number AND z.valid_to IS NULL AND z._row_hash = NEW._row_hash
        ) THEN
            ts := clock_timestamp();
            UPDATE silver.call_change
            SET valid_to = ts
            WHERE call_number = NEW.call_number AND valid_to IS NULL;
            INSERT INTO silver.call_change (
                call_number, valid_from, _row_hash, title, opens_at, closes_at,
                amount_min, amount_max, currency, budget_pln, for_sme, support_form
            ) VALUES (
                NEW.call_number, ts, NEW._row_hash, NEW.title, NEW.opens_at, NEW.closes_at,
                NEW.amount_min, NEW.amount_max, NEW.currency, NEW.budget_pln, NEW.for_sme, NEW.support_form
            );
        END IF;
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER call_assign_offer
    BEFORE INSERT OR UPDATE ON silver.call
    FOR EACH ROW EXECUTE FUNCTION silver.assign_offer();

CREATE TRIGGER call_sync_derived
    AFTER INSERT OR UPDATE ON silver.call
    FOR EACH ROW EXECUTE FUNCTION silver.sync_call_derived();

CREATE FUNCTION silver.on_call_delete() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM silver.refresh_offer_meta(COALESCE(OLD.canonical_url, OLD.call_number));
    RETURN OLD;
END
$$;

CREATE TRIGGER call_refresh_offer_after_delete
    AFTER DELETE ON silver.call
    FOR EACH ROW EXECUTE FUNCTION silver.on_call_delete();

-- The first checklist row is the form template itself. Field-level requirements wait for a parser.
CREATE FUNCTION silver.sync_requirement() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    doc_type text;
BEGIN
    SELECT d.doc_type INTO doc_type
    FROM silver.document d
    WHERE d.call_number = NEW.call_number AND d.section = NEW.section AND d.title = NEW.title;
    IF doc_type IS DISTINCT FROM 'application_template' THEN
        RETURN NEW;
    END IF;
    IF NEW.valid_to IS NOT NULL THEN
        UPDATE silver.requirement
        SET valid_to = NEW.valid_to
        WHERE call_number = NEW.call_number AND section = NEW.section AND title = NEW.title
          AND valid_from = NEW.valid_from AND valid_to IS NULL;
        RETURN NEW;
    END IF;
    INSERT INTO silver.requirement (call_number, section, title, code, valid_from, requirement_title, mandatory)
    VALUES (
        NEW.call_number, NEW.section, NEW.title, 'attachment', NEW.valid_from,
        'The application template is attached', true
    )
    ON CONFLICT (call_number, section, title, code, valid_from) DO NOTHING;
    RETURN NEW;
END
$$;

CREATE TRIGGER document_version_sync_requirement
    AFTER INSERT OR UPDATE ON silver.document_version
    FOR EACH ROW EXECUTE FUNCTION silver.sync_requirement();

-- Listings already stored get one offer, derived rows and an opening episode.
DO $$
DECLARE
    numer text;
BEGIN
    FOR numer IN SELECT n.call_number FROM silver.call n LOOP
        UPDATE silver.call SET call_number = call_number WHERE call_number = numer;
    END LOOP;
END
$$;

INSERT INTO silver.requirement (call_number, section, title, code, valid_from, requirement_title, mandatory)
SELECT d.call_number, d.section, d.title, 'attachment', v.valid_from, 'The application template is attached', true
FROM silver.document d
JOIN silver.document_version v USING (call_number, section, title)
WHERE d.doc_type = 'application_template' AND v.valid_to IS NULL
ON CONFLICT (call_number, section, title, code, valid_from) DO NOTHING;
