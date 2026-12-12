-- Facts a language model (Claude on Vertex AI) reads from a call's text, next to the regex facts of 010.
-- The model never decides a match: it turns free text into the same criteria the rules produce, each
-- marked confidence = 'llm' and strictness = 'soft'. Silver keeps every fact with its confidence; gold
-- picks the best one per question (survivorship): source_filter > column > document > llm > heuristic.

-- One place for the order, so the marts and the backend agree on it
CREATE FUNCTION silver.confidence_rank(confidence text) RETURNS int
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE confidence
        WHEN 'source_filter' THEN 1
        WHEN 'column' THEN 2
        WHEN 'document' THEN 3
        WHEN 'llm' THEN 4
        WHEN 'heuristic' THEN 5
        ELSE 6
    END
$$;

-- 009 dropped only the checks that still held Polish values, so whether these checks exist depends on the
-- database's history: a database migrated from 001 has them, one that went through the renames does not.
-- Drop them if present and add them back with the new value.
ALTER TABLE silver.criterion
    DROP CONSTRAINT IF EXISTS criterion_confidence_check,
    DROP CONSTRAINT IF EXISTS criterion_strictness_check,
    ADD CONSTRAINT criterion_confidence_check
        CHECK (confidence IN ('source_filter', 'column', 'document', 'llm', 'heuristic', 'unknown')),
    ADD CONSTRAINT criterion_strictness_check CHECK (strictness IN ('hard', 'soft'));

ALTER TABLE silver.call_theme
    DROP CONSTRAINT IF EXISTS call_theme_confidence_check,
    ADD CONSTRAINT call_theme_confidence_check
        CHECK (confidence IN ('source_filter', 'column', 'document', 'llm', 'heuristic', 'unknown'));

ALTER TABLE silver.call_pkd
    ADD COLUMN confidence text NOT NULL DEFAULT 'column'
        CONSTRAINT call_pkd_confidence_check
        CHECK (confidence IN ('source_filter', 'column', 'document', 'llm', 'heuristic', 'unknown'));

-- The same value may now be stated twice by different methods (rules and the model); both rows stay
-- and gold chooses. Without confidence in the grain the trigger's insert would collide with the model's.
-- Databases migrated before the renames of 009 still carry the Polish name
DROP INDEX IF EXISTS silver.kryterium_grain;
DROP INDEX IF EXISTS silver.criterion_grain;
CREATE UNIQUE INDEX criterion_grain ON silver.criterion (
    call_number, code, confidence, operator, value_text, value_num, value_num_to
) NULLS NOT DISTINCT;

-- The text the model reads. Today only the listing's own fields; once ingest fetches the call's page,
-- its text joins here and the hash change makes every affected call extracted again.
CREATE VIEW silver.v_extraction_input AS
SELECT c.call_number,
       t.body AS input_text,
       encode(sha256(convert_to(t.body, 'UTF8')), 'hex') AS text_hash
FROM silver.call c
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
        'Opis: ' || NULLIF(btrim(c.description), '')
    ) AS body
) t
-- A closed call is never matched, so reading it would only cost money
WHERE c.closes_at IS NULL OR c.closes_at >= now();

-- One model answer per (call, text, model, prompt). The key is the cache: the same text is never paid
-- for twice, and a new text, model or prompt version is a new key, so the call is read again.
CREATE TABLE silver.call_extraction (
    id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    call_number    text        NOT NULL REFERENCES silver.call ON DELETE CASCADE,
    text_hash      text        NOT NULL,
    model          text        NOT NULL,
    prompt_version text        NOT NULL,
    status         text        NOT NULL CHECK (status IN ('SUCCESS', 'FAILED')),
    -- What the model said after validation: facts whose quote is not in the text are already removed
    output         jsonb,
    -- The removed facts and why, for the evaluation and for tuning the prompt
    rejected       jsonb       NOT NULL DEFAULT '[]',
    error          text,
    input_tokens   integer,
    output_tokens  integer,
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (call_number, text_hash, model, prompt_version)
);
CREATE INDEX ON silver.call_extraction (call_number, created_at DESC);

-- Same as 010, except that rebuilding a call's criteria leaves the model's rows alone.
CREATE OR REPLACE FUNCTION silver.sync_call_derived() RETURNS trigger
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
    IF silver.region_code(NEW.region) IS NOT NULL THEN
        INSERT INTO silver.call_region (call_number, region_code)
        VALUES (NEW.call_number, silver.region_code(NEW.region));
    ELSE
        -- Regional tables name the sheet "Warmia i Mazury"; national tables print the programme as "RP"
        -- and keep "Fundusze Europejskie dla Lubelskiego" at the end of the title.
        INSERT INTO silver.call_region (call_number, region_code)
        SELECT NEW.call_number, code
        FROM silver.region_codes_from_program(concat_ws(' ',
            NEW.region, NEW.program, substring(NEW.title FROM '(?i)fundusze europejskie dla .*$')
        )) AS code;
    END IF;

    DELETE FROM silver.call_group WHERE call_number = NEW.call_number;
    INSERT INTO silver.call_group (call_number, group_code)
    SELECT NEW.call_number, group_name
    FROM silver.call_groups(NEW.for_sme, NEW.audience) AS group_name;

    DELETE FROM silver.call_theme WHERE call_number = NEW.call_number AND confidence = 'heuristic';
    INSERT INTO silver.call_theme (call_number, theme_code, confidence)
    SELECT NEW.call_number, code, 'heuristic'
    FROM silver.theme_codes(NEW.title, NEW.description, NEW.program, NEW.measure, NEW.area) AS code
    ON CONFLICT (call_number, theme_code) DO NOTHING;

    DELETE FROM silver.criterion
    WHERE call_number = NEW.call_number
      AND code IN ('SIZE', 'REGION', 'AMOUNT', 'DEADLINE', 'SUPPORT_FORM', 'AID_INTENSITY', 'OWN_CONTRIBUTION', 'GROUP')
      -- The model's facts come from another text and another run: a new listing row must not erase them
      AND confidence <> 'llm';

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

    -- Applicant kinds read from free text: soft, the application decides how much they weigh
    INSERT INTO silver.criterion (call_number, code, operator, value_text, strictness, confidence, value_origin)
    SELECT NEW.call_number, 'GROUP', 'in', g.group_code, 'soft', 'heuristic', 'audience'
    FROM silver.call_group g
    WHERE g.call_number = NEW.call_number
      AND g.group_code IN ('consortium', 'startup', 'research_body', 'local_authority');

    INSERT INTO silver.criterion (call_number, code, operator, value_text, strictness, confidence, value_origin)
    SELECT NEW.call_number, 'REGION', 'in', r.region_code, 'hard',
           CASE WHEN silver.region_code(NEW.region) IS NOT NULL THEN 'column' ELSE 'heuristic' END,
           CASE WHEN silver.region_code(NEW.region) IS NOT NULL THEN 'region' ELSE 'program' END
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
