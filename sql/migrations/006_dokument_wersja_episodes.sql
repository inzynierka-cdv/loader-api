-- One content hash can be current more than once. The episode is (slot, valid_from),
-- not (slot, sha256): reopening the old row kept its original valid_from and overlapped the later one.
ALTER TABLE silver.document_version DROP CONSTRAINT dokument_wersja_pkey;
ALTER TABLE silver.document_version ADD PRIMARY KEY (call_number, section, title, valid_from);
