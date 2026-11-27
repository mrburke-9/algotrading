-- 007_gold_derivatives_macro_regime.sql
-- Warstwa gold: cechy rynku pochodnych (1h), cechy makro (dziennie), reżim rynku (4h, 1d).

-------------------------------------------------------------------------------
-- Cechy rynku pochodnych na siatce świec 1h
-------------------------------------------------------------------------------
CREATE TABLE gold.derivatives_features (
    symbol              text             NOT NULL,   -- symbol
    bucket              timestamptz      NOT NULL,   -- początek świecy 1h; wartości "na koniec" świecy (bucket + 1h)
    funding_rate        double precision,            -- ostatnie znane naliczenie fundingu
    funding_7d_avg      double precision,            -- średnia naliczeń z 7 dni
    funding_pctile_90d  double precision,            -- percentyl bieżącego fundingu na tle 90 dni (0-1)
    oi_value            double precision,            -- wartość otwartych pozycji w USDT
    oi_change_1h        double precision,            -- względna zmiana OI w ciągu 1h
    oi_change_24h       double precision,            -- względna zmiana OI w ciągu 24h
    price_ret_24h       double precision,            -- logarytmiczny zwrot ceny z 24h (do zestawienia ze zmianą OI)
    source_run_id       uuid             NOT NULL REFERENCES meta.pipeline_runs (run_id),  -- lineage
    computed_at         timestamptz      NOT NULL DEFAULT now(),                          -- kiedy policzono
    PRIMARY KEY (symbol, bucket)
);
SELECT create_hypertable('gold.derivatives_features', by_range('bucket', INTERVAL '90 days'));  -- hypertabela po czasie świecy

-------------------------------------------------------------------------------
-- Cechy makro: jeden wiersz = jeden dzień kalendarzowy
-------------------------------------------------------------------------------
CREATE TABLE gold.macro_features (
    as_of_date      date             PRIMARY KEY,   -- dzień, w którym wartości były już opublikowane
    fed_funds       double precision,               -- efektywna stopa Fed (procent)
    yield_2y        double precision,               -- rentowność 2-letnich obligacji USA
    yield_10y       double precision,               -- rentowność 10-letnich obligacji USA
    curve_10y_2y    double precision,               -- nachylenie krzywej: 10Y - 2Y (ujemne = odwrócona krzywa)
    dxy             double precision,               -- szeroki indeks dolara
    dxy_chg_20d     double precision,               -- zmiana indeksu dolara z 20 obserwacji
    vix             double precision,               -- indeks VIX
    vix_pctile_1y   double precision,               -- percentyl VIX na tle ostatnich 252 sesji (0-1)
    nasdaq_ret_20d  double precision,               -- logarytmiczny zwrot Nasdaqa z 20 sesji
    m2_yoy          double precision,               -- roczna dynamika podaży pieniądza M2
    source_run_id   uuid             NOT NULL REFERENCES meta.pipeline_runs (run_id),  -- lineage
    computed_at     timestamptz      NOT NULL DEFAULT now()                            -- kiedy policzono
);

COMMENT ON COLUMN gold.macro_features.as_of_date IS
    'Dzień publikacji wg publication_lag_days; do decyzji w dniu D używaj wierszy z as_of_date < D';

-------------------------------------------------------------------------------
-- Reżim rynku: klasyfikacja regułowa świec 4h i 1d
-------------------------------------------------------------------------------
CREATE TABLE gold.market_regime (
    symbol         text             NOT NULL,   -- symbol
    timeframe      text             NOT NULL,   -- interwał: 4h albo 1d
    bucket         timestamptz      NOT NULL,   -- początek świecy
    trend          text             NOT NULL,   -- up / down / range
    volatility     text             NOT NULL,   -- low / normal / high
    regime         text             NOT NULL,   -- połączona etykieta, np. 'up/normal'
    dist_ema_200   double precision NOT NULL,   -- wejście klasyfikacji: odległość od EMA 200
    ema_50_slope   double precision NOT NULL,   -- wejście klasyfikacji: nachylenie EMA 50
    vol_pctile     double precision NOT NULL,   -- wejście klasyfikacji: percentyl zmienności
    source_run_id  uuid             NOT NULL REFERENCES meta.pipeline_runs (run_id),  -- lineage
    computed_at    timestamptz      NOT NULL DEFAULT now(),                          -- kiedy policzono
    PRIMARY KEY (symbol, timeframe, bucket),
    CONSTRAINT market_regime_timeframe_chk  CHECK (timeframe IN ('4h', '1d')),
    CONSTRAINT market_regime_trend_chk      CHECK (trend IN ('up', 'down', 'range')),
    CONSTRAINT market_regime_volatility_chk CHECK (volatility IN ('low', 'normal', 'high'))
);

COMMENT ON TABLE gold.market_regime IS
    'Reżim rynku; wejścia klasyfikacji zapisane obok etykiety, żeby każdą decyzję dało się odtworzyć';