"""Testy jakości tabeli silver.klines - co minutę okno ostatnich 2 dni, raz na dobę pełna historia."""

import logging
import sys
from datetime import datetime, timedelta, timezone
from uuid import UUID

import psycopg

from algotrading.core.app_config import load_app_config
from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters
from algotrading.ingestion.backfill_klines import INTERVAL_MS
from algotrading.quality.framework import Check, raise_on_errors, report, run_checks

log = logging.getLogger(__name__)

JOB_NAME = "dq_silver_klines"
JOB_NAME_FULL = "dq_silver_klines_full"
TABLE = "silver.klines"
FRESHNESS_LIMIT = "15 minutes"
INCREMENTAL_WINDOW = timedelta(days=2)

WINDOW = "open_time >= %(since)s::timestamptz"

ALL_ROWS = f"SELECT count(*) FROM silver.klines WHERE interval = %(interval)s AND {WINDOW}"

CHECKS = [
    Check(
        name="klines_no_gaps",
        target_table=TABLE, target_column="open_time",
        rule_type="completeness", severity="warn",
        checked_sql=ALL_ROWS,
        bad_rows_sql=f"""
            SELECT symbol, prev_open_time AS gap_after, open_time AS gap_until,
                   open_time - prev_open_time AS gap_length
            FROM (
                SELECT symbol, open_time,
                       lag(open_time) OVER (PARTITION BY symbol ORDER BY open_time) AS prev_open_time
                FROM silver.klines
                WHERE interval = %(interval)s AND {WINDOW}
            ) AS t
            WHERE open_time - prev_open_time > %(step)s::interval
        """,
    ),
    Check(
        name="klines_freshness",
        target_table=TABLE, target_column="open_time",
        rule_type="freshness", severity="error",
        checked_sql="SELECT cardinality(%(symbols)s::text[])",
        bad_rows_sql=f"""
            SELECT s.symbol, max(k.open_time) AS last_open_time
            FROM unnest(%(symbols)s::text[]) AS s(symbol)
            LEFT JOIN silver.klines AS k
                   ON k.symbol = s.symbol AND k.interval = %(interval)s
            GROUP BY s.symbol
            HAVING max(k.open_time) IS NULL
                OR max(k.open_time) < now() - interval '{FRESHNESS_LIMIT}'
        """,
    ),
    Check(
        name="klines_ohlc_consistency",
        target_table=TABLE, target_column=None,
        rule_type="domain", severity="error",
        checked_sql=ALL_ROWS,
        bad_rows_sql=f"""
            SELECT symbol, open_time, open, high, low, close
            FROM silver.klines
            WHERE interval = %(interval)s AND {WINDOW}
              AND (high < greatest(open, close)
                   OR low > least(open, close)
                   OR low <= 0)
        """,
    ),
    Check(
        name="klines_close_time_consistency",
        target_table=TABLE, target_column="close_time",
        rule_type="domain", severity="error",
        checked_sql=ALL_ROWS,
        bad_rows_sql=f"""
            SELECT symbol, open_time, close_time
            FROM silver.klines
            WHERE interval = %(interval)s AND {WINDOW}
              AND close_time <> open_time + %(step)s::interval - interval '1 millisecond'
        """,
    ),
    Check(
        name="klines_volume_range",
        target_table=TABLE, target_column=None,
        rule_type="range", severity="error",
        checked_sql=ALL_ROWS,
        bad_rows_sql=f"""
            SELECT symbol, open_time, volume, quote_volume, trade_count, taker_buy_base_volume
            FROM silver.klines
            WHERE interval = %(interval)s AND {WINDOW}
              AND (volume < 0
                   OR quote_volume < 0
                   OR trade_count < 0
                   OR taker_buy_base_volume < 0
                   OR taker_buy_base_volume > volume)
        """,
    ),
    Check(
        name="klines_accepted_values",
        target_table=TABLE, target_column="symbol",
        rule_type="accepted_values", severity="error",
        checked_sql=f"SELECT count(*) FROM silver.klines WHERE {WINDOW}",
        bad_rows_sql=f"""
            SELECT symbol, interval, open_time
            FROM silver.klines
            WHERE {WINDOW}
              AND (NOT (symbol = ANY(%(symbols)s))
                   OR NOT (interval = ANY(%(accepted_intervals)s)))
        """,
    ),
    Check(
        name="klines_price_jump",
        target_table=TABLE, target_column="close",
        rule_type="domain", severity="warn",
        checked_sql=ALL_ROWS,
        bad_rows_sql=f"""
            SELECT symbol, open_time, prev_close, close,
                   round(close / prev_close - 1, 4) AS change
            FROM (
                SELECT symbol, open_time, close,
                       lag(close) OVER (PARTITION BY symbol ORDER BY open_time) AS prev_close
                FROM silver.klines
                WHERE interval = %(interval)s AND {WINDOW}
            ) AS t
            WHERE prev_close > 0
              AND abs(close / prev_close - 1) > 0.2
        """,
    ),
]


def run(full: bool = False) -> RunCounters:
    cfg = load_app_config().binance
    if full:
        since: str | datetime = "-infinity"
    else:
        since = datetime.now(timezone.utc) - INCREMENTAL_WINDOW
    params = {
        "symbols": cfg.symbols,
        "interval": cfg.kline_interval,
        "step": f"{INTERVAL_MS[cfg.kline_interval]} milliseconds",
        "accepted_intervals": list(INTERVAL_MS),
        "since": since,
    }
    job_name = JOB_NAME_FULL if full else JOB_NAME
    mode = "full" if full else "incremental"

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        results = run_checks(conn, run_id, CHECKS, params)
        counters.rows_fetched = sum(r.checked_rows for r in results)
        counters.rows_written = len(results)
        report(results)
        raise_on_errors(results)

    return run_job(job_name, {"table": TABLE, "checks": len(CHECKS), "mode": mode}, work)


def run_full() -> RunCounters:
    return run(full=True)


def main() -> None:
    if "--full" in sys.argv:
        cli(run_full)
    else:
        cli(run)


if __name__ == "__main__":
    main()
