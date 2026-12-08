-- A view keeps its old column names after a table column is renamed, so it is recreated below
DROP VIEW core.v_nabor;

ALTER TABLE raw.parp_nabory_manifest RENAME TO parp_calls_manifest;
ALTER TABLE raw.parp_nabory_manifest_default RENAME TO parp_calls_manifest_default;

ALTER TABLE core.instytucja RENAME TO institution;
ALTER TABLE core.institution RENAME COLUMN kod TO code;
ALTER TABLE core.institution RENAME COLUMN nazwa TO name;
ALTER TABLE core.institution RENAME COLUMN nip TO tax_id;

ALTER TABLE core.nabor RENAME TO grant_call;
ALTER TABLE core.grant_call RENAME COLUMN numer_naboru TO call_number;
ALTER TABLE core.grant_call RENAME COLUMN instytucja_kod TO institution_code;
ALTER TABLE core.grant_call RENAME COLUMN zrodlo TO source;
ALTER TABLE core.grant_call RENAME COLUMN id_dokumentacji TO documentation_id;
ALTER TABLE core.grant_call RENAME COLUMN tytul TO title;
ALTER TABLE core.grant_call RENAME COLUMN dzialanie TO measure;
ALTER TABLE core.grant_call RENAME COLUMN nabor_od TO opens_at;
ALTER TABLE core.grant_call RENAME COLUMN nabor_do TO closes_at;
ALTER TABLE core.grant_call RENAME COLUMN budzet_pln TO budget_pln;
ALTER TABLE core.grant_call RENAME COLUMN min_koszty_pln TO min_costs_pln;
ALTER TABLE core.grant_call RENAME COLUMN max_dofinans_pln TO max_funding_pln;
ALTER TABLE core.grant_call RENAME COLUMN intensywnosc_min TO min_intensity;
ALTER TABLE core.grant_call RENAME COLUMN intensywnosc_max TO max_intensity;
ALTER TABLE core.grant_call RENAME COLUMN dla_kogo TO target_groups;
ALTER TABLE core.grant_call RENAME COLUMN obszar TO area;
ALTER TABLE core.grant_call RENAME COLUMN forma_wsparcia TO support_form;
ALTER TABLE core.grant_call RENAME COLUMN ostatni_run_id TO last_run_id;
ALTER TABLE core.grant_call RENAME COLUMN ostatnio_widziany TO last_seen_at;

ALTER TABLE core.dokument RENAME TO document;
ALTER TABLE core.document RENAME COLUMN numer_naboru TO call_number;
ALTER TABLE core.document RENAME COLUMN sekcja TO section;
ALTER TABLE core.document RENAME COLUMN tytul TO title;
ALTER TABLE core.document RENAME COLUMN typ TO type;
ALTER TABLE core.document RENAME COLUMN aktualny_url TO current_url;
ALTER TABLE core.document RENAME COLUMN aktualny_sha256 TO current_sha256;
ALTER TABLE core.document RENAME COLUMN status_pobrania TO download_status;
ALTER TABLE core.document RENAME COLUMN blad TO error;

ALTER TABLE core.dokument_wersja RENAME TO document_version;
ALTER TABLE core.document_version RENAME COLUMN numer_naboru TO call_number;
ALTER TABLE core.document_version RENAME COLUMN sekcja TO section;
ALTER TABLE core.document_version RENAME COLUMN tytul TO title;
ALTER TABLE core.document_version RENAME COLUMN rozmiar_b TO size_bytes;

ALTER TABLE core.komunikat RENAME TO announcement;
ALTER TABLE core.announcement RENAME COLUMN numer_naboru TO call_number;
ALTER TABLE core.announcement RENAME COLUMN data TO published_on;
ALTER TABLE core.announcement RENAME COLUMN tytul TO title;

CREATE VIEW core.v_grant_call AS
SELECT *,
       CASE
           WHEN now() < opens_at THEN 'zapowiedziany'
           WHEN now() > closes_at THEN 'zamkniety'
           WHEN opens_at IS NOT NULL THEN 'otwarty'
       END AS status
FROM core.grant_call;

UPDATE ops.sources SET name = 'parp_calls', contract_path = 'contracts/parp_calls.yaml', raw_table = 'raw.parp_calls_manifest'
WHERE name = 'parp_nabory';
UPDATE ops.files SET source = 'parp_calls' WHERE source = 'parp_nabory';
UPDATE core.grant_call SET source = 'parp_calls' WHERE source = 'parp_nabory';
