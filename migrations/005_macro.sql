-- 005_macro.sql
-- Dane makroekonomiczne z FRED: raw (odpowiedzi API) + silver (wymiar serii i obserwacje).

-------------------------------------------------------------------------------
-- RAW: jeden wiersz = jedna odpowiedź API dla jednej serii
-------------------------------------------------------------------------------
CREATE TABLE raw.fred_observations (
    id              bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,         -- kolejny numer wiersza
    ingested_at     timestamptz NOT NULL DEFAULT now(),                            -- kiedy zapisano odpowiedź
    run_id          uuid        NOT NULL REFERENCES meta.pipeline_runs (run_id),   -- które uruchomienie pobrało dane
    endpoint        text        NOT NULL,                                          -- np. '/series/observations'
    series_id       text        NOT NULL,                                          -- identyfikator serii FRED, np. 'DGS10'
    request_params  jsonb       NOT NULL,                                          -- parametry zapytania BEZ klucza API
    record_count    integer     NOT NULL CHECK (record_count >= 0),                -- liczba obserwacji w odpowiedzi
    payload         jsonb       NOT NULL                                           -- cała odpowiedź API
);
-- Zwykła tabela (nie hypertabela): kilka odpowiedzi dziennie, partycjonowanie nic by nie dało

CREATE INDEX fred_observations_ingested_idx ON raw.fred_observations (ingested_at);  -- transformacja szuka po czasie zapisu

-------------------------------------------------------------------------------
-- SILVER: wymiar serii (opis każdej serii, synchronizowany z settings.toml)
-------------------------------------------------------------------------------
CREATE TABLE silver.macro_series (
    series_id             text        PRIMARY KEY,                                 -- identyfikator FRED
    name                  text        NOT NULL,                                    -- pełna nazwa serii
    frequency             text        NOT NULL,                                    -- częstotliwość obserwacji
    units                 text        NOT NULL,                                    -- jednostka, np. 'percent', 'index'
    publication_lag_days  integer     NOT NULL CHECK (publication_lag_days >= 0),  -- po ilu dniach od daty obserwacji wartość jest znana
    max_staleness_days    integer     NOT NULL CHECK (max_staleness_days > 0),     -- po ilu dniach bez nowej obserwacji dane uznajemy za nieaktualne
    updated_at            timestamptz NOT NULL DEFAULT now(),                      -- kiedy opis ostatnio zsynchronizowano
    CONSTRAINT macro_series_frequency_chk CHECK (frequency IN ('daily', 'weekly', 'monthly'))
);

-------------------------------------------------------------------------------
-- SILVER: obserwacje
-------------------------------------------------------------------------------
CREATE TABLE silver.macro_observations (
    series_id      text        NOT NULL REFERENCES silver.macro_series (series_id), -- która seria
    obs_date       date        NOT NULL,                                           -- data, KTÓREJ dotyczy obserwacja (nie data publikacji!)
    value          numeric     NOT NULL,                                           -- wartość (braki FRED oznaczone '.' nie trafiają do silver)
    first_seen_at  timestamptz NOT NULL,                                           -- kiedy system PIERWSZY RAZ zobaczył tę obserwację
    source_run_id  uuid        NOT NULL REFERENCES meta.pipeline_runs (run_id),    -- lineage
    updated_at     timestamptz NOT NULL DEFAULT now(),                             -- ostatnia zmiana wartości (rewizja)
    PRIMARY KEY (series_id, obs_date)                                              -- jedna wartość na serię i dzień
);

COMMENT ON TABLE  silver.macro_observations IS 'Obserwacje makro z FRED; obs_date to data obserwacji, nie publikacji';
COMMENT ON COLUMN silver.macro_observations.first_seen_at IS
    'Moment pierwszego pobrania - podstawa do decyzji na żywo bez look-ahead bias';
COMMENT ON COLUMN silver.macro_series.publication_lag_days IS
    'Opóźnienie publikacji używane w backteście: obserwacja dostępna od obs_date + lag';