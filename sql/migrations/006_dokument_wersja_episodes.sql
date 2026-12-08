-- One content hash can be current more than once. The episode is (slot, valid_from),
-- not (slot, sha256): reopening the old row kept its original valid_from and overlapped the later one.
-- The primary key is named after the table it was created on: dokument_wersja_pkey in databases that started
-- before the English names, document_version_pkey in a fresh database (002 creates silver.document_version).
ALTER TABLE silver.document_version DROP CONSTRAINT IF EXISTS dokument_wersja_pkey;
ALTER TABLE silver.document_version DROP CONSTRAINT IF EXISTS document_version_pkey;
ALTER TABLE silver.document_version ADD PRIMARY KEY (call_number, section, title, valid_from);
