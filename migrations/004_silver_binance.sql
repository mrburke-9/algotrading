-- 004_silver_binance.sql
-- Warstwa silver: dane z raw rozpakowane do kolumn, z właściwymi typami, w UTC,
-- zdeduplikowane po kluczu naturalnym (ponowny zapis tego samego rekordu = aktualizacja, nie duplikat).
-- Reguły dziedzinowe (np. high >= low) NIE są tu ograniczeniami CHECK, tylko testami jakości:
-- dzięki temu błędne dane z API zostaną wykryte i zaraportowane, zamiast przerwać zapis bez śladu.

-------------------------------------------------------------------------------
-- 1. Świece
-------------------------------------------------------------------------------
CREATE TABLE silver.klines (
    symbol                  text           NOT NULL,   -- np. 'BTCUSDT'
    interval                text           NOT NULL,   -- np. '1m'
    open_time               timestamptz    NOT NULL,   -- początek świecy - IDENTYFIKATOR świecy w całym systemie
    close_time              timestamptz    NOT NULL,   -- koniec świecy wg Binance (open_time + interwał - 1 ms)
    open                    numeric(20, 8) NOT NULL,   -- cena otwarcia; numeric = dokładny zapis dziesiętny, bez błędów zaokrągleń float
    high                    numeric(20, 8) NOT NULL,   -- najwyższa cena
    low                     numeric(20, 8) NOT NULL,   -- najniższa cena
    close                   numeric(20, 8) NOT NULL,   -- cena zamknięcia
    volume                  numeric(28, 8) NOT NULL,   -- wolumen w walucie bazowej (np. BTC)
    quote_volume            numeric(28, 8) NOT NULL,   -- wolumen w walucie kwotowanej (USDT)
    trade_count             integer        NOT NULL,   -- liczba transakcji w świecy
    taker_buy_base_volume   numeric(28, 8) NOT NULL,   -- wolumen kupna inicjowanego agresywnie (taker), w walucie bazowej
    taker_buy_quote_volume  numeric(28, 8) NOT NULL,   -- jw., w USDT - podstawa do liczenia presji kupna/sprzedaży
    source_run_id           uuid           NOT NULL REFERENCES meta.pipeline_runs (run_id),  -- które uruchomienie ostatnio zapisało wiersz (lineage)
    updated_at              timestamptz    NOT NULL DEFAULT now(),  -- kiedy wiersz ostatnio zapisano
    PRIMARY KEY (symbol, interval, open_time)          -- klucz naturalny: jedna świeca na symbol, interwał i moment otwarcia
);

SELECT create_hypertable('silver.klines', by_range('open_time', INTERVAL '7 days'));  -- hypertabela po czasie rynkowym (nie czasie pobrania)

-------------------------------------------------------------------------------
-- 2. Funding
-------------------------------------------------------------------------------
CREATE TABLE silver.funding_rates (
    symbol          text           NOT NULL,   -- symbol kontraktu
    funding_time    timestamptz    NOT NULL,   -- moment naliczenia fundingu
    funding_rate    numeric(12, 8) NOT NULL,   -- stawka za okres, np. 0.0001 = 0,01%; dodatnia = longi płacą shortom
    mark_price      numeric(20, 8),            -- cena mark w chwili naliczenia (Binance nie zawsze ją zwraca, więc może być NULL)
    source_run_id   uuid           NOT NULL REFERENCES meta.pipeline_runs (run_id),  -- lineage
    updated_at      timestamptz    NOT NULL DEFAULT now(),  -- kiedy wiersz ostatnio zapisano
    PRIMARY KEY (symbol, funding_time)         -- jedno naliczenie na symbol i moment
);
-- Zwykła tabela (nie hypertabela): kilka rekordów dziennie na symbol, partycjonowanie nic by nie dało

-------------------------------------------------------------------------------
-- 3. Open interest
-------------------------------------------------------------------------------
CREATE TABLE silver.open_interest (
    symbol              text           NOT NULL,   -- symbol kontraktu
    period              text           NOT NULL,   -- okres agregacji, np. '5m'
    ts                  timestamptz    NOT NULL,   -- znacznik czasu pomiaru
    open_interest       numeric(28, 8) NOT NULL,   -- otwarte pozycje w walucie bazowej (np. liczba BTC)
    open_interest_value numeric(28, 8) NOT NULL,   -- wartość otwartych pozycji w USDT
    source_run_id       uuid           NOT NULL REFERENCES meta.pipeline_runs (run_id),  -- lineage
    updated_at          timestamptz    NOT NULL DEFAULT now(),  -- kiedy wiersz ostatnio zapisano
    PRIMARY KEY (symbol, period, ts)               -- jeden pomiar na symbol, okres i moment
);

SELECT create_hypertable('silver.open_interest', by_range('ts', INTERVAL '30 days'));  -- hypertabela po czasie pomiaru

COMMENT ON TABLE  silver.klines              IS 'Świece OHLCV z Binance Futures; klucz: (symbol, interval, open_time)';
COMMENT ON COLUMN silver.klines.open_time    IS 'Świeca identyfikowana czasem OTWARCIA; dostępna do decyzji dopiero po close_time';
COMMENT ON TABLE  silver.funding_rates       IS 'Historia stawek fundingu; klucz: (symbol, funding_time)';
COMMENT ON TABLE  silver.open_interest       IS 'Historia open interest; klucz: (symbol, period, ts)';