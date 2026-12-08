-- Facts the company-to-call matching in backend-api reads from gold: the region a call is open to,
-- its themes and the applicant kinds besides company size. All rules are deterministic regexes over
-- the call's own text, so the same row always derives the same facts. Nothing here knows the source:
-- per-source facts (SEDIA is EU-wide, FENG is national) are constants in the contracts.

-- Voivodeships a programme covers, read from its code or name anywhere in the given text
-- ("FEMA.01.01", "1.priorytet FENG ...", "Fundusze Europejskie dla Warmii i Mazur", "Warmia i Mazury").
-- FE + two letters are the 2021-2027 regional programmes; FEPW (Eastern Poland) covers six
-- voivodeships, the national programmes the whole country. A code wins over a name. Text that names
-- no programme gives no row: the region stays unknown, not "everywhere".
CREATE OR REPLACE FUNCTION silver.region_codes_from_program(program text) RETURNS SETOF text
LANGUAGE sql IMMUTABLE AS $$
    WITH p AS (
        SELECT upper(btrim(program)) AS code, lower(btrim(program)) AS name
        WHERE program IS NOT NULL AND btrim(program) <> ''
    ),
    by_code(prefix, region) AS (
        VALUES
            ('FEDS', 'dolnośląskie'), ('FEKP', 'kujawsko-pomorskie'), ('FELU', 'lubelskie'),
            ('FELB', 'lubuskie'), ('FELD', 'łódzkie'), ('FEMP', 'małopolskie'), ('FEMA', 'mazowieckie'),
            ('FEOP', 'opolskie'), ('FEPK', 'podkarpackie'), ('FEPD', 'podlaskie'), ('FEPM', 'pomorskie'),
            ('FESL', 'śląskie'), ('FESW', 'świętokrzyskie'), ('FEWM', 'warmińsko-mazurskie'),
            ('FEWP', 'wielkopolskie'), ('FEZP', 'zachodniopomorskie'),
            ('FEPW', 'lubelskie'), ('FEPW', 'podkarpackie'), ('FEPW', 'podlaskie'),
            ('FEPW', 'świętokrzyskie'), ('FEPW', 'warmińsko-mazurskie'), ('FEPW', 'mazowieckie'),
            ('FENG', 'country'), ('FERS', 'country'), ('FENIKS', 'country'), ('FEDP', 'country'),
            ('FERC', 'country'), ('FER', 'country'), ('KPO', 'country')
    ),
    -- Full names as the MFiPR tables print them. Order matters: "Kujaw i Pomorza" and
    -- "Pomorza Zachodniego" must win over plain "Pomorza", "Dolnego Śląska" over "Śląska".
    by_name(rank, pattern, region) AS (
        VALUES
            (1, 'dolnego śląska|dolnośląsk', 'dolnośląskie'),
            (2, 'kujaw', 'kujawsko-pomorskie'),
            (3, 'pomorza zachodniego|zachodniopomorsk', 'zachodniopomorskie'),
            (4, 'warmi', 'warmińsko-mazurskie'),
            (5, 'lubelsk', 'lubelskie'),
            (6, 'lubusk', 'lubuskie'),
            (7, 'łódzk', 'łódzkie'),
            (8, 'małopolsk', 'małopolskie'),
            (9, 'mazowsz', 'mazowieckie'),
            (10, 'opolsk', 'opolskie'),
            (11, 'podkarpac', 'podkarpackie'),
            (12, 'podlas', 'podlaskie'),
            (13, 'pomorz|pomorsk', 'pomorskie'),
            (14, 'śląsk', 'śląskie'),
            (15, 'świętokrzysk', 'świętokrzyskie'),
            (16, 'wielkopolsk', 'wielkopolskie'),
            (17, 'nowoczesnej gospodarki|rozwoju społecznego|infrastruktura, klimat|krajowy plan odbudowy', 'country')
    ),
    coded AS (
        SELECT b.region
        FROM p JOIN by_code b ON p.code ~ ('\m' || b.prefix || '\M')
    ),
    named AS (
        SELECT b.region
        FROM p JOIN by_name b ON p.name ~ b.pattern
        WHERE NOT EXISTS (SELECT 1 FROM coded)
        ORDER BY b.rank
        LIMIT 1
    )
    SELECT region FROM coded
    UNION
    SELECT region FROM named
$$;

-- Themes from the call's own words. Codes match silver.theme and the frontend preference themes.
-- A call can carry several themes; one that matches nothing gets none (unknown, not OTHER).
CREATE OR REPLACE FUNCTION silver.theme_codes(
    title text, description text, program text, measure text, area text
) RETURNS SETOF text
LANGUAGE sql IMMUTABLE AS $$
    WITH t AS (
        SELECT lower(concat_ws(' ', title, description, program, measure, area)) AS body,
               upper(coalesce(program, '')) AS program_code,
               coalesce(measure, '') AS measure
    ),
    rules(theme, pattern) AS (
        VALUES
            ('DIGITALISATION', 'cyfryz|cyfrow|digital|\mict\M|e-usług|automatyzac|robotyzac|sztuczn\w* inteligenc|\mai\M|cyberbezpiecz'),
            ('R_AND_D', '\mb\+r\M|b\+r|badawcz|badań|innowac|\msmart\M|\mr&d\M|research|innovation|prac\w* rozwojow'),
            ('ENERGY_EFFICIENCY', 'efektywno\w* energ|energy efficiency|termomoderniz|ciepł|ciepłownic|zużyci\w* energii'),
            ('RENEWABLES', '\moze\M|odnawialn|fotowolt|magazyn\w* energii|wodór|wodor|renewable|biogaz|pomp\w* ciepła'),
            ('EXPORT', 'eksport|internacjonaliz|rynk\w* zagraniczn|\mtarg(i|ach|ów)\M|ekspansj\w* zagraniczn|export'),
            ('TRAINING', 'szkoleni|kompetencj|kształc|\mbur\M|kwalifikacj|training|skills'),
            ('INVESTMENT', 'inwestycj|środk\w* trwał|maszyn|rozbudow|modernizacj\w* zakład|zakup\w* sprzętu|investment'),
            ('STARTUP', 'start-?up|akcelerac|inkubac|młod\w* firm')
    )
    SELECT r.theme FROM t JOIN rules r ON t.body ~ r.pattern
    UNION
    -- FENG priority I is support for companies' R&D and innovation
    SELECT 'R_AND_D' FROM t
    WHERE (t.program_code ~ '^FENG\M' AND t.measure ~ '^1\.')
       OR t.program_code ~ '^1\.\s*PRIORYTET FENG'
$$;

-- Same as 009 plus: the region falls back to the programme, themes are derived, and applicant
-- kinds that are not company sizes become GROUP criteria.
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
      AND code IN ('SIZE', 'REGION', 'AMOUNT', 'DEADLINE', 'SUPPORT_FORM', 'AID_INTENSITY', 'OWN_CONTRIBUTION', 'GROUP');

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

-- Backfill: a no-op update fires the AFTER UPDATE trigger for every row already in silver.
-- The row hash does not change, so call_change gets no new episode.
UPDATE silver.call SET last_seen_at = last_seen_at;
