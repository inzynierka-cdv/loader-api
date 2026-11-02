CREATE TABLE raw.parp_nabory_manifest (
    _file_id     bigint      NOT NULL REFERENCES ops.files (id),
    _row_num     integer     NOT NULL,
    _ingested_at timestamptz NOT NULL DEFAULT now(),
    payload      jsonb       NOT NULL,
    PRIMARY KEY (_ingested_at, _file_id, _row_num)
) PARTITION BY RANGE (_ingested_at);
CREATE TABLE raw.parp_nabory_manifest_default PARTITION OF raw.parp_nabory_manifest DEFAULT;

CREATE TABLE core.instytucja (
    kod   text PRIMARY KEY,
    nazwa text NOT NULL,
    nip   text
);
INSERT INTO core.instytucja (kod, nazwa) VALUES ('PARP', 'Polska Agencja Rozwoju Przedsiębiorczości');

CREATE TABLE core.nabor (
    numer_naboru      text PRIMARY KEY,
    instytucja_kod    text NOT NULL REFERENCES core.instytucja,
    zrodlo            text NOT NULL,
    slug              text,
    id_dokumentacji   integer,
    url               text NOT NULL,
    tytul             text NOT NULL,
    program           text,
    dzialanie         text,
    nabor_od          timestamptz,
    nabor_do          timestamptz,
    budzet_pln        numeric(16,2),
    min_koszty_pln    numeric(16,2),
    max_dofinans_pln  numeric(16,2),
    intensywnosc_min  numeric(5,2),
    intensywnosc_max  numeric(5,2),
    dla_kogo          text[],
    obszar            text,
    forma_wsparcia    text,
    ostatni_run_id    text NOT NULL,
    ostatnio_widziany timestamptz NOT NULL,
    html_gcs_path     text,
    _file_id          bigint NOT NULL REFERENCES ops.files (id),
    _row_hash         text NOT NULL,
    _updated_at       timestamptz NOT NULL DEFAULT now(),
    CHECK (nabor_do >= nabor_od)
);

CREATE VIEW core.v_nabor AS
SELECT *,
       CASE
           WHEN now() < nabor_od THEN 'zapowiedziany'
           WHEN now() > nabor_do THEN 'zamkniety'
           WHEN nabor_od IS NOT NULL THEN 'otwarty'
       END AS status
FROM core.nabor;

CREATE TABLE core.dokument (
    numer_naboru    text NOT NULL REFERENCES core.nabor,
    sekcja          text NOT NULL,
    tytul           text NOT NULL,
    typ             text,
    aktualny_url    text NOT NULL,
    aktualny_sha256 char(64),
    status_pobrania text NOT NULL,
    blad            text,
    is_active       boolean NOT NULL DEFAULT true,
    first_seen_at   timestamptz NOT NULL,
    last_seen_at    timestamptz NOT NULL,
    _row_hash       text NOT NULL,
    PRIMARY KEY (numer_naboru, sekcja, tytul)
);

CREATE TABLE core.dokument_wersja (
    numer_naboru text NOT NULL,
    sekcja       text NOT NULL,
    tytul        text NOT NULL,
    sha256       char(64) NOT NULL,
    url          text NOT NULL,
    content_type text,
    rozmiar_b    bigint,
    gcs_path     text NOT NULL,
    valid_from   timestamptz NOT NULL,
    valid_to     timestamptz,
    PRIMARY KEY (numer_naboru, sekcja, tytul, sha256),
    FOREIGN KEY (numer_naboru, sekcja, tytul) REFERENCES core.dokument
);
CREATE UNIQUE INDEX ON core.dokument_wersja (numer_naboru, sekcja, tytul) WHERE valid_to IS NULL;

CREATE TABLE core.komunikat (
    numer_naboru  text NOT NULL REFERENCES core.nabor,
    url           text NOT NULL,
    data          date,
    tytul         text NOT NULL,
    first_seen_at timestamptz NOT NULL,
    PRIMARY KEY (numer_naboru, url)
);
