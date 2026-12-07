-- Databases that already applied the earlier migrations still have raw, core and marts.
-- A fresh database creates bronze, silver and gold directly, so the renames are skipped.
-- Function and view bodies keep the old qualifiers until they are rewritten here.

DO $$
BEGIN
    IF to_regnamespace('raw') IS NOT NULL AND to_regnamespace('bronze') IS NULL THEN
        ALTER SCHEMA raw RENAME TO bronze;
    END IF;
    IF to_regnamespace('core') IS NOT NULL AND to_regnamespace('silver') IS NULL THEN
        ALTER SCHEMA core RENAME TO silver;
    END IF;
    IF to_regnamespace('marts') IS NOT NULL AND to_regnamespace('gold') IS NULL THEN
        ALTER SCHEMA marts RENAME TO gold;
    END IF;
END
$$;

DO $$
DECLARE
    object_id oid;
    definition text;
    rewritten text;
    schema_name text;
    view_name text;
BEGIN
    FOR object_id IN
        SELECT p.oid
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname IN ('bronze', 'silver', 'gold', 'ops')
    LOOP
        definition := pg_get_functiondef(object_id);
        rewritten := replace(replace(replace(definition, 'core.', 'silver.'), 'raw.', 'bronze.'), 'marts.', 'gold.');
        IF rewritten <> definition THEN
            EXECUTE rewritten;
        END IF;
    END LOOP;

    FOR schema_name, view_name, object_id IN
        SELECT n.nspname, c.relname, c.oid
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind = 'v'
          AND n.nspname IN ('bronze', 'silver', 'gold')
    LOOP
        definition := pg_get_viewdef(object_id, true);
        rewritten := replace(replace(replace(definition, 'core.', 'silver.'), 'raw.', 'bronze.'), 'marts.', 'gold.');
        IF rewritten <> definition THEN
            EXECUTE format(
                'CREATE OR REPLACE VIEW %%I.%%I AS %%s',
                schema_name,
                view_name,
                rtrim(rewritten, E' \n;')
            );
        END IF;
    END LOOP;
END
$$;
