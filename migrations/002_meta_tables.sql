-------------------------------------------------------------------------------
-- 1. Log uruchomień: jeden wiersz = jedno uruchomienie zadania
-------------------------------------------------------------------------------
CREATE TABLE meta.pipeline_runs (
    run_id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    job_name       text        NOT NULL,                       -- np. 'backfill_klines', 'macro_daily'
    status         text        NOT NULL DEFAULT 'running',
    started_at     timestamptz NOT NULL DEFAULT now(),
    finished_at    timestamptz,                                -- NULL, dopóki trwa
    params         jsonb       NOT NULL DEFAULT '{}'::jsonb,   -- symbole, zakres dat, flagi
    git_commit     text,                                       -- wersja kodu (powtarzalność)
    api_requests   integer     NOT NULL DEFAULT 0 CHECK (api_requests >= 0),
    retries        integer     NOT NULL DEFAULT 0 CHECK (retries      >= 0),
    rows_fetched   bigint      NOT NULL DEFAULT 0 CHECK (rows_fetched >= 0),
    rows_written   bigint      NOT NULL DEFAULT 0 CHECK (rows_written >= 0),
    error_message  text,

    CONSTRAINT pipeline_runs_status_chk
        CHECK (status IN ('running', 'success', 'failed', 'aborted')),
    -- przebieg trwający nie ma końca; zakończony musi go mieć
    CONSTRAINT pipeline_runs_finished_chk
        CHECK ((status = 'running') = (finished_at IS NULL)),
    CONSTRAINT pipeline_runs_order_chk
        CHECK (finished_at IS NULL OR finished_at >= started_at),
    -- błąd bez opisu jest bezużyteczny
    CONSTRAINT pipeline_runs_error_chk
        CHECK (status <> 'failed' OR error_message IS NOT NULL)
);

CREATE INDEX pipeline_runs_job_started_idx
    ON meta.pipeline_runs (job_name, started_at DESC);

COMMENT ON TABLE meta.pipeline_runs IS
    'Jeden wiersz na uruchomienie zadania potoku; run_id trafia do logów i tabel raw';

-------------------------------------------------------------------------------
-- 2. Watermarki: jeden wiersz = aktualny stan jednego strumienia danych
-------------------------------------------------------------------------------
CREATE TABLE meta.watermarks (
    source          text        NOT NULL,                  -- 'binance_futures', 'fred'
    dataset         text        NOT NULL,                  -- 'klines', 'funding', 'open_interest', 'macro'
    symbol          text        NOT NULL,                  -- symbol rynku lub id serii makro (np. 'BTCUSDT', 'DGS10')
    interval        text        NOT NULL DEFAULT 'none',   -- '1m', '5m'...; 'none' gdy strumień nie ma interwału
    high_watermark  timestamptz NOT NULL,                  -- dane kompletne DO tego momentu (wyłącznie)
    updated_at      timestamptz NOT NULL DEFAULT now(),
    last_run_id     uuid        REFERENCES meta.pipeline_runs (run_id),

    PRIMARY KEY (source, dataset, symbol, interval)
);

COMMENT ON TABLE meta.watermarks IS
    'Stan ładowania przyrostowego; przesuwany w tej samej transakcji co zapis do raw';
COMMENT ON COLUMN meta.watermarks.interval IS
    'Wartość ''none'' zamiast NULL, bo kolumna należy do klucza głównego';
COMMENT ON COLUMN meta.watermarks.high_watermark IS
    'Granica wyłączna: następne pobranie startuje od tego znacznika czasu';

-------------------------------------------------------------------------------
-- 3. Wyniki testów jakości: jeden wiersz = jeden test w jednym uruchomieniu
-------------------------------------------------------------------------------
CREATE TABLE meta.dq_results (
    id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id         uuid        NOT NULL REFERENCES meta.pipeline_runs (run_id) ON DELETE CASCADE,
    check_name     text        NOT NULL,                   -- np. 'silver_klines_ohlc_consistency'
    target_table   text        NOT NULL,                   -- 'silver.klines'
    target_column  text,                                   -- NULL dla testów całotabelowych
    rule_type      text        NOT NULL,
    severity       text        NOT NULL,
    passed         boolean     NOT NULL,
    checked_rows   bigint      CHECK (checked_rows IS NULL OR checked_rows >= 0),
    failed_rows    bigint      NOT NULL DEFAULT 0 CHECK (failed_rows >= 0),
    details        jsonb,                                  -- np. próbka kluczy błędnych wierszy
    checked_at     timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT dq_results_rule_type_chk CHECK (rule_type IN (
        'uniqueness', 'completeness', 'range', 'accepted_values',
        'referential_integrity', 'freshness', 'domain'
    )),
    -- 'error' zatrzymuje potok, 'warn' tylko raportuje
    CONSTRAINT dq_results_severity_chk CHECK (severity IN ('error', 'warn')),
    CONSTRAINT dq_results_consistency_chk CHECK (passed = (failed_rows = 0)),
    CONSTRAINT dq_results_rows_chk
        CHECK (checked_rows IS NULL OR failed_rows <= checked_rows),
    CONSTRAINT dq_results_unique_per_run UNIQUE (run_id, check_name)
);

CREATE INDEX dq_results_check_time_idx
    ON meta.dq_results (check_name, checked_at DESC);

COMMENT ON TABLE meta.dq_results IS
    'Wyniki automatycznych testów jakości; źródło raportu jakości w dashboardzie';