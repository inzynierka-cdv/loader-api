-- Extraction v6: the model reads the call's regulamin and criteria too (silver.v_call_document), and code, not the
-- model, says how sure each fact is (data lineage):
--   * 'document': its quote is in the regulamin or the criteria. The official rules of the call bind, so the fact is
--     hard: it may exclude a call (the backend gates this behind its evaluation flag);
--   * 'llm': its quote is in the listing or the call's page, or a number of a document fact is not in its quote. Soft.
-- A source's own column (a listing, a site's reader) still beats both: gold ranks stated facts first.

-- Where a model fact comes from: the quote, and the document it is in. NULL for every other writer.
ALTER TABLE silver.criterion
    ADD COLUMN evidence text,
    ADD COLUMN document_url text;

-- Same as 011, except that rebuilding a listing's criteria leaves every model fact alone, 'document' included.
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
      AND confidence NOT IN ('llm', 'document');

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

-- Budget and institution the model read: now also from a document
ALTER TABLE silver.call_llm_detail
    ADD COLUMN budget_confidence text CHECK (budget_confidence IN ('document', 'llm')),
    ADD COLUMN institution_confidence text CHECK (institution_confidence IN ('document', 'llm'));
UPDATE silver.call_llm_detail
SET budget_confidence = CASE WHEN budget IS NOT NULL THEN 'llm' END,
    institution_confidence = CASE WHEN institution IS NOT NULL THEN 'llm' END;

-- Who may apply, as the model read it: one more list of beneficiary types next to the portal's (018), in the scheme
-- 'extraction', whose values are the types themselves. For companies the model's sizes ride along on the row.
CREATE TABLE silver.call_extracted_beneficiary (
    call_number  text NOT NULL REFERENCES silver.call ON DELETE CASCADE,
    beneficiary  text NOT NULL REFERENCES silver.beneficiary_type,
    -- Only for enterprise: the sizes the call admits; NULL: every size
    sizes        text[] CHECK (sizes <@ ARRAY['micro', 'small', 'medium', 'large']),
    confidence   text NOT NULL CHECK (confidence IN ('document', 'llm')),
    evidence     text,
    document_url text,
    PRIMARY KEY (call_number, beneficiary)
);

INSERT INTO silver.beneficiary_alias (scheme, value, beneficiary, label)
SELECT 'extraction', code, code, name FROM silver.beneficiary_type;

-- 018 plus the model's list; sizes: what the statement itself says about company size (NULL: ask the alias)
CREATE OR REPLACE VIEW silver.v_call_beneficiary_label AS
SELECT f.call_number, f.facet AS scheme, f.value, f.label, 'source_filter'::text AS confidence, NULL::text[] AS sizes
FROM silver.call_facet f
WHERE f.is_active AND f.facet = 'portal:beneficiary'
UNION ALL
SELECT b.call_number, 'extraction', b.beneficiary, NULL, b.confidence, b.sizes
FROM silver.call_extracted_beneficiary b;

CREATE OR REPLACE VIEW silver.v_call_beneficiary_statement AS
WITH labelled AS (
    SELECT l.call_number, l.scheme, l.value, l.label, l.confidence,
           a.beneficiary, COALESCE(l.sizes, a.sizes) AS sizes, t.business, COALESCE(a.category, false) AS category
    FROM silver.v_call_beneficiary_label l
    LEFT JOIN silver.beneficiary_alias a ON a.scheme = l.scheme AND a.value = l.value
    LEFT JOIN silver.beneficiary_type t ON t.code = a.beneficiary
)
SELECT s.call_number, s.scheme, s.value, s.label, s.confidence, s.beneficiary, s.sizes, s.business
FROM labelled s
WHERE NOT s.category
   OR NOT EXISTS (
       SELECT 1 FROM labelled o
       WHERE o.call_number = s.call_number AND o.scheme = s.scheme AND o.confidence = s.confidence AND NOT o.category
   );

-- 019, with the model's lists:
--   * a list from the regulamin ('document') is hard without the page's confirmation, the rules of the call bind; the
--     page can still contradict it, and then there is no fact (ops.v_beneficiary_conflicts);
--   * a list the model read off the listing or the page ('llm') is never hard.
CREATE OR REPLACE VIEW silver.v_beneficiary_size AS
SELECT c.call_number, 'SIZE'::text AS code, 'in'::text AS operator, size AS value_text,
       NULL::numeric AS value_num, NULL::numeric AS value_num_to,
       CASE WHEN c.confidence <> 'llm' AND NOT c.open_question
                 AND (c.verdict = 'confirmed' OR c.confidence = 'document') THEN 'hard' ELSE 'soft' END AS strictness,
       c.confidence, c.scheme AS value_origin
FROM silver.v_beneficiary_size_claim c
CROSS JOIN LATERAL unnest(c.sizes) AS size
WHERE c.verdict <> 'contradicted'
UNION ALL
SELECT c.call_number, 'SIZE', 'flag', 'no', NULL, NULL,
       CASE WHEN c.confidence <> 'llm' AND (c.verdict = 'confirmed' OR c.confidence = 'document')
            THEN 'hard' ELSE 'soft' END,
       c.confidence, c.scheme
FROM silver.v_beneficiary_size_claim c
WHERE c.sizes IS NULL AND NOT c.open_question AND c.verdict <> 'contradicted';

-- What a project's money may be spent on. The same list is in backend-api and frontend-app.
CREATE TABLE silver.cost_type (
    code text PRIMARY KEY,
    name text NOT NULL
);

INSERT INTO silver.cost_type (code, name) VALUES
    ('EQUIPMENT', 'Maszyny, urządzenia i sprzęt'),
    ('CONSTRUCTION', 'Roboty budowlane: budowa, przebudowa, modernizacja'),
    ('REAL_ESTATE', 'Zakup nieruchomości i gruntów'),
    ('INTANGIBLE', 'Wartości niematerialne i prawne: licencje, patenty, know-how'),
    ('SOFTWARE', 'Oprogramowanie i usługi IT'),
    ('STAFF', 'Wynagrodzenia personelu projektu'),
    ('RD_SERVICES', 'Usługi badawcze i podwykonawstwo prac B+R'),
    ('ADVISORY', 'Usługi doradcze i eksperckie'),
    ('TRAINING', 'Szkolenia'),
    ('PROMOTION', 'Promocja, targi i działania na rynkach zagranicznych'),
    ('ENERGY_INSTALLATIONS', 'Instalacje OZE i poprawa efektywności energetycznej'),
    ('WORKING_CAPITAL', 'Kapitał obrotowy i koszty bieżące');

CREATE TABLE silver.call_cost_type (
    call_number  text NOT NULL REFERENCES silver.call ON DELETE CASCADE,
    cost_type    text NOT NULL REFERENCES silver.cost_type,
    confidence   text NOT NULL CHECK (confidence IN ('document', 'llm')),
    evidence     text,
    document_url text,
    PRIMARY KEY (call_number, cost_type)
);

-- Places narrower than a voivodeship where the project must be carried out, by the name the text gives. They are not
-- resolved to TERYT units yet (stage 5 of the accuracy plan): until then they inform, they do not exclude.
CREATE TABLE silver.call_area (
    call_number  text NOT NULL REFERENCES silver.call ON DELETE CASCADE,
    name         text NOT NULL,
    -- subregion, county, municipality, fst (Just Transition), lag (LGD/RLGD), osi (strategic intervention area),
    -- zit (integrated territorial investment), rural, eastern_poland, other
    kind         text NOT NULL CHECK (kind IN (
        'subregion', 'county', 'municipality', 'fst', 'lag', 'osi', 'zit', 'rural', 'eastern_poland', 'other'
    )),
    confidence   text NOT NULL CHECK (confidence IN ('document', 'llm')),
    evidence     text,
    document_url text,
    PRIMARY KEY (call_number, name, kind)
);

-- A model fact from a document that a source's own column contradicts. The column wins in gold; one of the two is
-- wrong, and either a reader or the model needs a look.
CREATE VIEW ops.v_fact_conflicts AS
WITH fact AS (
    SELECT k.call_number, k.code, k.confidence,
           array_agg(DISTINCT concat_ws(' ', k.operator, k.value_text, k.value_num::text, k.value_num_to::text)
                     ORDER BY concat_ws(' ', k.operator, k.value_text, k.value_num::text, k.value_num_to::text))
               AS facts,
           max(k.evidence) AS evidence,
           max(k.document_url) AS document_url
    FROM (
        SELECT call_number, code, operator, value_text, value_num, value_num_to, confidence, evidence, document_url
        FROM silver.criterion
        UNION ALL
        SELECT call_number, code, operator, value_text, value_num, value_num_to, confidence, NULL, NULL
        FROM silver.v_beneficiary_size
    ) k
    WHERE k.code IN ('SIZE', 'REGION', 'AMOUNT', 'AID_INTENSITY')
      AND k.confidence IN ('source_filter', 'column', 'document')
    GROUP BY k.call_number, k.code, k.confidence
)
SELECT c.offer_id, d.code,
       s.call_number AS stated_call, s.confidence AS stated_confidence, s.facts AS stated,
       d.call_number AS document_call, d.facts AS from_document, d.evidence, d.document_url
FROM fact d
JOIN silver.call c ON c.call_number = d.call_number
JOIN silver.call cs ON cs.offer_id = c.offer_id
JOIN fact s ON s.call_number = cs.call_number AND s.code = d.code AND s.confidence IN ('source_filter', 'column')
WHERE d.confidence = 'document'
  AND s.facts <> d.facts;
