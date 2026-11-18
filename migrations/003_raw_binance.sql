-- 003_raw_binance.sql
-- Warstwa raw dla danych REST z Binance Futures (USDT-M).
-- Zasada: jeden wiersz = jedna udana odpowiedź API, zapisana bez żadnych zmian.
-- Tabele są append-only: niczego nie poprawiamy ani nie usuwamy ręcznie.

-------------------------------------------------------------------------------
-- 1. Świece (klines)
-------------------------------------------------------------------------------
CREATE TABLE raw.binance_klines (
    id              bigint      GENERATED ALWAYS AS IDENTITY,          -- kolejny numer wiersza nadawany przez bazę
    ingested_at     timestamptz NOT NULL DEFAULT now(),                -- kiedy odpowiedź została zapisana (oś czasu hypertabeli)
    run_id          uuid        NOT NULL REFERENCES meta.pipeline_runs (run_id),  -- które uruchomienie potoku pobrało dane
    endpoint        text        NOT NULL,                              -- ścieżka API, np. '/fapi/v1/klines'
    symbol          text        NOT NULL,                              -- np. 'BTCUSDT'
    interval        text        NOT NULL,                              -- np. '1m'
    request_params  jsonb       NOT NULL,                              -- pełne parametry zapytania (startTime, endTime, limit)
    record_count    integer     NOT NULL CHECK (record_count >= 0),    -- ile świec było w odpowiedzi
    payload         jsonb       NOT NULL,                              -- cała odpowiedź API w niezmienionej postaci
    PRIMARY KEY (id, ingested_at)                                      -- hypertabela wymaga, by klucz zawierał kolumnę czasu
);

-- Zamiana w hypertabelę: dane dzielone na kawałki (chunks) po 7 dni według ingested_at
SELECT create_hypertable('raw.binance_klines', by_range('ingested_at', INTERVAL '7 days'));

-- Indeks do szybkiego wyszukiwania odpowiedzi dla danego symbolu i interwału
CREATE INDEX binance_klines_symbol_idx ON raw.binance_klines (symbol, interval, ingested_at DESC);

-------------------------------------------------------------------------------
-- 2. Historia fundingu
-------------------------------------------------------------------------------
CREATE TABLE raw.binance_funding (
    id              bigint      GENERATED ALWAYS AS IDENTITY,          -- kolejny numer wiersza
    ingested_at     timestamptz NOT NULL DEFAULT now(),                -- kiedy zapisano odpowiedź
    run_id          uuid        NOT NULL REFERENCES meta.pipeline_runs (run_id),  -- powiązanie z uruchomieniem
    endpoint        text        NOT NULL,                              -- np. '/fapi/v1/fundingRate'
    symbol          text        NOT NULL,                              -- symbol kontraktu
    request_params  jsonb       NOT NULL,                              -- parametry zapytania
    record_count    integer     NOT NULL CHECK (record_count >= 0),    -- liczba rekordów w odpowiedzi
    payload         jsonb       NOT NULL,                              -- cała odpowiedź API
    PRIMARY KEY (id, ingested_at)                                      -- klucz z kolumną czasu
);

SELECT create_hypertable('raw.binance_funding', by_range('ingested_at', INTERVAL '30 days'));  -- funding to mało danych, więc dłuższe kawałki
CREATE INDEX binance_funding_symbol_idx ON raw.binance_funding (symbol, ingested_at DESC);       -- wyszukiwanie po symbolu

-------------------------------------------------------------------------------
-- 3. Historia open interest
-------------------------------------------------------------------------------
CREATE TABLE raw.binance_open_interest (
    id              bigint      GENERATED ALWAYS AS IDENTITY,          -- kolejny numer wiersza
    ingested_at     timestamptz NOT NULL DEFAULT now(),                -- kiedy zapisano odpowiedź
    run_id          uuid        NOT NULL REFERENCES meta.pipeline_runs (run_id),  -- powiązanie z uruchomieniem
    endpoint        text        NOT NULL,                              -- np. '/futures/data/openInterestHist'
    symbol          text        NOT NULL,                              -- symbol kontraktu
    period          text        NOT NULL,                              -- okres agregacji OI, np. '5m'
    request_params  jsonb       NOT NULL,                              -- parametry zapytania
    record_count    integer     NOT NULL CHECK (record_count >= 0),    -- liczba rekordów w odpowiedzi
    payload         jsonb       NOT NULL,                              -- cała odpowiedź API
    PRIMARY KEY (id, ingested_at)                                      -- klucz z kolumną czasu
);

SELECT create_hypertable('raw.binance_open_interest', by_range('ingested_at', INTERVAL '7 days'));  -- kawałki po 7 dni
CREATE INDEX binance_oi_symbol_idx ON raw.binance_open_interest (symbol, period, ingested_at DESC);   -- wyszukiwanie po symbolu i okresie

-------------------------------------------------------------------------------
-- Kompresja: odpowiedzi starsze niż 7 dni są kompresowane (JSONB dobrze się kompresuje)
-------------------------------------------------------------------------------
ALTER TABLE raw.binance_klines        SET (timescaledb.compress, timescaledb.compress_segmentby = 'symbol');  -- kompresja grupowana po symbolu
ALTER TABLE raw.binance_funding       SET (timescaledb.compress, timescaledb.compress_segmentby = 'symbol');  -- jw.
ALTER TABLE raw.binance_open_interest SET (timescaledb.compress, timescaledb.compress_segmentby = 'symbol');  -- jw.

SELECT add_compression_policy('raw.binance_klines',        INTERVAL '7 days');  -- automatyczna kompresja kawałków starszych niż 7 dni
SELECT add_compression_policy('raw.binance_funding',       INTERVAL '7 days');  -- jw.
SELECT add_compression_policy('raw.binance_open_interest', INTERVAL '7 days');  -- jw.

COMMENT ON TABLE raw.binance_klines        IS 'Surowe odpowiedzi /fapi/v1/klines; jeden wiersz = jedna odpowiedź API';
COMMENT ON TABLE raw.binance_funding       IS 'Surowe odpowiedzi /fapi/v1/fundingRate; jeden wiersz = jedna odpowiedź API';
COMMENT ON TABLE raw.binance_open_interest IS 'Surowe odpowiedzi /futures/data/openInterestHist; jeden wiersz = jedna odpowiedź API';