-- v6 requested every field. v7 records the exact question, including fields answered with null.
ALTER TABLE silver.call_extraction
    ADD COLUMN requested_fields text[],
    ADD COLUMN source_hash text,
    ADD COLUMN applied_at timestamptz;

-- Reusing an old answer after a source reverts must also restore its facts.
UPDATE silver.call_extraction SET applied_at = created_at WHERE status = 'SUCCESS';
CREATE INDEX call_extraction_cache ON silver.call_extraction (model, prompt_version, text_hash)
    WHERE status = 'SUCCESS';
