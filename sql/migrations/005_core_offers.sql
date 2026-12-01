-- core.nabor was built for PARP manifests. The other grant sources share it, so the PARP-only
-- assumptions go: the institution is a free name unless the source knows the code.
ALTER TABLE core.nabor ALTER COLUMN instytucja_kod DROP NOT NULL;

ALTER TABLE core.nabor
    ADD COLUMN identyfikator       text,
    ADD COLUMN instytucja_nazwa    text,
    ADD COLUMN region              text,
    ADD COLUMN typ_naboru          text,
    ADD COLUMN status_zrodla       text,
    ADD COLUMN opis                text,
    ADD COLUMN kwota_min           numeric(18,2),
    ADD COLUMN kwota_max           numeric(18,2),
    ADD COLUMN waluta              char(3) NOT NULL DEFAULT 'PLN',
    -- Only a quarter was given (`IV kwartał 2026`); nabor_od and nabor_do are the edges of that quarter
    ADD COLUMN termin_przyblizony  boolean NOT NULL DEFAULT false,
    -- NULL means the source does not say. dla_sme_zrodlo tells whether the value is a source filter,
    -- a column of the source or a guess.
    ADD COLUMN dla_sme             boolean,
    ADD COLUMN dla_sme_zrodlo      text CHECK (dla_sme_zrodlo IN ('filtr_zrodla', 'kolumna', 'heurystyka')),
    -- Canonical link, the key for finding the same call in more than one source
    ADD COLUMN url_kanoniczny      text;

CREATE INDEX ON core.nabor (url_kanoniczny) WHERE url_kanoniczny IS NOT NULL;
CREATE INDEX ON core.nabor (zrodlo);

CREATE TABLE core.przetarg (
    zrodlo                  text        NOT NULL,
    numer_ogloszenia        text        NOT NULL,
    numer_bzp               text,
    tytul                   text        NOT NULL,
    typ_ogloszenia          text,
    rodzaj_zamowienia       text,
    zamawiajacy_nazwa       text,
    zamawiajacy_nip         char(10),
    zamawiajacy_miasto      text,
    zamawiajacy_wojewodztwo text,
    zamawiajacy_kraj        text,
    cpv_kody                text[],
    cpv_glowny              text,
    miejsce_wykonania       text[],
    data_publikacji         timestamptz,
    termin_skladania_ofert  timestamptz,
    url                     text,
    ostatni_run_id          text        NOT NULL,
    ostatnio_widziany       timestamptz NOT NULL,
    _file_id                bigint      NOT NULL REFERENCES ops.files (id),
    _row_hash               text        NOT NULL,
    _updated_at             timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (zrodlo, numer_ogloszenia)
);
CREATE INDEX ON core.przetarg (termin_skladania_ofert);
CREATE INDEX ON core.przetarg USING brin (data_publikacji);
