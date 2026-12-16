-- One current canonical offer. The same call listed by several sources shares offer_id.
-- Status comes from the dates. A missing region, PKD, theme or applicant group stays an empty array.
-- Facts the model read from the call's text (confidence 'llm') only fill gaps: a region, amount, budget,
-- institution or support form any source states wins, and `regions_confidence` / `pkd_confidence` tell the backend
-- when a value came from the model, so its rule can treat it as soft.
-- page_text is the readable text of the call's own page (source call_page), shown on the call's page in the app.
-- activity_profiles: the lines of business a call is for (silver.call_activity), today the model's guess
-- ('inferred'). PKD the model guessed has pkd_confidence 'inferred' and loses to any code stated anywhere.
-- ai_fields: every output field whose value came from the model, as {field: 'llm' | 'inferred'}, so the app can mark
-- it. 'amount' covers amount_min, amount_max and currency; 'groups' is listed when the model added a group.
-- selection_mode (competitive | non_competitive | rolling) and call_code (the official call number) come from the
-- best-ranked listing of the offer that states them: the winning listing often does not.
-- Every choice of a listing ends on call_number: listings of one file tie on source and last_seen_at, and without
-- it the offer's status, dates and source could change from one refresh to the next.
-- beneficiaries: who may apply, as codes of silver.beneficiary_type, from the listing with the most certain list
-- (silver.v_call_beneficiary); beneficiaries_confidence says how it is known ('source_filter': the funds portal lists
-- the call under these types).
-- What a site's reader took from the offer's page (silver.v_page_fact) fills what no listing states: the budget, the
-- selection mode and the call number. It is read from the page's fixed places, not guessed, so it beats the model.
-- From extraction v6 the model also reads the regulamin and the criteria. A model fact quoted from one has confidence
-- 'document' and beats one read elsewhere ('llm'); ai_fields then says 'document' for that field.
-- cost_types: what a project's money may be spent on (silver.cost_type); areas: places narrower than a voivodeship
-- where the project must be, as [{name, kind, units}]: units are the TERYT code prefixes the place covers
-- (silver.v_call_area_unit), null when the name did not resolve; documents: the regulamin and criteria the model
-- read, as [{role, title, url}].
-- pkd_excluded: codes the call rules out, from the listing with the most certain ones (never a guess).
-- A region corrected by hand (silver.v_fact_override) replaces every other: regions_confidence is then 'correction'.
DROP MATERIALIZED VIEW IF EXISTS gold.mart_offer;

CREATE MATERIALIZED VIEW gold.mart_offer AS
WITH ranked AS (
    SELECT n.*,
           silver.source_priority(n.source) AS source_rank,
           ROW_NUMBER() OVER (
               PARTITION BY n.offer_id
               ORDER BY silver.source_priority(n.source), n.last_seen_at DESC, n.call_number
           ) AS winner_rank
    FROM silver.call n
    WHERE n.offer_id IS NOT NULL
),
first_seen AS (
    SELECT n.offer_id, MIN(z.valid_from) AS imported_at
    FROM ranked n
    JOIN silver.call_change z ON z.call_number = n.call_number
    GROUP BY n.offer_id
),
winner AS (
    SELECT * FROM ranked WHERE winner_rank = 1
),
sources AS (
    SELECT offer_id, ARRAY_AGG(DISTINCT source ORDER BY source) AS sources
    FROM ranked
    GROUP BY offer_id
),
stated AS (
    SELECT offer_id,
           (ARRAY_AGG(silver.selection_mode(call_type) ORDER BY source_rank, last_seen_at DESC, call_number)
               FILTER (WHERE silver.selection_mode(call_type) IS NOT NULL))[1] AS selection_mode,
           (ARRAY_AGG(call_code ORDER BY source_rank, last_seen_at DESC, call_number)
               FILTER (WHERE call_code IS NOT NULL))[1] AS call_code
    FROM ranked
    GROUP BY offer_id
),
region_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number
    FROM ranked n
    JOIN silver.call_region r ON r.call_number = n.call_number
    ORDER BY n.offer_id, n.source_rank, n.last_seen_at DESC, n.call_number
),
regions AS (
    SELECT s.offer_id, ARRAY_AGG(DISTINCT r.region_code ORDER BY r.region_code) AS regions
    FROM region_src s
    JOIN silver.call_region r ON r.call_number = s.call_number
    GROUP BY s.offer_id
),
pkd_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number,
           MIN(silver.confidence_rank(p.confidence)) AS tier
    FROM ranked n
    JOIN silver.call_pkd p ON p.call_number = n.call_number AND p.polarity = 'allowed'
    GROUP BY n.offer_id, n.call_number, n.source_rank, n.last_seen_at
    ORDER BY n.offer_id, MIN(silver.confidence_rank(p.confidence)), n.source_rank, n.last_seen_at DESC, n.call_number
),
pkd AS (
    SELECT s.offer_id,
           ARRAY_AGG(DISTINCT p.pkd_code ORDER BY p.pkd_code) AS pkd,
           MIN(p.confidence) AS pkd_confidence
    FROM pkd_src s
    JOIN silver.call_pkd p
      ON p.call_number = s.call_number AND p.polarity = 'allowed' AND silver.confidence_rank(p.confidence) = s.tier
    GROUP BY s.offer_id
),
-- Codes the call rules out, chosen the same way; only stated ones (the model's guesses are always 'allowed')
pkd_excluded_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number,
           MIN(silver.confidence_rank(p.confidence)) AS tier
    FROM ranked n
    JOIN silver.call_pkd p ON p.call_number = n.call_number AND p.polarity = 'excluded'
    GROUP BY n.offer_id, n.call_number, n.source_rank, n.last_seen_at
    ORDER BY n.offer_id, MIN(silver.confidence_rank(p.confidence)), n.source_rank, n.last_seen_at DESC, n.call_number
),
pkd_excluded AS (
    SELECT s.offer_id,
           ARRAY_AGG(DISTINCT p.pkd_code ORDER BY p.pkd_code) AS pkd_excluded,
           MIN(p.confidence) AS pkd_excluded_confidence
    FROM pkd_excluded_src s
    JOIN silver.call_pkd p
      ON p.call_number = s.call_number AND p.polarity = 'excluded' AND silver.confidence_rank(p.confidence) = s.tier
    GROUP BY s.offer_id
),
-- As for PKD: the call with the most certain profiles, then the best source; only that tier counts
activity_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number,
           MIN(silver.confidence_rank(a.confidence)) AS tier
    FROM ranked n
    JOIN silver.call_activity a ON a.call_number = n.call_number
    GROUP BY n.offer_id, n.call_number, n.source_rank, n.last_seen_at
    ORDER BY n.offer_id, MIN(silver.confidence_rank(a.confidence)), n.source_rank, n.last_seen_at DESC, n.call_number
),
activity AS (
    SELECT s.offer_id,
           ARRAY_AGG(DISTINCT a.profile_code ORDER BY a.profile_code) AS activity_profiles,
           MIN(a.confidence) AS activity_confidence
    FROM activity_src s
    JOIN silver.call_activity a
      ON a.call_number = s.call_number AND silver.confidence_rank(a.confidence) = s.tier
    GROUP BY s.offer_id
),
-- As for PKD: the call with the most certain list of applicant types, then the best source; only that tier counts
beneficiary_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number,
           MIN(silver.confidence_rank(b.confidence)) AS tier
    FROM ranked n
    JOIN silver.v_call_beneficiary b ON b.call_number = n.call_number
    GROUP BY n.offer_id, n.call_number, n.source_rank, n.last_seen_at
    ORDER BY n.offer_id, MIN(silver.confidence_rank(b.confidence)), n.source_rank, n.last_seen_at DESC, n.call_number
),
beneficiaries AS (
    SELECT s.offer_id,
           ARRAY_AGG(DISTINCT b.beneficiary ORDER BY b.beneficiary) AS beneficiaries,
           MIN(b.confidence) AS beneficiaries_confidence
    FROM beneficiary_src s
    JOIN silver.v_call_beneficiary b
      ON b.call_number = s.call_number AND silver.confidence_rank(b.confidence) = s.tier
    GROUP BY s.offer_id
),
-- Within the chosen call only the best tier of themes counts: the model's themes replace the regex's
theme_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number,
           MIN(silver.confidence_rank(t.confidence)) AS tier
    FROM ranked n
    JOIN silver.call_theme t ON t.call_number = n.call_number
    GROUP BY n.offer_id, n.call_number, n.source_rank, n.last_seen_at
    ORDER BY n.offer_id, n.source_rank, n.last_seen_at DESC, n.call_number
),
themes AS (
    SELECT s.offer_id, ARRAY_AGG(DISTINCT t.theme_code ORDER BY t.theme_code) AS themes,
           MIN(t.confidence) FILTER (WHERE t.confidence IN ('document', 'llm', 'inferred')) AS themes_confidence
    FROM theme_src s
    JOIN silver.call_theme t ON t.call_number = s.call_number AND silver.confidence_rank(t.confidence) = s.tier
    GROUP BY s.offer_id
),
group_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number
    FROM ranked n
    JOIN silver.call_group g ON g.call_number = n.call_number
    ORDER BY n.offer_id, n.source_rank, n.last_seen_at DESC, n.call_number
),
groups AS (
    SELECT s.offer_id, ARRAY_AGG(DISTINCT g.group_code ORDER BY g.group_code) AS groups
    FROM group_src s
    JOIN silver.call_group g ON g.call_number = s.call_number
    GROUP BY s.offer_id
),
-- The model's facts per offer and code: from a document before the rest, then from the best-ranked call
llm_src AS (
    SELECT DISTINCT ON (n.offer_id, k.code) n.offer_id, k.code, n.call_number, k.confidence
    FROM ranked n
    JOIN silver.criterion k ON k.call_number = n.call_number AND k.confidence IN ('document', 'llm')
    ORDER BY n.offer_id, k.code, silver.confidence_rank(k.confidence), n.source_rank, n.last_seen_at DESC,
             n.call_number
),
llm_fact AS (
    SELECT s.offer_id, k.code, k.operator, k.value_text, k.value_num, k.value_num_to, k.confidence
    FROM llm_src s
    JOIN silver.criterion k ON k.call_number = s.call_number AND k.code = s.code AND k.confidence = s.confidence
),
llm_regions AS (
    SELECT offer_id, ARRAY_AGG(DISTINCT value_text ORDER BY value_text) AS regions, MIN(confidence) AS confidence
    FROM llm_fact
    WHERE code = 'REGION'
    GROUP BY offer_id
),
-- Only the kinds whose rule is soft: a wrong "only for research bodies" from the model must not exclude
llm_groups AS (
    SELECT offer_id, ARRAY_AGG(DISTINCT value_text ORDER BY value_text) AS groups, MIN(confidence) AS confidence
    FROM llm_fact
    WHERE code = 'GROUP' AND value_text IN ('startup', 'consortium')
    GROUP BY offer_id
),
llm_amount AS (
    SELECT offer_id,
           CASE WHEN operator IN ('between', 'gte') THEN value_num END AS amount_min,
           CASE WHEN operator = 'between' THEN value_num_to WHEN operator = 'lte' THEN value_num END AS amount_max,
           value_text AS currency,
           confidence
    FROM llm_fact
    WHERE code = 'AMOUNT'
),
llm_support AS (
    SELECT offer_id, MIN(value_text) AS support_form, MIN(confidence) AS confidence
    FROM llm_fact
    WHERE code = 'SUPPORT_FORM'
    GROUP BY offer_id
),
-- Budget and institution the model read off the text, from a document first, then from the best-ranked call
llm_budget AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, d.budget, d.budget_confidence AS confidence
    FROM ranked n
    JOIN silver.call_llm_detail d ON d.call_number = n.call_number AND d.budget_currency = 'PLN'
    ORDER BY n.offer_id, silver.confidence_rank(d.budget_confidence), n.source_rank, n.last_seen_at DESC,
             n.call_number
),
llm_institution AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, d.institution, d.institution_confidence AS confidence
    FROM ranked n
    JOIN silver.call_llm_detail d ON d.call_number = n.call_number AND d.institution IS NOT NULL
    ORDER BY n.offer_id, silver.confidence_rank(d.institution_confidence), n.source_rank, n.last_seen_at DESC,
             n.call_number
),
-- What a project may spend on, from the call with the surest list
cost_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number, MIN(silver.confidence_rank(t.confidence)) AS tier
    FROM ranked n
    JOIN silver.call_cost_type t ON t.call_number = n.call_number
    GROUP BY n.offer_id, n.call_number, n.source_rank, n.last_seen_at
    ORDER BY n.offer_id, MIN(silver.confidence_rank(t.confidence)), n.source_rank, n.last_seen_at DESC, n.call_number
),
cost_types AS (
    SELECT s.offer_id, ARRAY_AGG(DISTINCT t.cost_type ORDER BY t.cost_type) AS cost_types,
           MIN(t.confidence) AS cost_types_confidence
    FROM cost_src s
    JOIN silver.call_cost_type t ON t.call_number = s.call_number AND silver.confidence_rank(t.confidence) = s.tier
    GROUP BY s.offer_id
),
area_src AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, n.call_number, MIN(silver.confidence_rank(a.confidence)) AS tier
    FROM ranked n
    JOIN silver.call_area a ON a.call_number = n.call_number
    GROUP BY n.offer_id, n.call_number, n.source_rank, n.last_seen_at
    ORDER BY n.offer_id, MIN(silver.confidence_rank(a.confidence)), n.source_rank, n.last_seen_at DESC, n.call_number
),
areas AS (
    SELECT s.offer_id,
           jsonb_agg(jsonb_build_object('name', a.name, 'kind', a.kind, 'units', to_jsonb(u.units))
                     ORDER BY a.kind, a.name) AS areas,
           MIN(a.confidence) AS areas_confidence
    FROM area_src s
    JOIN silver.call_area a ON a.call_number = s.call_number AND silver.confidence_rank(a.confidence) = s.tier
    LEFT JOIN silver.v_call_area_unit u ON u.call_number = a.call_number AND u.name = a.name AND u.kind = a.kind
    GROUP BY s.offer_id
),
-- A region corrected by hand (silver.v_fact_override): set gives the regions, block leaves none
region_fix AS (
    SELECT offer_id,
           ARRAY_AGG(DISTINCT value_text ORDER BY value_text) FILTER (WHERE action = 'set') AS regions
    FROM silver.v_fact_override
    WHERE code = 'REGION'
    GROUP BY offer_id
),
-- The regulamin and criteria of the offer's calls, each address once
documents AS (
    SELECT d.offer_id,
           jsonb_agg(jsonb_build_object('role', d.role, 'title', d.title, 'url', d.url)
                     ORDER BY d.role = 'criteria', d.ordinal, d.url) AS documents
    FROM (
        SELECT DISTINCT ON (n.offer_id, v.url) n.offer_id, v.role, v.title, v.url, v.ordinal
        FROM ranked n
        JOIN silver.v_call_document v ON v.call_number = n.call_number
        ORDER BY n.offer_id, v.url, v.role = 'criteria', v.ordinal
    ) d
    GROUP BY d.offer_id
),
page AS (
    SELECT DISTINCT ON (n.offer_id) n.offer_id, p.url AS page_url, p.text AS page_text,
           p.last_seen_at AS page_fetched_at
    FROM ranked n
    JOIN silver.v_call_page p ON p.call_number = n.call_number
    ORDER BY n.offer_id, n.source_rank, n.last_seen_at DESC, n.call_number
),
page_fact AS (
    SELECT pg.offer_id,
           (max(f.value) FILTER (WHERE f.field = 'budget_pln'))::numeric AS budget_pln,
           max(f.value) FILTER (WHERE f.field = 'selection_mode') AS selection_mode,
           max(f.value) FILTER (WHERE f.field = 'call_code') AS call_code
    FROM page pg
    JOIN silver.v_page_fact f ON f.url = pg.page_url AND f.ordinal = 1
    GROUP BY pg.offer_id
)
SELECT w.offer_id,
       w.source,
       s.sources,
       COALESCE(st.call_code, pf.call_code) AS call_code,
       w.title,
       COALESCE(i.name, w.institution_name, li.institution) AS institution,
       w.program,
       w.measure,
       COALESCE(silver.support_form_code(w.support_form), w.support_form, ls.support_form) AS support_form,
       w.opens_at,
       w.closes_at,
       w.approximate_deadline,
       CASE
           WHEN w.opens_at IS NULL AND w.closes_at IS NULL THEN 'unknown'
           WHEN w.opens_at IS NOT NULL AND now() < w.opens_at THEN 'announced'
           WHEN w.closes_at IS NOT NULL AND now() > w.closes_at THEN 'closed'
           ELSE 'open'
       END AS status,
       COALESCE(st.selection_mode, pf.selection_mode) AS selection_mode,
       COALESCE(w.budget_pln, pf.budget_pln, lb.budget) AS budget_pln,
       CASE WHEN w.amount_min IS NULL AND w.amount_max IS NULL THEN la.amount_min ELSE w.amount_min END AS amount_min,
       CASE WHEN w.amount_min IS NULL AND w.amount_max IS NULL THEN la.amount_max ELSE w.amount_max END AS amount_max,
       CASE WHEN w.amount_min IS NULL AND w.amount_max IS NULL AND la.offer_id IS NOT NULL
            THEN la.currency ELSE w.currency END AS currency,
       w.for_sme,
       w.for_sme_origin AS dla_sme_pewnosc,
       CASE WHEN rf.offer_id IS NOT NULL THEN COALESCE(rf.regions, '{}')
            ELSE COALESCE(rg.regions, lr.regions, '{}') END AS regions,
       CASE WHEN rf.offer_id IS NOT NULL THEN CASE WHEN rf.regions IS NOT NULL THEN 'correction' END
            WHEN rg.regions IS NOT NULL THEN 'rules'
            WHEN lr.regions IS NOT NULL THEN lr.confidence END AS regions_confidence,
       COALESCE(pk.pkd, '{}') AS pkd,
       pk.pkd_confidence,
       COALESCE(px.pkd_excluded, '{}') AS pkd_excluded,
       px.pkd_excluded_confidence,
       COALESCE(ac.activity_profiles, '{}') AS activity_profiles,
       ac.activity_confidence,
       COALESCE(bf.beneficiaries, '{}') AS beneficiaries,
       bf.beneficiaries_confidence,
       COALESCE(ct.cost_types, '{}') AS cost_types,
       ct.cost_types_confidence,
       COALESCE(ar.areas, '[]') AS areas,
       ar.areas_confidence,
       COALESCE(dc.documents, '[]') AS documents,
       COALESCE(tm.themes, '{}') AS themes,
       ARRAY(
           SELECT DISTINCT g FROM unnest(COALESCE(gr.groups, '{}') || COALESCE(lg.groups, '{}')) AS g ORDER BY g
       ) AS groups,
       w.description,
       w.url,
       pg.page_url,
       pg.page_text,
       pg.page_fetched_at,
       w.last_seen_at,
       fs.imported_at,
       w.last_seen_at < now() - interval '30 days' AS stale,
       jsonb_strip_nulls(jsonb_build_object(
           'institution', CASE WHEN i.name IS NULL AND w.institution_name IS NULL AND li.institution IS NOT NULL
                               THEN COALESCE(li.confidence, 'llm') END,
           'support_form', CASE WHEN w.support_form IS NULL AND ls.support_form IS NOT NULL THEN ls.confidence END,
           'budget_pln', CASE WHEN w.budget_pln IS NULL AND pf.budget_pln IS NULL AND lb.budget IS NOT NULL
                              THEN COALESCE(lb.confidence, 'llm') END,
           'amount', CASE WHEN w.amount_min IS NULL AND w.amount_max IS NULL
                               AND COALESCE(la.amount_min, la.amount_max) IS NOT NULL THEN la.confidence END,
           'regions', CASE WHEN rf.offer_id IS NULL AND rg.regions IS NULL AND lr.regions IS NOT NULL
                           THEN lr.confidence END,
           'pkd', CASE WHEN pk.pkd_confidence IN ('document', 'llm', 'inferred') THEN pk.pkd_confidence END,
           'activity_profiles', CASE WHEN ac.activity_confidence IN ('llm', 'inferred') THEN ac.activity_confidence END,
           'beneficiaries', CASE WHEN bf.beneficiaries_confidence IN ('document', 'llm')
                                 THEN bf.beneficiaries_confidence END,
           'cost_types', ct.cost_types_confidence,
           'areas', ar.areas_confidence,
           'themes', tm.themes_confidence,
           'groups', CASE WHEN NOT COALESCE(lg.groups, '{}') <@ COALESCE(gr.groups, '{}') THEN lg.confidence END
       )) AS ai_fields
FROM winner w
JOIN sources s USING (offer_id)
JOIN stated st USING (offer_id)
LEFT JOIN silver.institution i ON i.code = w.institution_code
LEFT JOIN regions rg USING (offer_id)
LEFT JOIN pkd pk USING (offer_id)
LEFT JOIN pkd_excluded px USING (offer_id)
LEFT JOIN activity ac USING (offer_id)
LEFT JOIN beneficiaries bf USING (offer_id)
LEFT JOIN themes tm USING (offer_id)
LEFT JOIN groups gr USING (offer_id)
LEFT JOIN llm_regions lr USING (offer_id)
LEFT JOIN llm_groups lg USING (offer_id)
LEFT JOIN llm_amount la USING (offer_id)
LEFT JOIN llm_support ls USING (offer_id)
LEFT JOIN llm_budget lb USING (offer_id)
LEFT JOIN llm_institution li USING (offer_id)
LEFT JOIN cost_types ct USING (offer_id)
LEFT JOIN areas ar USING (offer_id)
LEFT JOIN documents dc USING (offer_id)
LEFT JOIN region_fix rf USING (offer_id)
LEFT JOIN page pg USING (offer_id)
LEFT JOIN page_fact pf USING (offer_id)
LEFT JOIN first_seen fs USING (offer_id)
WHERE w.closes_at IS NULL OR w.closes_at >= now() - interval '90 days';

CREATE UNIQUE INDEX ON gold.mart_offer (offer_id);
CREATE INDEX ON gold.mart_offer (status, closes_at);
