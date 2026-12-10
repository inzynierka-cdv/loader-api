-- Activity profiles (what a company does, a fixed list next to PKD) and PKD codes the model infers from a
-- call's description. Both are the model's best guess, not a stated fact: they get their own confidence,
-- 'inferred', ranked below what the model reads off the text ('llm') and above the regex rules.
-- The same list of profiles lives in backend-api (app/companies/activity.py) and frontend-app.

CREATE OR REPLACE FUNCTION silver.confidence_rank(confidence text) RETURNS int
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE confidence
        WHEN 'source_filter' THEN 1
        WHEN 'column' THEN 2
        WHEN 'document' THEN 3
        WHEN 'llm' THEN 4
        WHEN 'inferred' THEN 5
        WHEN 'heuristic' THEN 6
        ELSE 7
    END
$$;

ALTER TABLE silver.criterion DROP CONSTRAINT criterion_confidence_check,
    ADD CONSTRAINT criterion_confidence_check
        CHECK (confidence IN ('source_filter', 'column', 'document', 'llm', 'inferred', 'heuristic', 'unknown'));

ALTER TABLE silver.call_theme DROP CONSTRAINT call_theme_confidence_check,
    ADD CONSTRAINT call_theme_confidence_check
        CHECK (confidence IN ('source_filter', 'column', 'document', 'llm', 'inferred', 'heuristic', 'unknown'));

ALTER TABLE silver.call_pkd DROP CONSTRAINT call_pkd_confidence_check,
    ADD CONSTRAINT call_pkd_confidence_check
        CHECK (confidence IN ('source_filter', 'column', 'document', 'llm', 'inferred', 'heuristic', 'unknown'));

CREATE TABLE silver.activity_profile (
    code text PRIMARY KEY,
    name text NOT NULL
);

INSERT INTO silver.activity_profile (code, name) VALUES
    ('AGRICULTURE', 'Rolnictwo – uprawy'),
    ('LIVESTOCK', 'Hodowla zwierząt'),
    ('AQUACULTURE', 'Akwakultura (chów i hodowla ryb, organizmów wodnych)'),
    ('FISHING', 'Rybołówstwo i rybactwo'),
    ('FORESTRY', 'Leśnictwo i przemysł drzewny'),
    ('FOOD_PROCESSING', 'Przetwórstwo spożywcze'),
    ('MANUFACTURING', 'Produkcja przemysłowa i wydobycie'),
    ('CONSTRUCTION', 'Budownictwo'),
    ('ENERGY', 'Energetyka i OZE'),
    ('ENVIRONMENT', 'Gospodarka odpadami, wodno-ściekowa, ochrona środowiska'),
    ('TRADE', 'Handel'),
    ('TRANSPORT', 'Transport i logistyka'),
    ('TOURISM', 'Turystyka, hotelarstwo i gastronomia'),
    ('IT', 'IT, oprogramowanie i telekomunikacja'),
    ('CREATIVE', 'Kultura, media i przemysły kreatywne'),
    ('PROFESSIONAL', 'Usługi profesjonalne i biznesowe'),
    ('RESEARCH', 'Badania naukowe i prace rozwojowe'),
    ('FINANCE', 'Finanse i ubezpieczenia'),
    ('REAL_ESTATE', 'Nieruchomości'),
    ('HEALTH', 'Ochrona zdrowia'),
    ('SOCIAL_CARE', 'Pomoc społeczna i opieka'),
    ('EDUCATION', 'Edukacja i szkolenia'),
    ('SPORT', 'Sport i rekreacja'),
    ('PERSONAL_SERVICES', 'Usługi dla ludności');

-- Who a call is for, by line of business. Only the model fills it for now; a source column could later.
CREATE TABLE silver.call_activity (
    call_number  text NOT NULL REFERENCES silver.call ON DELETE CASCADE,
    profile_code text NOT NULL REFERENCES silver.activity_profile,
    confidence   text NOT NULL
        CONSTRAINT call_activity_confidence_check
        CHECK (confidence IN ('source_filter', 'column', 'document', 'llm', 'inferred', 'heuristic', 'unknown')),
    PRIMARY KEY (call_number, profile_code)
);
