-- Facts about a call that are not matching criteria, read by the model off the call's text: the budget of the
-- whole call (the pool all projects share) and the institution that runs it. Listings often lack both: the
-- MFiPR portal names no institution, and only the call's own page states the pool. Gold uses them only
-- where the source gives nothing; one row per call, replaced with every new answer (app/extraction/facts.py).

CREATE TABLE silver.call_llm_detail (
    call_number     text PRIMARY KEY REFERENCES silver.call (call_number) ON DELETE CASCADE,
    budget          numeric(18, 2) CHECK (budget > 0),
    budget_currency char(3),
    institution     text CHECK (institution <> ''),
    CHECK ((budget IS NULL) = (budget_currency IS NULL)),
    CHECK (budget IS NOT NULL OR institution IS NOT NULL)
);

-- contracts/portal.yaml used to set the portal itself as the institution. That label is no institution, and
-- a source value beats the model's in gold, so clear what the old contract wrote; the next load of the
-- listing writes NULL anyway.
UPDATE silver.call
SET institution_name = NULL
WHERE source = 'portal' AND institution_name = 'Fundusze Europejskie (portal MFiPR)';
