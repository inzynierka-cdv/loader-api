-- Who may apply for a call: beneficiary types as facts, each with its confidence.
--
-- Sources name applicants in their own words or ids. silver.beneficiary_alias maps a (scheme, value) to one type of a
-- fixed list (silver.beneficiary_type). A value no alias maps is never guessed: it waits in
-- ops.v_unmapped_beneficiaries until someone adds the alias.
--
-- The first scheme is the funds portal's beneficiary filter (facet harvesting). Ingest searches the portal once per
-- beneficiary type and lands each result list whole, one file per type; silver.call_facet keeps which lists a call is
-- on. Each file is the complete list of its value (a snapshot), so a call missing from the next list loses the value.

-- No foreign key to silver.call: a listing the call table rejects (dates in the wrong order, say) must not take the
-- whole list of its file into quarantine. Facts join through silver.call, so a row without a listing says nothing.
CREATE TABLE silver.call_facet (
    call_number   text        NOT NULL,
    -- <source>:<facet>, e.g. portal:beneficiary
    facet         text        NOT NULL,
    -- The source's id of the value (the portal's 657 is micro, small and medium enterprises)
    value         text        NOT NULL,
    -- As the source prints it, for people reading ops.v_unmapped_beneficiaries
    label         text,
    is_active     boolean     NOT NULL DEFAULT true,
    first_seen_at timestamptz NOT NULL,
    last_seen_at  timestamptz NOT NULL,
    _file_id      bigint,
    PRIMARY KEY (call_number, facet, value)
);
CREATE INDEX ON silver.call_facet (facet, value) WHERE is_active;

-- Whether an ordinary company can be the type decides what the type says about company size:
--   yes:   every company (size facts come from the alias);
--   maybe: some companies are (an operator, a consortium partner, a non-public clinic or school);
--   no:    never a company.
CREATE TABLE silver.beneficiary_type (
    code     text PRIMARY KEY,
    name     text NOT NULL,
    business text NOT NULL CHECK (business IN ('yes', 'maybe', 'no'))
);

INSERT INTO silver.beneficiary_type (code, name, business) VALUES
    ('enterprise', 'Przedsiębiorstwa', 'yes'),
    ('any_entity', 'Każdy podmiot', 'yes'),
    ('public_service_company', 'Przedsiębiorstwa realizujące cele publiczne i operatorzy infrastruktury', 'maybe'),
    ('financial_institution', 'Instytucje finansowe', 'maybe'),
    ('business_support', 'Instytucje otoczenia biznesu i ośrodki innowacji', 'maybe'),
    ('partnership', 'Partnerstwa, konsorcja i klastry', 'maybe'),
    ('labour_market', 'Instytucje rynku pracy', 'maybe'),
    ('health_care', 'Podmioty lecznicze i uzdrowiska', 'maybe'),
    ('education', 'Szkoły, przedszkola i ośrodki kształcenia', 'maybe'),
    ('culture_sport', 'Kultura i sport', 'maybe'),
    ('social_economy', 'Ekonomia społeczna i pomoc społeczna', 'maybe'),
    ('farmer', 'Rolnicy i grupy producentów rolnych', 'maybe'),
    ('fisher', 'Rybacy', 'maybe'),
    ('other', 'Inne podmioty', 'maybe'),
    ('research_body', 'Uczelnie i organizacje badawcze', 'no'),
    ('local_authority', 'Jednostki samorządu terytorialnego', 'no'),
    ('public_body', 'Administracja i inne podmioty publiczne', 'no'),
    ('ngo', 'Organizacje pozarządowe i lokalne grupy działania', 'no'),
    ('social_partner', 'Izby gospodarcze, organizacje pracodawców i związki zawodowe', 'no'),
    ('church', 'Kościoły i związki wyznaniowe', 'no'),
    ('individual', 'Osoby fizyczne', 'no'),
    ('housing', 'Wspólnoty i spółdzielnie mieszkaniowe', 'no');

CREATE TABLE silver.beneficiary_alias (
    scheme      text NOT NULL,
    value       text NOT NULL,
    beneficiary text NOT NULL REFERENCES silver.beneficiary_type,
    -- Only for a type every company can be: the sizes the value admits; NULL admits every size
    sizes       text[] CHECK (sizes <@ ARRAY['micro', 'small', 'medium', 'large']),
    -- A heading of the source's tree of values, tagged along with any value under it. It says something only on its
    -- own: next to a more specific value of the same list it is ignored (silver.v_call_beneficiary_statement)
    category    boolean NOT NULL DEFAULT false,
    -- What the source calls it, for people
    label       text,
    PRIMARY KEY (scheme, value)
);

-- The portal's beneficiary filter (group 3756 of funduszeunijne.gov.pl). Keyed on the portal's ids, not its labels:
-- an id survives a label the portal rewords.
INSERT INTO silver.beneficiary_alias (scheme, value, beneficiary, sizes, label) VALUES
    ('portal:beneficiary', '657', 'enterprise', ARRAY['micro', 'small', 'medium'], 'Mikro, małe i średnie przedsiębiorstwa'),
    ('portal:beneficiary', '697', 'enterprise', ARRAY['large'], 'Duże przedsiębiorstwa'),
    ('portal:beneficiary', '658', 'individual', NULL, 'Osoba fizyczna'),
    ('portal:beneficiary', '660', 'public_body', NULL, 'Administracja publiczna'),
    ('portal:beneficiary', '661', 'public_body', NULL, 'Administracja rządowa'),
    ('portal:beneficiary', '662', 'local_authority', NULL, 'Jednostki Samorządu Terytorialnego'),
    ('portal:beneficiary', '663', 'public_service_company', NULL, 'Przedsiębiorstwa realizujące cele publiczne'),
    ('portal:beneficiary', '664', 'public_service_company', NULL, 'Kolej'),
    ('portal:beneficiary', '665', 'public_service_company', NULL, 'Organizatorzy i operatorzy transportu towarowego'),
    ('portal:beneficiary', '666', 'public_service_company', NULL, 'Podmioty zarządzające terenami inwestycyjnymi'),
    ('portal:beneficiary', '667', 'public_service_company', NULL, 'Porty lotnicze'),
    ('portal:beneficiary', '668', 'public_service_company', NULL, 'Porty śródlądowe i morskie'),
    ('portal:beneficiary', '669', 'public_service_company', NULL, 'Przedsiębiorstwa świadczące usługi publicznego transportu zbiorowego'),
    -- Water-law associations of landowners, not companies
    ('portal:beneficiary', '670', 'ngo', NULL, 'Spółki wodne'),
    ('portal:beneficiary', '672', 'financial_institution', NULL, 'Instytucje finansowe'),
    ('portal:beneficiary', '673', 'business_support', NULL, 'Instytucje otoczenia biznesu'),
    ('portal:beneficiary', '674', 'social_partner', NULL, 'Izby gospodarcze'),
    ('portal:beneficiary', '675', 'social_partner', NULL, 'Organizacje zrzeszające pracodawców'),
    ('portal:beneficiary', '676', 'partnership', NULL, 'Partnerstwa'),
    ('portal:beneficiary', '677', 'public_body', NULL, 'Europejskie ugrupowanie współpracy terytorialnej'),
    ('portal:beneficiary', '678', 'partnership', NULL, 'Klastry'),
    ('portal:beneficiary', '679', 'partnership', NULL, 'Konsorcja naukowo-przemysłowe'),
    ('portal:beneficiary', '680', 'partnership', NULL, 'Partnerstwa Publiczno-Prywatne'),
    -- A heading over public services and labour market institutions, which may be companies
    ('portal:beneficiary', '681', 'other', NULL, 'Służby publiczne inne niż administracja'),
    ('portal:beneficiary', '682', 'public_body', NULL, 'Instytucje integracji i pomocy społecznej'),
    ('portal:beneficiary', '683', 'public_body', NULL, 'Instytucje kultury i sportu'),
    ('portal:beneficiary', '684', 'public_body', NULL, 'Instytucje odpowiedzialne za gospodarkę wodną'),
    -- Employment agencies and training institutions are labour market institutions too, and many are companies
    ('portal:beneficiary', '685', 'labour_market', NULL, 'Instytucje rynku pracy'),
    ('portal:beneficiary', '686', 'public_body', NULL, 'Jednostki rządowe i samorządowe ochrony środowiska'),
    ('portal:beneficiary', '687', 'public_body', NULL, 'Lasy Państwowe, parki narodowe i krajobrazowe'),
    ('portal:beneficiary', '688', 'public_body', NULL, 'Rządowe organizacje turystyczne'),
    ('portal:beneficiary', '689', 'public_body', NULL, 'Straż pożarna i służby ratownicze'),
    ('portal:beneficiary', '690', 'public_body', NULL, 'Urzędy Morskie'),
    ('portal:beneficiary', '691', 'public_body', NULL, 'Wymiar sprawiedliwości'),
    ('portal:beneficiary', '692', 'public_body', NULL, 'Zarządcy dróg'),
    ('portal:beneficiary', '693', 'health_care', NULL, 'Instytucje ochrony zdrowia'),
    ('portal:beneficiary', '694', 'health_care', NULL, 'Niepubliczne zakłady opieki zdrowotnej mające umowę z NFZ'),
    ('portal:beneficiary', '695', 'public_body', NULL, 'Publiczne zakłady opieki zdrowotnej'),
    ('portal:beneficiary', '696', 'health_care', NULL, 'Uzdrowiska'),
    ('portal:beneficiary', '698', 'farmer', NULL, 'Rolnicy'),
    ('portal:beneficiary', '699', 'fisher', NULL, 'Rybacy'),
    ('portal:beneficiary', '700', 'other', NULL, 'Organizacje społeczne i związki wyznaniowe'),
    ('portal:beneficiary', '701', 'ngo', NULL, 'Centra aktywności lokalnej'),
    ('portal:beneficiary', '702', 'culture_sport', NULL, 'Kluby sportowe, centra sportu'),
    ('portal:beneficiary', '703', 'church', NULL, 'Kościoły i związki wyznaniowe'),
    ('portal:beneficiary', '704', 'culture_sport', NULL, 'Niepubliczne inwestycje kultury i sportu'),
    ('portal:beneficiary', '705', 'social_economy', NULL, 'Niepubliczne podmioty integracji i pomocy społecznej'),
    ('portal:beneficiary', '706', 'ngo', NULL, 'Organizacje pozarządowe'),
    ('portal:beneficiary', '707', 'social_economy', NULL, 'Podmioty ekonomii społecznej'),
    ('portal:beneficiary', '708', 'housing', NULL, 'Wspólnoty i spółdzielnie mieszkaniowe'),
    ('portal:beneficiary', '709', 'social_partner', NULL, 'Związki zawodowe'),
    ('portal:beneficiary', '710', 'education', NULL, 'Instytucje nauki i edukacji'),
    ('portal:beneficiary', '711', 'research_body', NULL, 'Jednostki naukowe'),
    ('portal:beneficiary', '712', 'education', NULL, 'Ośrodki kształcenia dorosłych'),
    ('portal:beneficiary', '713', 'education', NULL, 'Przedszkola i instytucje opieki'),
    ('portal:beneficiary', '714', 'education', NULL, 'Szkoły i inne placówki oświatowe'),
    ('portal:beneficiary', '715', 'research_body', NULL, 'Uczelnie wyższe'),
    ('portal:beneficiary', '835', 'other', NULL, 'Samorządy, organizacje i inne podmioty'),
    ('portal:beneficiary', '1142', 'business_support', NULL, 'Instytucje wspierające biznes'),
    ('portal:beneficiary', '1208', 'farmer', NULL, 'Grupy Producentów'),
    ('portal:beneficiary', '1225', 'public_body', NULL, 'Jednostki doradztwa rolniczego'),
    ('portal:beneficiary', '1231', 'ngo', NULL, 'Lokalne Grupy Działania'),
    ('portal:beneficiary', '1232', 'social_partner', NULL, 'Izby Rolnicze'),
    ('portal:beneficiary', '3466', 'business_support', NULL, 'Ośrodki innowacji'),
    ('portal:beneficiary', '3472', 'research_body', NULL, 'Organizacje badawcze'),
    ('portal:beneficiary', '4593', 'ngo', NULL, 'Rybackie Lokalne Grupy Działania');

-- The headings of the portal's tree. Every call tagged with a value under one is tagged with it too (835 sits on every
-- call that is not only for small and medium enterprises), so on its own a heading would hide every other type.
UPDATE silver.beneficiary_alias SET category = true
WHERE scheme = 'portal:beneficiary' AND value IN ('660', '663', '676', '681', '693', '700', '710', '835', '1142');

-- Every statement of who may apply, as a source made it: today the portal's lists, a fact the source filtered by
CREATE VIEW silver.v_call_beneficiary_label AS
SELECT f.call_number, f.facet AS scheme, f.value, f.label, 'source_filter'::text AS confidence
FROM silver.call_facet f
WHERE f.is_active AND f.facet = 'portal:beneficiary';

-- The statements that say something, with their type: a heading only when its list has nothing more specific.
-- A value without an alias stays, with no type: it is not known, so it must still count.
CREATE VIEW silver.v_call_beneficiary_statement AS
WITH labelled AS (
    SELECT l.call_number, l.scheme, l.value, l.label, l.confidence,
           a.beneficiary, a.sizes, t.business, COALESCE(a.category, false) AS category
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

CREATE VIEW silver.v_call_beneficiary AS
SELECT DISTINCT call_number, beneficiary, confidence
FROM silver.v_call_beneficiary_statement
WHERE beneficiary IS NOT NULL;

-- What the types of one statement (one call, one scheme) say about company size, as SIZE criteria:
--   * a type every company can be admits its sizes; hard when nothing else on the list is open, otherwise soft: a
--     partnership or an operator on the same list may still let another size in;
--   * a list of types no company can be: the call is not for companies (SIZE flag 'no', hard);
--   * otherwise (a type only some companies are, or a value no alias maps yet) nothing: unknown, not excluded.
CREATE VIEW silver.v_beneficiary_size AS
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
)
SELECT l.call_number, 'SIZE'::text AS code, 'in'::text AS operator, a.size AS value_text,
       NULL::numeric AS value_num, NULL::numeric AS value_num_to,
       CASE WHEN l.open_question THEN 'soft' ELSE 'hard' END AS strictness,
       l.confidence, l.scheme AS value_origin
FROM list l
JOIN admitted a USING (call_number, scheme, confidence)
UNION ALL
SELECT l.call_number, 'SIZE', 'flag', 'no', NULL, NULL, 'hard', l.confidence, l.scheme
FROM list l
WHERE NOT l.open_question
  AND NOT EXISTS (
      SELECT 1 FROM admitted a
      WHERE a.call_number = l.call_number AND a.scheme = l.scheme AND a.confidence = l.confidence
  );

-- Values sources use that no alias maps yet: add them to silver.beneficiary_alias in a migration
CREATE VIEW ops.v_unmapped_beneficiaries AS
SELECT l.scheme, l.value, max(l.label) AS label, count(DISTINCT l.call_number) AS calls
FROM silver.v_call_beneficiary_label l
LEFT JOIN silver.beneficiary_alias a ON a.scheme = l.scheme AND a.value = l.value
WHERE a.beneficiary IS NULL
GROUP BY l.scheme, l.value;
