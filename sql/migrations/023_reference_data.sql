-- Reference data (stage 5 of the accuracy plan): where a place is, which places a call means, how much regional aid a
-- place allows, and the national smart specialisations. Data that changes yearly comes as a source (TERYT); data fixed
-- by a regulation or a classification is seeded here, with the document it comes from.

-- 1. TERYT (source `teryt`, contracts/teryt.yaml): the official TERC file of GUS (eteryt.stat.gov.pl, "TERC urzędowy"),
--    uploaded to landing/teryt/ by hand once a year. Codes: 2 digits a voivodeship, 4 a county (powiat, also a city with
--    powiat rights), 7 a gmina (woj + pow + gmi + rodzaj) or part of one (town or rural area of an urban-rural gmina,
--    districts of large cities).
SELECT ops.create_raw_table('teryt');

CREATE TABLE silver.teryt_unit (
    -- One register today (TERC); the scope of the snapshot
    registry      text        NOT NULL,
    code          text        NOT NULL CHECK (code ~ '^(\d{2}|\d{4}|\d{7})$'),
    name          text        NOT NULL,
    -- NAZWA_DOD as GUS writes it: województwo, powiat, miasto na prawach powiatu, gmina miejska, obszar wiejski...
    kind_name     text,
    rodz          text,
    -- STAN_NA: the date the register describes
    valid_on      date,
    is_active     boolean     NOT NULL DEFAULT true,
    first_seen_at timestamptz NOT NULL,
    last_seen_at  timestamptz NOT NULL,
    _file_id      bigint,
    PRIMARY KEY (registry, code)
);

-- The units in force, with their level and the names of the voivodeship and county they belong to.
-- gmina: the 6-digit key of a gmina (woj + pow + gmi), the same for the gmina and its parts.
CREATE VIEW silver.v_teryt_unit AS
SELECT t.code,
       t.name,
       t.kind_name,
       CASE WHEN length(t.code) = 2 THEN 'voivodeship'
            WHEN length(t.code) = 4 THEN 'county'
            WHEN t.rodz IN ('1', '2', '3') THEN 'municipality'
            ELSE 'part' END AS level,
       CASE WHEN length(t.code) = 7 THEN left(t.code, 6) END AS gmina,
       lower(v.name) AS voivodeship,
       p.name AS county,
       t.valid_on
FROM silver.teryt_unit t
LEFT JOIN silver.teryt_unit v ON v.registry = t.registry AND v.code = left(t.code, 2) AND v.is_active
LEFT JOIN silver.teryt_unit p ON p.registry = t.registry AND length(t.code) = 7 AND p.code = left(t.code, 4)
                              AND p.is_active
WHERE t.registry = 'TERC' AND t.is_active;

-- The voivodeships the loader knows by name (silver.region) get their TERYT codes: the two meet in area resolution
ALTER TABLE silver.region ADD COLUMN teryt text;
UPDATE silver.region r SET teryt = v.teryt
FROM (VALUES ('dolnośląskie', '02'), ('kujawsko-pomorskie', '04'), ('lubelskie', '06'), ('lubuskie', '08'),
             ('łódzkie', '10'), ('małopolskie', '12'), ('mazowieckie', '14'), ('opolskie', '16'),
             ('podkarpackie', '18'), ('podlaskie', '20'), ('pomorskie', '22'), ('śląskie', '24'),
             ('świętokrzyskie', '26'), ('warmińsko-mazurskie', '28'), ('wielkopolskie', '30'),
             ('zachodniopomorskie', '32')) AS v(code, teryt)
WHERE r.code = v.code;

-- 2. NUTS 2 and NUTS 3 (statistical regions and subregions): the regional aid map and many regulaminy name them.
--    Names: GUS, "Klasyfikacja NUTS w Polsce", sheet "NUTS 2016, 2021 i 2024" (the Polish units did not change).
--    Counties: Eurostat, "EU-27-LAU-2025-NUTS-2024.xlsx" (each gmina's NUTS 3), checked against TERC of 2026-01-01:
--    every county lies in exactly one subregion.
CREATE TABLE silver.nuts_unit (
    code  text PRIMARY KEY,
    name  text NOT NULL,
    level integer NOT NULL CHECK (level IN (2, 3))
);

INSERT INTO silver.nuts_unit (code, name, level) VALUES
    ('PL21', 'Małopolskie', 2),
    ('PL213', 'Miasto Kraków', 3),
    ('PL214', 'Krakowski', 3),
    ('PL217', 'Tarnowski', 3),
    ('PL218', 'Nowosądecki', 3),
    ('PL219', 'Nowotarski', 3),
    ('PL21A', 'Oświęcimski', 3),
    ('PL22', 'Śląskie', 2),
    ('PL224', 'Częstochowski', 3),
    ('PL225', 'Bielski', 3),
    ('PL227', 'Rybnicki', 3),
    ('PL228', 'Bytomski', 3),
    ('PL229', 'Gliwicki', 3),
    ('PL22A', 'Katowicki', 3),
    ('PL22B', 'Sosnowiecki', 3),
    ('PL22C', 'Tyski', 3),
    ('PL41', 'Wielkopolskie', 2),
    ('PL411', 'Pilski', 3),
    ('PL414', 'Koniński', 3),
    ('PL415', 'Miasto Poznań', 3),
    ('PL416', 'Kaliski', 3),
    ('PL417', 'Leszczyński', 3),
    ('PL418', 'Poznański', 3),
    ('PL42', 'Zachodniopomorskie', 2),
    ('PL424', 'Miasto Szczecin', 3),
    ('PL426', 'Koszaliński', 3),
    ('PL427', 'Szczecinecko-pyrzycki', 3),
    ('PL428', 'Szczeciński', 3),
    ('PL43', 'Lubuskie', 2),
    ('PL431', 'Gorzowski', 3),
    ('PL432', 'Zielonogórski', 3),
    ('PL51', 'Dolnośląskie', 2),
    ('PL514', 'Miasto Wrocław', 3),
    ('PL515', 'Jeleniogórski', 3),
    ('PL516', 'Legnicko-głogowski', 3),
    ('PL517', 'Wałbrzyski', 3),
    ('PL518', 'Wrocławski', 3),
    ('PL52', 'Opolskie', 2),
    ('PL523', 'Nyski', 3),
    ('PL524', 'Opolski', 3),
    ('PL61', 'Kujawsko-pomorskie', 2),
    ('PL613', 'Bydgosko-toruński', 3),
    ('PL616', 'Grudziądzki', 3),
    ('PL617', 'Inowrocławski', 3),
    ('PL618', 'Świecki', 3),
    ('PL619', 'Włocławski', 3),
    ('PL62', 'Warmińsko-mazurskie', 2),
    ('PL621', 'Elbląski', 3),
    ('PL622', 'Olsztyński', 3),
    ('PL623', 'Ełcki', 3),
    ('PL63', 'Pomorskie', 2),
    ('PL633', 'Trójmiejski', 3),
    ('PL634', 'Gdański', 3),
    ('PL636', 'Słupski', 3),
    ('PL637', 'Chojnicki', 3),
    ('PL638', 'Starogardzki', 3),
    ('PL71', 'Łódzkie', 2),
    ('PL711', 'Miasto Łódź', 3),
    ('PL712', 'Łódzki', 3),
    ('PL713', 'Piotrkowski', 3),
    ('PL714', 'Sieradzki', 3),
    ('PL715', 'Skierniewicki', 3),
    ('PL72', 'Świętokrzyskie', 2),
    ('PL721', 'Kielecki', 3),
    ('PL722', 'Sandomiersko-jędrzejowski', 3),
    ('PL81', 'Lubelskie', 2),
    ('PL811', 'Bialski', 3),
    ('PL812', 'Chełmsko-zamojski', 3),
    ('PL814', 'Lubelski', 3),
    ('PL815', 'Puławski', 3),
    ('PL82', 'Podkarpackie', 2),
    ('PL821', 'Krośnieński', 3),
    ('PL822', 'Przemyski', 3),
    ('PL823', 'Rzeszowski', 3),
    ('PL824', 'Tarnobrzeski', 3),
    ('PL84', 'Podlaskie', 2),
    ('PL841', 'Białostocki', 3),
    ('PL842', 'Łomżyński', 3),
    ('PL843', 'Suwalski', 3),
    ('PL91', 'Warszawski stołeczny', 2),
    ('PL911', 'Miasto Warszawa', 3),
    ('PL912', 'Warszawski wschodni', 3),
    ('PL913', 'Warszawski zachodni', 3),
    ('PL92', 'Mazowiecki regionalny', 2),
    ('PL921', 'Radomski', 3),
    ('PL922', 'Ciechanowski', 3),
    ('PL923', 'Płocki', 3),
    ('PL924', 'Ostrołęcki', 3),
    ('PL925', 'Siedlecki', 3),
    ('PL926', 'Żyrardowski', 3);

CREATE TABLE silver.nuts_county (
    -- TERYT code of the county
    county text PRIMARY KEY CHECK (county ~ '^\d{4}$'),
    nuts3  text NOT NULL REFERENCES silver.nuts_unit
);

INSERT INTO silver.nuts_county (county, nuts3) VALUES
    ('0201', 'PL515'),
    ('0202', 'PL517'),
    ('0203', 'PL516'),
    ('0204', 'PL516'),
    ('0205', 'PL515'),
    ('0206', 'PL515'),
    ('0207', 'PL515'),
    ('0208', 'PL517'),
    ('0209', 'PL516'),
    ('0210', 'PL515'),
    ('0211', 'PL516'),
    ('0212', 'PL515'),
    ('0213', 'PL518'),
    ('0214', 'PL518'),
    ('0215', 'PL518'),
    ('0216', 'PL516'),
    ('0217', 'PL518'),
    ('0218', 'PL518'),
    ('0219', 'PL517'),
    ('0220', 'PL518'),
    ('0221', 'PL517'),
    ('0222', 'PL518'),
    ('0223', 'PL518'),
    ('0224', 'PL517'),
    ('0225', 'PL515'),
    ('0226', 'PL515'),
    ('0261', 'PL515'),
    ('0262', 'PL516'),
    ('0264', 'PL514'),
    ('0265', 'PL517'),
    ('0401', 'PL619'),
    ('0402', 'PL616'),
    ('0403', 'PL613'),
    ('0404', 'PL616'),
    ('0405', 'PL616'),
    ('0406', 'PL616'),
    ('0407', 'PL617'),
    ('0408', 'PL619'),
    ('0409', 'PL617'),
    ('0410', 'PL617'),
    ('0411', 'PL619'),
    ('0412', 'PL616'),
    ('0413', 'PL618'),
    ('0414', 'PL618'),
    ('0415', 'PL613'),
    ('0416', 'PL618'),
    ('0417', 'PL616'),
    ('0418', 'PL619'),
    ('0419', 'PL617'),
    ('0461', 'PL613'),
    ('0462', 'PL616'),
    ('0463', 'PL613'),
    ('0464', 'PL619'),
    ('0601', 'PL811'),
    ('0602', 'PL812'),
    ('0603', 'PL812'),
    ('0604', 'PL812'),
    ('0605', 'PL815'),
    ('0606', 'PL812'),
    ('0607', 'PL815'),
    ('0608', 'PL814'),
    ('0609', 'PL814'),
    ('0610', 'PL814'),
    ('0611', 'PL815'),
    ('0612', 'PL815'),
    ('0613', 'PL811'),
    ('0614', 'PL815'),
    ('0615', 'PL811'),
    ('0616', 'PL815'),
    ('0617', 'PL814'),
    ('0618', 'PL812'),
    ('0619', 'PL811'),
    ('0620', 'PL812'),
    ('0661', 'PL811'),
    ('0662', 'PL812'),
    ('0663', 'PL814'),
    ('0664', 'PL812'),
    ('0801', 'PL431'),
    ('0802', 'PL432'),
    ('0803', 'PL431'),
    ('0804', 'PL432'),
    ('0805', 'PL431'),
    ('0806', 'PL431'),
    ('0807', 'PL431'),
    ('0808', 'PL432'),
    ('0809', 'PL432'),
    ('0810', 'PL432'),
    ('0811', 'PL432'),
    ('0812', 'PL432'),
    ('0861', 'PL431'),
    ('0862', 'PL432'),
    ('1001', 'PL713'),
    ('1002', 'PL715'),
    ('1003', 'PL714'),
    ('1004', 'PL715'),
    ('1005', 'PL715'),
    ('1006', 'PL712'),
    ('1007', 'PL713'),
    ('1008', 'PL712'),
    ('1009', 'PL714'),
    ('1010', 'PL713'),
    ('1011', 'PL714'),
    ('1012', 'PL713'),
    ('1013', 'PL715'),
    ('1014', 'PL714'),
    ('1015', 'PL715'),
    ('1016', 'PL713'),
    ('1017', 'PL714'),
    ('1018', 'PL714'),
    ('1019', 'PL714'),
    ('1020', 'PL712'),
    ('1021', 'PL712'),
    ('1061', 'PL711'),
    ('1062', 'PL713'),
    ('1063', 'PL715'),
    ('1201', 'PL214'),
    ('1202', 'PL217'),
    ('1203', 'PL21A'),
    ('1204', 'PL217'),
    ('1205', 'PL218'),
    ('1206', 'PL214'),
    ('1207', 'PL218'),
    ('1208', 'PL214'),
    ('1209', 'PL214'),
    ('1210', 'PL218'),
    ('1211', 'PL219'),
    ('1212', 'PL21A'),
    ('1213', 'PL21A'),
    ('1214', 'PL214'),
    ('1215', 'PL219'),
    ('1216', 'PL217'),
    ('1217', 'PL219'),
    ('1218', 'PL21A'),
    ('1219', 'PL214'),
    ('1261', 'PL213'),
    ('1262', 'PL218'),
    ('1263', 'PL217'),
    ('1401', 'PL921'),
    ('1402', 'PL922'),
    ('1403', 'PL925'),
    ('1404', 'PL923'),
    ('1405', 'PL913'),
    ('1406', 'PL926'),
    ('1407', 'PL921'),
    ('1408', 'PL912'),
    ('1409', 'PL921'),
    ('1410', 'PL925'),
    ('1411', 'PL924'),
    ('1412', 'PL912'),
    ('1413', 'PL922'),
    ('1414', 'PL913'),
    ('1415', 'PL924'),
    ('1416', 'PL924'),
    ('1417', 'PL912'),
    ('1418', 'PL913'),
    ('1419', 'PL923'),
    ('1420', 'PL922'),
    ('1421', 'PL913'),
    ('1422', 'PL924'),
    ('1423', 'PL921'),
    ('1424', 'PL922'),
    ('1425', 'PL921'),
    ('1426', 'PL925'),
    ('1427', 'PL923'),
    ('1428', 'PL926'),
    ('1429', 'PL925'),
    ('1430', 'PL921'),
    ('1432', 'PL913'),
    ('1433', 'PL925'),
    ('1434', 'PL912'),
    ('1435', 'PL924'),
    ('1436', 'PL921'),
    ('1437', 'PL922'),
    ('1438', 'PL926'),
    ('1461', 'PL924'),
    ('1462', 'PL923'),
    ('1463', 'PL921'),
    ('1464', 'PL925'),
    ('1465', 'PL911'),
    ('1601', 'PL523'),
    ('1602', 'PL523'),
    ('1603', 'PL524'),
    ('1604', 'PL524'),
    ('1605', 'PL524'),
    ('1606', 'PL523'),
    ('1607', 'PL523'),
    ('1608', 'PL524'),
    ('1609', 'PL524'),
    ('1610', 'PL523'),
    ('1611', 'PL524'),
    ('1661', 'PL524'),
    ('1801', 'PL821'),
    ('1802', 'PL821'),
    ('1803', 'PL824'),
    ('1804', 'PL822'),
    ('1805', 'PL821'),
    ('1806', 'PL823'),
    ('1807', 'PL821'),
    ('1808', 'PL824'),
    ('1809', 'PL822'),
    ('1810', 'PL823'),
    ('1811', 'PL824'),
    ('1812', 'PL824'),
    ('1813', 'PL822'),
    ('1814', 'PL822'),
    ('1815', 'PL823'),
    ('1816', 'PL823'),
    ('1817', 'PL821'),
    ('1818', 'PL824'),
    ('1819', 'PL823'),
    ('1820', 'PL824'),
    ('1821', 'PL821'),
    ('1861', 'PL821'),
    ('1862', 'PL822'),
    ('1863', 'PL823'),
    ('1864', 'PL824'),
    ('2001', 'PL843'),
    ('2002', 'PL841'),
    ('2003', 'PL842'),
    ('2004', 'PL843'),
    ('2005', 'PL842'),
    ('2006', 'PL842'),
    ('2007', 'PL842'),
    ('2008', 'PL843'),
    ('2009', 'PL843'),
    ('2010', 'PL842'),
    ('2011', 'PL841'),
    ('2012', 'PL843'),
    ('2013', 'PL842'),
    ('2014', 'PL842'),
    ('2061', 'PL841'),
    ('2062', 'PL842'),
    ('2063', 'PL843'),
    ('2201', 'PL636'),
    ('2202', 'PL637'),
    ('2203', 'PL637'),
    ('2204', 'PL634'),
    ('2205', 'PL634'),
    ('2206', 'PL637'),
    ('2207', 'PL638'),
    ('2208', 'PL636'),
    ('2209', 'PL638'),
    ('2210', 'PL634'),
    ('2211', 'PL634'),
    ('2212', 'PL636'),
    ('2213', 'PL638'),
    ('2214', 'PL638'),
    ('2215', 'PL634'),
    ('2216', 'PL638'),
    ('2261', 'PL633'),
    ('2262', 'PL633'),
    ('2263', 'PL636'),
    ('2264', 'PL633'),
    ('2401', 'PL22B'),
    ('2402', 'PL225'),
    ('2403', 'PL225'),
    ('2404', 'PL224'),
    ('2405', 'PL229'),
    ('2406', 'PL224'),
    ('2407', 'PL228'),
    ('2408', 'PL22C'),
    ('2409', 'PL224'),
    ('2410', 'PL22C'),
    ('2411', 'PL227'),
    ('2412', 'PL227'),
    ('2413', 'PL228'),
    ('2414', 'PL22C'),
    ('2415', 'PL227'),
    ('2416', 'PL22B'),
    ('2417', 'PL225'),
    ('2461', 'PL225'),
    ('2462', 'PL228'),
    ('2463', 'PL22A'),
    ('2464', 'PL224'),
    ('2465', 'PL22B'),
    ('2466', 'PL229'),
    ('2467', 'PL227'),
    ('2468', 'PL22B'),
    ('2469', 'PL22A'),
    ('2470', 'PL22A'),
    ('2471', 'PL228'),
    ('2472', 'PL22A'),
    ('2473', 'PL227'),
    ('2474', 'PL22A'),
    ('2475', 'PL22B'),
    ('2476', 'PL22A'),
    ('2477', 'PL22C'),
    ('2478', 'PL229'),
    ('2479', 'PL227'),
    ('2601', 'PL722'),
    ('2602', 'PL722'),
    ('2603', 'PL722'),
    ('2604', 'PL721'),
    ('2605', 'PL721'),
    ('2606', 'PL722'),
    ('2607', 'PL721'),
    ('2608', 'PL722'),
    ('2609', 'PL722'),
    ('2610', 'PL721'),
    ('2611', 'PL721'),
    ('2612', 'PL722'),
    ('2613', 'PL722'),
    ('2661', 'PL721'),
    ('2801', 'PL622'),
    ('2802', 'PL621'),
    ('2803', 'PL621'),
    ('2804', 'PL621'),
    ('2805', 'PL623'),
    ('2806', 'PL623'),
    ('2807', 'PL621'),
    ('2808', 'PL622'),
    ('2809', 'PL622'),
    ('2810', 'PL622'),
    ('2811', 'PL622'),
    ('2812', 'PL621'),
    ('2813', 'PL623'),
    ('2814', 'PL622'),
    ('2815', 'PL621'),
    ('2816', 'PL623'),
    ('2817', 'PL622'),
    ('2818', 'PL623'),
    ('2819', 'PL623'),
    ('2861', 'PL621'),
    ('2862', 'PL622'),
    ('3001', 'PL411'),
    ('3002', 'PL411'),
    ('3003', 'PL414'),
    ('3004', 'PL417'),
    ('3005', 'PL417'),
    ('3006', 'PL416'),
    ('3007', 'PL416'),
    ('3008', 'PL416'),
    ('3009', 'PL414'),
    ('3010', 'PL414'),
    ('3011', 'PL417'),
    ('3012', 'PL416'),
    ('3013', 'PL417'),
    ('3014', 'PL417'),
    ('3015', 'PL417'),
    ('3016', 'PL418'),
    ('3017', 'PL416'),
    ('3018', 'PL416'),
    ('3019', 'PL411'),
    ('3020', 'PL416'),
    ('3021', 'PL418'),
    ('3022', 'PL417'),
    ('3023', 'PL414'),
    ('3024', 'PL418'),
    ('3025', 'PL418'),
    ('3026', 'PL418'),
    ('3027', 'PL414'),
    ('3028', 'PL411'),
    ('3029', 'PL417'),
    ('3030', 'PL414'),
    ('3031', 'PL411'),
    ('3061', 'PL416'),
    ('3062', 'PL414'),
    ('3063', 'PL417'),
    ('3064', 'PL415'),
    ('3201', 'PL426'),
    ('3202', 'PL427'),
    ('3203', 'PL427'),
    ('3204', 'PL428'),
    ('3205', 'PL428'),
    ('3206', 'PL428'),
    ('3207', 'PL428'),
    ('3208', 'PL426'),
    ('3209', 'PL426'),
    ('3210', 'PL427'),
    ('3211', 'PL428'),
    ('3212', 'PL427'),
    ('3213', 'PL426'),
    ('3214', 'PL428'),
    ('3215', 'PL427'),
    ('3216', 'PL427'),
    ('3217', 'PL427'),
    ('3218', 'PL427'),
    ('3261', 'PL426'),
    ('3262', 'PL424'),
    ('3263', 'PL428');

-- 3. Areas a call may be limited to, as sets of TERYT units: a unit is in the area when one of the area's codes is a
--    prefix of the unit's code (a county holds its gminy, a voivodeship its counties).
--    eastern_poland: the programme Fundusze Europejskie dla Polski Wschodniej 2021-2027 covers lubelskie,
--    podkarpackie, podlaskie, świętokrzyskie, warmińsko-mazurskie and the NUTS 2 region Mazowiecki regionalny
--    (Mazowieckie without Warszawski stołeczny).
CREATE TABLE silver.area (
    code   text PRIMARY KEY,
    name   text NOT NULL,
    kind   text NOT NULL CHECK (kind IN ('nuts2', 'nuts3', 'eastern_poland')),
    source text NOT NULL
);

CREATE TABLE silver.area_unit (
    area text NOT NULL REFERENCES silver.area ON DELETE CASCADE,
    unit text NOT NULL CHECK (unit ~ '^(\d{2}|\d{4}|\d{6})$'),
    PRIMARY KEY (area, unit)
);

INSERT INTO silver.area (code, name, kind, source)
SELECT code, name, CASE level WHEN 2 THEN 'nuts2' ELSE 'nuts3' END, 'GUS: Klasyfikacja NUTS w Polsce (NUTS 2024)'
FROM silver.nuts_unit;

INSERT INTO silver.area_unit (area, unit)
SELECT nuts3, county FROM silver.nuts_county
UNION ALL
SELECT left(nuts3, 4), county FROM silver.nuts_county;

INSERT INTO silver.area (code, name, kind, source) VALUES
    ('EASTERN_POLAND', 'Polska Wschodnia', 'eastern_poland',
     'Program Fundusze Europejskie dla Polski Wschodniej 2021-2027: obszar programu');

INSERT INTO silver.area_unit (area, unit)
SELECT 'EASTERN_POLAND', unit FROM (VALUES ('06'), ('18'), ('20'), ('26'), ('28')) AS v(unit)
UNION ALL
SELECT 'EASTERN_POLAND', county FROM silver.nuts_county WHERE left(nuts3, 4) = 'PL92';

-- Whether a TERYT unit (any level) lies in an area
CREATE FUNCTION silver.in_area(area text, unit text) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT EXISTS (
        SELECT 1 FROM silver.area_unit a
        WHERE a.area = in_area.area AND left(in_area.unit, length(a.unit)) = a.unit
    )
$$;

-- 4. Regional aid map 2022-2027: Rozporządzenie Rady Ministrów z dnia 14 grudnia 2021 r. w sprawie ustalenia mapy
--    pomocy regionalnej na lata 2022–2027, consolidated text Dz.U. 2026 poz. 1117 (with the amendment Dz.U. 2025
--    poz. 908), annex. The maximum intensity for a large enterprise, per area and period; row_ref is the annex row
--    (part I: art. 107(3)(a) areas, part II: art. 107(3)(c)). The increase for Just Transition areas is already in the
--    annex rows (former § 5). A place with no row (Warsaw, the rest of Warszawski stołeczny) allows no regional aid.
--    A row that names an area "except" a part is the area's row; the part has its own, more specific row.
CREATE TABLE silver.aid_map (
    row_ref    text    NOT NULL,
    article    text    NOT NULL CHECK (article IN ('a', 'c')),
    area       text    REFERENCES silver.area,
    -- 6-digit gmina key, for rows that list gminy by name
    gmina      text    CHECK (gmina ~ '^\d{6}$'),
    gmina_name text,
    intensity  numeric(5, 2) NOT NULL CHECK (intensity > 0 AND intensity <= 100),
    valid_from date    NOT NULL,
    valid_to   date    NOT NULL,
    CHECK ((area IS NULL) <> (gmina IS NULL)),
    CHECK (valid_from <= valid_to)
);

INSERT INTO silver.aid_map (row_ref, article, area, intensity, valid_from, valid_to)
SELECT a.row_ref, a.article, a.area, p.intensity, p.valid_from::date, p.valid_to::date
FROM (VALUES
    ('I.3', 'a', 'PL81', 50, 50), ('I.4', 'a', 'PL82', 50, 50), ('I.5', 'a', 'PL84', 50, 50),
    ('I.6', 'a', 'PL72', 50, 50), ('I.7', 'a', 'PL62', 50, 50),
    ('I.8', 'a', 'PL21', 40, 40), ('I.9', 'a', 'PL21A', 40, 50),
    ('I.10', 'a', 'PL42', 40, 40), ('I.11', 'a', 'PL43', 40, 40), ('I.12', 'a', 'PL52', 40, 40),
    ('I.13', 'a', 'PL61', 40, 40), ('I.14', 'a', 'PL71', 40, 40),
    ('I.16', 'a', 'PL92', 40, 40), ('I.17', 'a', 'PL925', 50, 50),
    ('I.18', 'a', 'PL22', 30, 30),
    ('I.19', 'a', 'PL22A', 30, 40), ('I.19', 'a', 'PL22B', 30, 40), ('I.19', 'a', 'PL22C', 30, 40),
    ('I.19', 'a', 'PL225', 30, 40), ('I.19', 'a', 'PL227', 30, 40), ('I.19', 'a', 'PL228', 30, 40),
    ('I.19', 'a', 'PL229', 30, 40),
    ('I.20', 'a', 'PL63', 30, 30)
) AS a(row_ref, article, area, first, second)
JOIN LATERAL (VALUES
    (a.first, '2022-01-01', '2023-02-15'),
    (a.second, '2023-02-16', '2027-12-31')
) AS p(intensity, valid_from, valid_to) ON true;

INSERT INTO silver.aid_map (row_ref, article, area, intensity, valid_from, valid_to)
SELECT a.row_ref, 'c', a.area, p.intensity, p.valid_from::date, p.valid_to::date
FROM (VALUES
    ('II.7', 'PL411', 25, 25), ('II.8', 'PL414', 25, 25), ('II.9', 'PL415', 20, 15), ('II.10', 'PL416', 25, 25),
    ('II.11', 'PL417', 25, 25), ('II.12', 'PL418', 20, 15),
    ('II.14', 'PL514', 20, 15), ('II.15', 'PL515', 25, 25), ('II.16', 'PL516', 25, 25), ('II.17', 'PL517', 25, 25),
    ('II.18', 'PL518', 25, 25)
) AS a(row_ref, area, first, second)
JOIN LATERAL (VALUES
    (a.first, '2022-01-01', '2024-12-31'),
    (a.second, '2025-01-01', '2027-12-31')
) AS p(intensity, valid_from, valid_to) ON true;

-- Gminy the annex lists by name (I.15 Łódzkie, II.3 Warszawski wschodni, II.4 Warszawski zachodni), resolved to TERC
-- codes of 2026-01-01; each name matched exactly one gmina of its voivodeship or subregion. "Gminy" Bełchatów and
-- Radomsko are the rural gminy; the towns are listed as "miasta".
INSERT INTO silver.aid_map (row_ref, article, gmina, gmina_name, intensity, valid_from, valid_to)
SELECT g.row_ref, p.article, g.gmina, g.name, p.intensity, p.valid_from::date, p.valid_to::date
FROM (VALUES
    ('I.15', '101010', 'Wola Krzysztoporska'),
    ('I.15', '101008', 'Rozprza'),
    ('I.15', '100102', 'Bełchatów'),
    ('I.15', '100103', 'Drużbice'),
    ('I.15', '100104', 'Kleszczów'),
    ('I.15', '100105', 'Kluki'),
    ('I.15', '100106', 'Rusiec'),
    ('I.15', '100107', 'Szczerców'),
    ('I.15', '100108', 'Zelów'),
    ('I.15', '101003', 'Gorzkowice'),
    ('I.15', '101202', 'Dobryszyce'),
    ('I.15', '101204', 'Gomunice'),
    ('I.15', '101205', 'Kamieńsk'),
    ('I.15', '101208', 'Lgota Wielka'),
    ('I.15', '101209', 'Ładzice'),
    ('I.15', '101212', 'Radomsko'),
    ('I.15', '100901', 'Działoszyn'),
    ('I.15', '100902', 'Kiełczygłów'),
    ('I.15', '100903', 'Nowa Brzeźnica'),
    ('I.15', '100904', 'Pajęczno'),
    ('I.15', '100905', 'Rząśnia'),
    ('I.15', '100906', 'Siemkowice'),
    ('I.15', '100907', 'Strzelce Wielkie'),
    ('I.15', '100908', 'Sulmierzyce'),
    ('I.15', '101702', 'Czarnożyły'),
    ('I.15', '101703', 'Konopnica'),
    ('I.15', '101705', 'Osjaków'),
    ('I.15', '101706', 'Ostrówek'),
    ('I.15', '101709', 'Wieluń'),
    ('I.15', '101710', 'Wierzchlas'),
    ('I.15', '100304', 'Widawa'),
    ('I.15', '101411', 'Złoczew'),
    ('I.15', '106201', 'Piotrków Trybunalski'),
    ('I.15', '100101', 'Bełchatów'),
    ('I.15', '101201', 'Radomsko'),
    ('II.3', '140804', 'Serock'),
    ('II.3', '141206', 'Dobre'),
    ('II.3', '141209', 'Kałuszyn'),
    ('II.3', '141210', 'Latowicz'),
    ('II.3', '141212', 'Mrozy'),
    ('II.3', '141213', 'Siennica'),
    ('II.3', '141705', 'Kołbiel'),
    ('II.3', '141706', 'Osieck'),
    ('II.3', '141707', 'Sobienie-Jeziory'),
    ('II.3', '143405', 'Dąbrówka'),
    ('II.3', '143406', 'Jadów'),
    ('II.3', '143410', 'Strachówka'),
    ('II.3', '143411', 'Tłuszcz'),
    ('II.4', '140503', 'Baranów'),
    ('II.4', '143201', 'Błonie'),
    ('II.4', '141801', 'Góra Kalwaria'),
    ('II.4', '140504', 'Grodzisk Mazowiecki'),
    ('II.4', '140505', 'Jaktorów'),
    ('II.4', '143203', 'Kampinos'),
    ('II.4', '141403', 'Leoncin'),
    ('II.4', '143204', 'Leszno'),
    ('II.4', '141404', 'Nasielsk'),
    ('II.4', '141805', 'Prażmów'),
    ('II.4', '141806', 'Tarczyn'),
    ('II.4', '141406', 'Zakroczym'),
    ('II.4', '140506', 'Żabia Wola')
) AS g(row_ref, gmina, name)
JOIN (VALUES
    ('I.15', 'a', 40, '2022-01-01', '2023-02-15'), ('I.15', 'a', 50, '2023-02-16', '2027-12-31'),
    ('II.3', 'c', 35, '2022-01-01', '2023-02-15'), ('II.3', 'c', 35, '2023-02-16', '2027-12-31'),
    ('II.4', 'c', 25, '2022-01-01', '2023-02-15'), ('II.4', 'c', 25, '2023-02-16', '2027-12-31')
) AS p(row_ref, article, intensity, valid_from, valid_to) USING (row_ref);

-- The maximum intensity of regional aid for a large enterprise in a gmina (6 or 7 digits) on a day: the most specific
-- row wins (a listed gmina, then a subregion, then a region). NULL: no regional aid there, or not a gmina code.
CREATE FUNCTION silver.aid_intensity(unit text, on_date date DEFAULT current_date) RETURNS numeric
LANGUAGE sql STABLE AS $$
    SELECT m.intensity
    FROM silver.aid_map m
    LEFT JOIN silver.area a ON a.code = m.area
    WHERE length(aid_intensity.unit) IN (6, 7)
      AND on_date BETWEEN m.valid_from AND m.valid_to
      AND (m.gmina = left(aid_intensity.unit, 6) OR silver.in_area(m.area, aid_intensity.unit))
    ORDER BY CASE WHEN m.gmina IS NOT NULL THEN 0 WHEN a.kind = 'nuts3' THEN 1 ELSE 2 END
    LIMIT 1
$$;

-- With the SME increase of § 4: +20 points for small (and micro) enterprises, +10 for medium ones. Not for new
-- investments with eligible costs over 50 million euro (the caller knows the project), nor the STEP increase of § 3a.
CREATE FUNCTION silver.aid_intensity(unit text, size text, on_date date DEFAULT current_date) RETURNS numeric
LANGUAGE sql STABLE AS $$
    SELECT silver.aid_intensity(unit, on_date)
           + CASE size WHEN 'micro' THEN 20 WHEN 'small' THEN 20 WHEN 'medium' THEN 10 ELSE 0 END
$$;

-- 5. National smart specialisations (Krajowe Inteligentne Specjalizacje), the list in force from 13 February 2023
--    (gov.pl, Ministerstwo Rozwoju i Technologii, "Krajowe Inteligentne Specjalizacje"; a new list is announced on
--    smart.gov.pl but not published). Regional specialisations (RIS) differ per voivodeship and are not listed here:
--    a company says whether its project fits its voivodeship's RIS.
CREATE TABLE silver.specialisation (
    code       text    PRIMARY KEY,
    scheme     text    NOT NULL CHECK (scheme IN ('KIS')),
    number     integer NOT NULL,
    name       text    NOT NULL,
    valid_from date    NOT NULL,
    UNIQUE (scheme, number)
);

INSERT INTO silver.specialisation (code, scheme, number, name, valid_from)
SELECT 'KIS' || n, 'KIS', n, name, DATE '2023-02-13'
FROM (VALUES
    (1, 'Zdrowe społeczeństwo'),
    (2, 'Nowoczesne rolnictwo, leśnictwo i żywność'),
    (3, 'Zrównoważone (bio)produkty, (bio)procesy i środowisko'),
    (4, 'Zrównoważona energia'),
    (5, 'Inteligentne budownictwo zeroemisyjne'),
    (6, 'Transport przyjazny środowisku'),
    (7, 'Gospodarka o obiegu zamkniętym'),
    (8, 'Zaawansowane materiały i nanotechnologia'),
    (9, 'Elektronika i fotonika'),
    (10, 'Technologie informacyjne, komunikacyjne oraz geoinformacyjne'),
    (11, 'Automatyzacja i robotyka'),
    (12, 'Przemysły kreatywne'),
    (13, 'Technologie morskie')
) AS k(n, name);

-- 6. Places a call names (silver.call_area, from the model) resolved to TERYT units or areas. Only an exact name
--    resolves, and only when one unit fits, within the call's voivodeships when the call states them; anything else
--    stays unresolved (ops.v_unresolved_areas) and only informs. Kinds without a register (fst, lag, osi, zit, rural,
--    other) never resolve.
CREATE FUNCTION silver.area_key(name text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT btrim(regexp_replace(
        lower(regexp_replace(btrim(name), '\s+', ' ', 'g')),
        '^(m\. ?st\.|miasto stołeczne|miasto na prawach powiatu|powiat(u|y|ów)?|gmin(a|y|ie)( miejska| wiejska| miejsko-wiejska)?|miast(o|a)|m\.|podregion(u|y)?|subregion(u|y)?) ',
        ''))
$$;

-- A gmina named "miasto X" is the urban gmina X, "gmina wiejska X" the rural one; a bare "X" that is both stays
-- ambiguous.
-- Joins and aggregates, no correlated subqueries: those made the planner's cost estimate of gold.mart_offer explode
-- and switched on JIT compilation, which took 9 of the refresh's 10 seconds (measured locally).
CREATE VIEW silver.v_call_area_unit AS
WITH call_voivodeship AS (
    SELECT r.call_number, g.teryt
    FROM silver.call_region r
    JOIN silver.region g ON g.code = r.region_code
    WHERE g.teryt IS NOT NULL
    UNION
    SELECT k.call_number, g.teryt
    FROM silver.criterion k
    JOIN silver.region g ON g.code = k.value_text
    WHERE k.code = 'REGION' AND g.teryt IS NOT NULL
),
named AS (
    SELECT a.call_number, a.name, a.kind, silver.area_key(a.name) AS key,
           CASE WHEN lower(btrim(a.name)) ~ '^(miasto|m\.) ' THEN '1'
                WHEN lower(btrim(a.name)) ~ '^gmina wiejska ' THEN '2' END AS rodz,
           array_agg(v.teryt) FILTER (WHERE v.teryt IS NOT NULL) AS voivodeships
    FROM silver.call_area a
    LEFT JOIN call_voivodeship v ON v.call_number = a.call_number
    GROUP BY a.call_number, a.name, a.kind
),
area_units AS (
    SELECT area, array_agg(unit ORDER BY unit) AS units
    FROM silver.area_unit
    GROUP BY area
),
candidate AS (
    SELECT n.call_number, n.name, n.kind, t.code AS unit, NULL::text AS area
    FROM named n
    JOIN silver.v_teryt_unit t ON t.level = 'county' AND lower(t.name) = n.key
    WHERE n.kind = 'county' AND (n.voivodeships IS NULL OR left(t.code, 2) = ANY (n.voivodeships))
    UNION ALL
    SELECT n.call_number, n.name, n.kind, t.gmina, NULL
    FROM named n
    JOIN silver.v_teryt_unit t ON t.level = 'municipality' AND lower(t.name) = n.key
    WHERE n.kind = 'municipality' AND (n.voivodeships IS NULL OR left(t.code, 2) = ANY (n.voivodeships))
      AND (n.rodz IS NULL OR right(t.code, 1) = n.rodz)
    UNION ALL
    SELECT n.call_number, n.name, n.kind, NULL, u.code
    FROM named n
    JOIN silver.nuts_unit u ON u.level = 3 AND lower(u.name) = n.key
    WHERE n.kind = 'subregion'
    UNION ALL
    SELECT n.call_number, n.name, n.kind, NULL, 'EASTERN_POLAND'
    FROM named n
    WHERE n.kind = 'eastern_poland'
),
counted AS (
    SELECT n.call_number, n.name, n.kind, count(c.kind) AS candidates, min(c.unit) AS unit, min(c.area) AS area
    FROM named n
    LEFT JOIN candidate c USING (call_number, name, kind)
    GROUP BY n.call_number, n.name, n.kind
)
SELECT c.call_number, c.name, c.kind, c.candidates,
       CASE WHEN c.candidates = 1 THEN c.unit END AS unit,
       CASE WHEN c.candidates = 1 THEN c.area END AS area,
       -- The TERYT codes the place covers: a unit itself, or the codes of an area. NULL when unresolved.
       CASE WHEN c.candidates <> 1 THEN NULL
            WHEN c.unit IS NOT NULL THEN ARRAY[c.unit]
            ELSE u.units END AS units
FROM counted c
LEFT JOIN area_units u ON u.area = c.area;

CREATE VIEW ops.v_unresolved_areas AS
SELECT call_number, name, kind,
       CASE WHEN kind NOT IN ('county', 'municipality', 'subregion', 'eastern_poland') THEN 'no register'
            WHEN candidates = 0 THEN 'no match'
            ELSE 'ambiguous' END AS reason,
       candidates
FROM silver.v_call_area_unit
WHERE units IS NULL;
