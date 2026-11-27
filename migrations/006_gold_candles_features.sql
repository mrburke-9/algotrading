-- 006_gold_candles_features.sql
-- Warstwa gold: świece wyższych interwałów (continuous aggregates) i tabela cech technicznych.

-------------------------------------------------------------------------------
-- Świece 15m / 1h / 4h / 1d liczone przez TimescaleDB ze świec 1m.
-- WITH NO DATA: widok powstaje pusty, wypełnia go zadanie build_features
-- (odświeżanie wywołujemy jawnie w potoku, a nie w tle - wiemy wtedy, że cechy liczą się na aktualnych świecach).
-------------------------------------------------------------------------------
CREATE MATERIALIZED VIEW gold.candles_15m
WITH (timescaledb.continuous) AS                                 -- widok materializowany, odświeżany przyrostowo
SELECT
    symbol,                                                       -- symbol
    time_bucket(INTERVAL '15 minutes', open_time) AS bucket,      -- początek 15-minutowego przedziału
    first(open, open_time)                       AS open,         -- otwarcie = otwarcie pierwszej świecy 1m w przedziale
    max(high)                                    AS high,         -- maksimum z całego przedziału
    min(low)                                     AS low,          -- minimum z całego przedziału
    last(close, open_time)                       AS close,        -- zamknięcie = zamknięcie ostatniej świecy 1m
    sum(volume)                                  AS volume,       -- suma wolumenu
    sum(quote_volume)                            AS quote_volume, -- suma wolumenu w USDT
    sum(trade_count)                             AS trade_count,  -- suma transakcji
    sum(taker_buy_base_volume)                   AS taker_buy_base_volume,   -- suma kupna takerów
    sum(taker_buy_quote_volume)                  AS taker_buy_quote_volume,  -- jw. w USDT
    count(*)                                     AS candle_count  -- ile świec 1m złożyło się na przedział (kontrola kompletności)
FROM silver.klines
WHERE interval = '1m'                                             -- źródłem są wyłącznie świece minutowe
GROUP BY symbol, bucket
WITH NO DATA;

CREATE MATERIALIZED VIEW gold.candles_1h
WITH (timescaledb.continuous) AS
SELECT symbol, time_bucket(INTERVAL '1 hour', open_time) AS bucket,
       first(open, open_time) AS open, max(high) AS high, min(low) AS low, last(close, open_time) AS close,
       sum(volume) AS volume, sum(quote_volume) AS quote_volume, sum(trade_count) AS trade_count,
       sum(taker_buy_base_volume) AS taker_buy_base_volume, sum(taker_buy_quote_volume) AS taker_buy_quote_volume,
       count(*) AS candle_count
FROM silver.klines WHERE interval = '1m'
GROUP BY symbol, bucket
WITH NO DATA;                                                     -- ta sama definicja, przedział 1 godzina

CREATE MATERIALIZED VIEW gold.candles_4h
WITH (timescaledb.continuous) AS
SELECT symbol, time_bucket(INTERVAL '4 hours', open_time) AS bucket,
       first(open, open_time) AS open, max(high) AS high, min(low) AS low, last(close, open_time) AS close,
       sum(volume) AS volume, sum(quote_volume) AS quote_volume, sum(trade_count) AS trade_count,
       sum(taker_buy_base_volume) AS taker_buy_base_volume, sum(taker_buy_quote_volume) AS taker_buy_quote_volume,
       count(*) AS candle_count
FROM silver.klines WHERE interval = '1m'
GROUP BY symbol, bucket
WITH NO DATA;                                                     -- przedziały 00, 04, 08... UTC

CREATE MATERIALIZED VIEW gold.candles_1d
WITH (timescaledb.continuous) AS
SELECT symbol, time_bucket(INTERVAL '1 day', open_time) AS bucket,
       first(open, open_time) AS open, max(high) AS high, min(low) AS low, last(close, open_time) AS close,
       sum(volume) AS volume, sum(quote_volume) AS quote_volume, sum(trade_count) AS trade_count,
       sum(taker_buy_base_volume) AS taker_buy_base_volume, sum(taker_buy_quote_volume) AS taker_buy_quote_volume,
       count(*) AS candle_count
FROM silver.klines WHERE interval = '1m'
GROUP BY symbol, bucket
WITH NO DATA;                                                     -- doba liczona od północy UTC

-------------------------------------------------------------------------------
-- Cechy techniczne: jeden wiersz = jedna świeca danego interwału
-------------------------------------------------------------------------------
CREATE TABLE gold.features (
    symbol           text             NOT NULL,   -- symbol
    timeframe        text             NOT NULL,   -- interwał: 15m, 1h, 4h, 1d
    bucket           timestamptz      NOT NULL,   -- początek świecy; cechy dostępne dopiero po jej zamknięciu
    close            double precision NOT NULL,   -- cena zamknięcia (dla wygody, żeby nie łączyć z widokiem)
    ema_20           double precision,            -- średnia wykładnicza 20 świec
    ema_50           double precision,            -- średnia wykładnicza 50 świec
    ema_200          double precision,            -- średnia wykładnicza 200 świec
    ema_50_slope     double precision,            -- zmiana EMA 50 w ciągu 5 świec (kierunek trendu)
    dist_ema_200     double precision,            -- odległość ceny od EMA 200 (np. 0.05 = 5 procent powyżej)
    rsi_14           double precision,            -- RSI 14 (0-100)
    ret_1            double precision,            -- logarytmiczny zwrot z 1 świecy
    ret_4            double precision,            -- jw. z 4 świec
    ret_24           double precision,            -- jw. z 24 świec
    atr_14           double precision,            -- średni rzeczywisty zakres (ATR 14), w jednostkach ceny
    atr_pct          double precision,            -- ATR jako ułamek ceny
    realized_vol     double precision,            -- zmienność zrealizowana: odchylenie zwrotów z 24 świec
    vol_pctile       double precision,            -- percentyl zmienności na tle ostatnich 90 dni (0-1)
    taker_buy_ratio  double precision,            -- udział kupna takerów w wolumenie (powyżej 0.5 = przewaga kupujących)
    source_run_id    uuid             NOT NULL REFERENCES meta.pipeline_runs (run_id),  -- lineage
    computed_at      timestamptz      NOT NULL DEFAULT now(),                          -- kiedy policzono
    PRIMARY KEY (symbol, timeframe, bucket),
    CONSTRAINT features_timeframe_chk CHECK (timeframe IN ('15m', '1h', '4h', '1d'))
);

SELECT create_hypertable('gold.features', by_range('bucket', INTERVAL '90 days'));  -- hypertabela po czasie świecy

COMMENT ON TABLE  gold.features        IS 'Cechy techniczne świec 15m/1h/4h/1d; double precision - cechy to wielkości analityczne, nie kwoty';
COMMENT ON COLUMN gold.features.bucket IS 'Początek świecy; wiersz wolno użyć do decyzji dopiero po bucket + długość interwału';