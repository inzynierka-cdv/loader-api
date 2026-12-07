-- Existing databases still have Polish table and column names. A fresh database
-- creates the English names directly, so the renames below do nothing.
-- Functions and triggers are recreated either way so their bodies match the English schema.

DROP MATERIALIZED VIEW IF EXISTS gold.mart_offers;
DROP MATERIALIZED VIEW IF EXISTS gold.mart_tenders;
DROP MATERIALIZED VIEW IF EXISTS gold.mart_oferta;
DROP MATERIALIZED VIEW IF EXISTS gold.mart_oferta_hist;
DROP MATERIALIZED VIEW IF EXISTS gold.mart_kryterium;
DROP MATERIALIZED VIEW IF EXISTS gold.mart_checklista;
DROP MATERIALIZED VIEW IF EXISTS gold.mart_offer;
DROP MATERIALIZED VIEW IF EXISTS gold.mart_offer_history;
DROP MATERIALIZED VIEW IF EXISTS gold.mart_criterion;
DROP MATERIALIZED VIEW IF EXISTS gold.mart_checklist;
DROP VIEW IF EXISTS silver.v_nabor;
DROP VIEW IF EXISTS silver.v_call;

DROP FUNCTION IF EXISTS silver.priorytet_zrodla(text) CASCADE;
DROP FUNCTION IF EXISTS silver.region_kod(text) CASCADE;
DROP FUNCTION IF EXISTS silver.forma_kod(text) CASCADE;
DROP FUNCTION IF EXISTS silver.grupy_naboru(boolean, text[]) CASCADE;
DROP FUNCTION IF EXISTS silver.refresh_oferta_meta(text) CASCADE;
DROP FUNCTION IF EXISTS silver.assign_oferta() CASCADE;
DROP FUNCTION IF EXISTS silver.sync_nabor_derived() CASCADE;
DROP FUNCTION IF EXISTS silver.on_nabor_delete() CASCADE;
DROP FUNCTION IF EXISTS silver.sync_wymog() CASCADE;
DROP FUNCTION IF EXISTS silver.source_priority(text) CASCADE;
DROP FUNCTION IF EXISTS silver.region_code(text) CASCADE;
DROP FUNCTION IF EXISTS silver.support_form_code(text) CASCADE;
DROP FUNCTION IF EXISTS silver.call_groups(boolean, text[]) CASCADE;
DROP FUNCTION IF EXISTS silver.refresh_offer_meta(text) CASCADE;
DROP FUNCTION IF EXISTS silver.assign_offer() CASCADE;
DROP FUNCTION IF EXISTS silver.sync_call_derived() CASCADE;
DROP FUNCTION IF EXISTS silver.on_call_delete() CASCADE;
DROP FUNCTION IF EXISTS silver.sync_requirement() CASCADE;

DO $$
DECLARE
    pair text[];
    col record;
    con record;
    table_names text[][] := ARRAY[
        ['bronze', 'parp_nabory_manifest', 'parp_calls_manifest'],
        ['bronze', 'parp_nabory_manifest_default', 'parp_calls_manifest_default'],
        ['silver', 'instytucja', 'institution'],
        ['silver', 'nabor', 'call'],
        ['silver', 'dokument', 'document'],
        ['silver', 'dokument_wersja', 'document_version'],
        ['silver', 'komunikat', 'announcement'],
        ['silver', 'przetarg', 'tender'],
        ['silver', 'oferta', 'offer'],
        ['silver', 'forma_wsparcia', 'support_form'],
        ['silver', 'temat', 'theme'],
        ['silver', 'nabor_region', 'call_region'],
        ['silver', 'nabor_pkd', 'call_pkd'],
        ['silver', 'nabor_grupa', 'call_group'],
        ['silver', 'nabor_temat', 'call_theme'],
        ['silver', 'kryterium', 'criterion'],
        ['silver', 'wymog', 'requirement'],
        ['silver', 'nabor_zdarzenie', 'call_change']
    ];
    columns text[][] := ARRAY[
        ['numer_naboru', 'call_number'],
        ['instytucja_kod', 'institution_code'],
        ['instytucja_nazwa', 'institution_name'],
        ['id_dokumentacji', 'documentation_id'],
        ['typ_naboru', 'call_type'],
        ['status_zrodla', 'source_status'],
        ['termin_przyblizony', 'approximate_deadline'],
        ['termin_skladania_ofert', 'submission_deadline'],
        ['dla_sme_zrodlo', 'for_sme_origin'],
        ['min_koszty_pln', 'min_eligible_cost_pln'],
        ['max_dofinans_pln', 'max_grant_pln'],
        ['intensywnosc_min', 'aid_intensity_min'],
        ['intensywnosc_max', 'aid_intensity_max'],
        ['ostatnio_widziany', 'last_seen_at'],
        ['ostatni_run_id', 'last_run_id'],
        ['url_kanoniczny', 'canonical_url'],
        ['klucz_kanoniczny', 'canonical_key'],
        ['pierwsze_widziane', 'first_seen_at'],
        ['nabor_od', 'opens_at'],
        ['nabor_do', 'closes_at'],
        ['budzet_pln', 'budget_pln'],
        ['kwota_min', 'amount_min'],
        ['kwota_max', 'amount_max'],
        ['dla_kogo', 'audience'],
        ['dla_sme', 'for_sme'],
        ['forma_wsparcia', 'support_form'],
        ['oferta_id', 'offer_id'],
        ['aktualny_sha256', 'current_sha256'],
        ['aktualny_url', 'current_url'],
        ['status_pobrania', 'download_status'],
        ['rozmiar_b', 'size_bytes'],
        ['numer_ogloszenia', 'notice_number'],
        ['numer_bzp', 'bzp_number'],
        ['typ_ogloszenia', 'notice_type'],
        ['rodzaj_zamowienia', 'order_kind'],
        ['zamawiajacy_wojewodztwo', 'buyer_voivodeship'],
        ['zamawiajacy_nazwa', 'buyer_name'],
        ['zamawiajacy_miasto', 'buyer_city'],
        ['zamawiajacy_kraj', 'buyer_country'],
        ['zamawiajacy_nip', 'buyer_nip'],
        ['miejsce_wykonania', 'performance_places'],
        ['data_publikacji', 'published_at'],
        ['cpv_kody', 'cpv_codes'],
        ['cpv_glowny', 'main_cpv'],
        ['tytul_wymogu', 'requirement_title'],
        ['sekcja_wniosku', 'application_section'],
        ['wartosc_num_do', 'value_num_to'],
        ['wartosc_tekst', 'value_text'],
        ['wartosc_num', 'value_num'],
        ['zrodlo_pola', 'value_origin'],
        ['region_kod', 'region_code'],
        ['grupa_kod', 'group_code'],
        ['temat_kod', 'theme_code'],
        ['pkd_kod', 'pkd_code'],
        ['kod_front', 'frontend_code'],
        ['identyfikator', 'external_id'],
        ['dzialanie', 'measure'],
        ['waluta', 'currency'],
        ['tytul', 'title'],
        ['zrodlo', 'source'],
        ['sekcja', 'section'],
        ['obszar', 'area'],
        ['opis', 'description'],
        ['blad', 'error'],
        ['kod', 'code'],
        ['nazwa', 'name'],
        ['znak', 'polarity'],
        ['poziom', 'level'],
        ['pewnosc', 'confidence'],
        ['twardosc', 'strictness'],
        ['obowiazkowy', 'mandatory'],
        ['typ', 'doc_type']
    ];
BEGIN
    FOREACH pair SLICE 1 IN ARRAY table_names
    LOOP
        IF to_regclass(format('%%I.%%I', pair[1], pair[2])) IS NOT NULL
           AND to_regclass(format('%%I.%%I', pair[1], pair[3])) IS NULL THEN
            EXECUTE format('ALTER TABLE %%I.%%I RENAME TO %%I', pair[1], pair[2], pair[3]);
        END IF;
    END LOOP;

    FOR col IN
        SELECT c.table_schema, c.table_name, c.column_name
        FROM information_schema.columns c
        WHERE c.table_schema IN ('bronze', 'silver')
    LOOP
        FOREACH pair SLICE 1 IN ARRAY columns
        LOOP
            IF col.column_name = pair[1] THEN
                EXECUTE format(
                    'ALTER TABLE %%I.%%I RENAME COLUMN %%I TO %%I',
                    col.table_schema, col.table_name, pair[1], pair[2]
                );
            END IF;
        END LOOP;
    END LOOP;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'silver' AND table_name = 'announcement' AND column_name = 'data'
    ) THEN
        ALTER TABLE silver.announcement RENAME COLUMN data TO published_on;
    END IF;

    FOR con IN
        SELECT conrelid::regclass AS tbl, conname
        FROM pg_constraint
        WHERE contype = 'c'
          AND connamespace = 'silver'::regnamespace
          AND pg_get_constraintdef(oid) ~ 'kolumna|mikro|twarde|dozwolony|zalacznik|wojewodztwo|filtr_zrodla|''inne''|''kraj'''
    LOOP
        EXECUTE format('ALTER TABLE %%s DROP CONSTRAINT %%I', con.tbl, con.conname);
    END LOOP;
END
$$;

UPDATE silver.call SET for_sme_origin = 'column' WHERE for_sme_origin = 'kolumna';
UPDATE silver.call SET for_sme_origin = 'source_filter' WHERE for_sme_origin = 'filtr_zrodla';
UPDATE silver.call SET for_sme_origin = 'heuristic' WHERE for_sme_origin = 'heurystyka';
UPDATE silver.call SET source = 'parp_calls' WHERE source = 'parp_nabory';
UPDATE silver.call SET source_status = 'announced' WHERE source_status = 'zapowiedziany';
UPDATE silver.call SET source_status = 'open' WHERE source_status = 'otwarty';
UPDATE silver.call SET source_status = 'closed' WHERE source_status = 'zamkniety';
UPDATE silver.call SET source_status = 'unknown' WHERE source_status = 'nieznany';
UPDATE silver.document SET doc_type = 'rules' WHERE doc_type = 'regulamin';
UPDATE silver.document SET doc_type = 'selection_criteria' WHERE doc_type = 'kryteria';
UPDATE silver.document SET doc_type = 'application_template' WHERE doc_type = 'wzor_wniosku';
UPDATE silver.document SET doc_type = 'financial_model' WHERE doc_type = 'model_finansowy';
UPDATE silver.document SET doc_type = 'funding_agreement' WHERE doc_type = 'wzor_umowy';
UPDATE silver.document SET doc_type = 'other' WHERE doc_type = 'inne';
UPDATE silver.tender SET order_kind = 'supplies' WHERE order_kind = 'dostawy';
UPDATE silver.tender SET order_kind = 'services' WHERE order_kind = 'uslugi';
UPDATE silver.tender SET order_kind = 'works' WHERE order_kind = 'roboty_budowlane';

DO $$
BEGIN
    IF to_regclass('silver.support_form') IS NOT NULL THEN
        UPDATE silver.support_form SET code = 'grant' WHERE code = 'dotacja';
        UPDATE silver.support_form SET code = 'voucher' WHERE code = 'bon';
        UPDATE silver.support_form SET code = 'other' WHERE code = 'inne';
    END IF;
    IF to_regclass('silver.region') IS NOT NULL THEN
        UPDATE silver.region SET code = 'country', name = 'Poland', level = 'country' WHERE code = 'kraj';
        UPDATE silver.region SET code = 'eu', name = 'European Union', level = 'eu' WHERE code = 'ue';
        UPDATE silver.region SET level = 'voivodeship' WHERE level = 'wojewodztwo';
    END IF;
    IF to_regclass('silver.call_group') IS NOT NULL THEN
        UPDATE silver.call_group SET group_code = 'sme' WHERE group_code = 'msp';
        UPDATE silver.call_group SET group_code = 'micro' WHERE group_code = 'mikro';
        UPDATE silver.call_group SET group_code = 'small' WHERE group_code = 'male';
        UPDATE silver.call_group SET group_code = 'medium' WHERE group_code = 'srednie';
        UPDATE silver.call_group SET group_code = 'large' WHERE group_code = 'duze';
        UPDATE silver.call_group SET group_code = 'local_authority' WHERE group_code = 'jst';
        UPDATE silver.call_group SET group_code = 'other' WHERE group_code = 'inne';
    END IF;
    IF to_regclass('silver.criterion') IS NOT NULL THEN
        UPDATE silver.criterion SET code = 'SIZE' WHERE code = 'WIELKOSC';
        UPDATE silver.criterion SET code = 'AMOUNT' WHERE code = 'KWOTA';
        UPDATE silver.criterion SET code = 'DEADLINE' WHERE code = 'TERMIN';
        UPDATE silver.criterion SET code = 'SUPPORT_FORM' WHERE code = 'FORMA';
        UPDATE silver.criterion SET code = 'AID_INTENSITY' WHERE code = 'INTENSYWNOSC';
        UPDATE silver.criterion SET code = 'OWN_CONTRIBUTION' WHERE code = 'WKLAD_WLASNY';
        UPDATE silver.criterion SET confidence = 'column' WHERE confidence = 'kolumna';
        UPDATE silver.criterion SET confidence = 'source_filter' WHERE confidence = 'filtr_zrodla';
        UPDATE silver.criterion SET confidence = 'heuristic' WHERE confidence = 'heurystyka';
        UPDATE silver.criterion SET confidence = 'unknown' WHERE confidence IN ('nieznane', 'nieznany');
        UPDATE silver.criterion SET strictness = 'hard' WHERE strictness = 'twarde';
        UPDATE silver.criterion SET strictness = 'soft' WHERE strictness = 'miekkie';
        UPDATE silver.criterion SET value_text = 'micro' WHERE code = 'SIZE' AND value_text = 'mikro';
        UPDATE silver.criterion SET value_text = 'small' WHERE code = 'SIZE' AND value_text = 'male';
        UPDATE silver.criterion SET value_text = 'medium' WHERE code = 'SIZE' AND value_text = 'srednie';
        UPDATE silver.criterion SET value_text = 'large' WHERE code = 'SIZE' AND value_text = 'duze';
        UPDATE silver.criterion SET value_text = 'grant' WHERE code = 'SUPPORT_FORM' AND value_text = 'dotacja';
        UPDATE silver.criterion SET value_text = 'no' WHERE code = 'SIZE' AND value_text = 'nie';
    END IF;
END
$$;

DO $$
BEGIN
    IF to_regclass('silver.call') IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'silver.call'::regclass AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%%source_filter%%'
    ) THEN
        ALTER TABLE silver.call
            ADD CONSTRAINT call_for_sme_origin_check
            CHECK (for_sme_origin IN ('source_filter', 'column', 'heuristic'));
    END IF;
    IF to_regclass('silver.call_group') IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'silver.call_group'::regclass AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%%micro%%'
    ) THEN
        ALTER TABLE silver.call_group
            ADD CONSTRAINT call_group_code_check
            CHECK (group_code IN (
                'sme', 'micro', 'small', 'medium', 'large',
                'consortium', 'startup', 'research_body', 'local_authority', 'other'
            ));
    END IF;
    IF to_regclass('silver.region') IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'silver.region'::regclass AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%%voivodeship%%'
    ) THEN
        ALTER TABLE silver.region
            ADD CONSTRAINT region_level_check
            CHECK (level IN ('voivodeship', 'country', 'eu'));
    END IF;
END
$$;

CREATE OR REPLACE VIEW silver.v_call AS
SELECT *,
       CASE
           WHEN now() < opens_at THEN 'announced'
           WHEN now() > closes_at THEN 'closed'
           WHEN opens_at IS NOT NULL THEN 'open'
       END AS status
FROM silver.call;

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

