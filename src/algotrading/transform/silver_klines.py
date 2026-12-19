"""Transformacja raw.binance_klines -> silver.klines: przyrostowo, idempotentnie, w jednej transakcji."""

import logging
from datetime import datetime, timezone
from uuid import UUID

import psycopg

from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters
from algotrading.core.watermarks import get_watermark, set_watermark

log = logging.getLogger(__name__)

JOB_NAME = "transform_silver_klines"
WM_SOURCE = "transform"
WM_DATASET = "silver.klines"
WM_SYMBOL = "all"
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
SAFETY_LAG = "1 minute"

COUNT_SQL = """
SELECT count(*) FROM raw.binance_klines
WHERE ingested_at > %(lower)s AND ingested_at <= %(upper)s
"""

TRANSFORM_SQL = """
WITH batch AS (
    SELECT r.symbol, r.interval, r.ingested_at, c.candle
    FROM raw.binance_klines AS r
    CROSS JOIN LATERAL jsonb_array_elements(r.payload) AS c(candle)
    WHERE r.ingested_at > %(lower)s
      AND r.ingested_at <= %(upper)s
),
parsed AS (
    SELECT
        symbol,
        interval,
        ingested_at,
        to_timestamp((candle->>0)::bigint / 1000.0) AS open_time,
        to_timestamp((candle->>6)::bigint / 1000.0) AS close_time,
        (candle->>1)::numeric  AS open,
        (candle->>2)::numeric  AS high,
        (candle->>3)::numeric  AS low,
        (candle->>4)::numeric  AS close,
        (candle->>5)::numeric  AS volume,
        (candle->>7)::numeric  AS quote_volume,
        (candle->>8)::integer  AS trade_count,
        (candle->>9)::numeric  AS taker_buy_base_volume,
        (candle->>10)::numeric AS taker_buy_quote_volume
    FROM batch
),
latest AS (
    SELECT DISTINCT ON (symbol, interval, open_time) *
    FROM parsed
    WHERE close_time < ingested_at
    ORDER BY symbol, interval, open_time, ingested_at DESC
)
INSERT INTO silver.klines (
    symbol, interval, open_time, close_time, open, high, low, close,
    volume, quote_volume, trade_count, taker_buy_base_volume, taker_buy_quote_volume,
    source_run_id
)
SELECT
    symbol, interval, open_time, close_time, open, high, low, close,
    volume, quote_volume, trade_count, taker_buy_base_volume, taker_buy_quote_volume,
    %(run_id)s
FROM latest
ON CONFLICT (symbol, interval, open_time) DO UPDATE SET
    close_time             = EXCLUDED.close_time,
    open                   = EXCLUDED.open,
    high                   = EXCLUDED.high,
    low                    = EXCLUDED.low,
    close                  = EXCLUDED.close,
    volume                 = EXCLUDED.volume,
    quote_volume           = EXCLUDED.quote_volume,
    trade_count            = EXCLUDED.trade_count,
    taker_buy_base_volume  = EXCLUDED.taker_buy_base_volume,
    taker_buy_quote_volume = EXCLUDED.taker_buy_quote_volume,
    source_run_id          = EXCLUDED.source_run_id,
    updated_at             = now()
"""


def run() -> RunCounters:
    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        with conn.transaction():
            lower = get_watermark(conn, WM_SOURCE, WM_DATASET, WM_SYMBOL) or EPOCH
            upper = conn.execute(
                "SELECT now() - %s::interval", (SAFETY_LAG,)
            ).fetchone()[0]
            if lower >= upper:
                log.info("Brak nowych danych w raw")
                return
            window = {"lower": lower, "upper": upper, "run_id": run_id}
            counters.rows_fetched = conn.execute(COUNT_SQL, window).fetchone()[0]
            counters.rows_written = conn.execute(TRANSFORM_SQL, window).rowcount
            set_watermark(conn, WM_SOURCE, WM_DATASET, WM_SYMBOL, upper, run_id)
            log.info(
                "raw -> silver: %d odpowiedzi -> %d świec (okno %s - %s)",
                counters.rows_fetched, counters.rows_written, lower.isoformat(), upper.isoformat(),
            )

    return run_job(JOB_NAME, {"target": WM_DATASET}, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
