"""Testy jakości tabel silver.funding_rates i silver.open_interest."""

import logging
from uuid import UUID

import psycopg

from algotrading.core.app_config import load_app_config
from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters
from algotrading.ingestion.backfill_klines import INTERVAL_MS
from algotrading.quality.framework import Check, raise_on_errors, report, run_checks

log = logging.getLogger(__name__)

JOB_NAME = "dq_silver_derivatives"
FUNDING = "silver.funding_rates"
OI = "silver.open_interest"

CHECKS = [
    Check(
        name="funding_freshness",
        target_table=FUNDING, target_column="funding_time",
        rule_type="freshness", severity="error",
        checked_sql="SELECT cardinality(%(symbols)s::text[])",
        bad_rows_sql="""
            SELECT s.symbol, max(f.funding_time) AS last_funding_time
            FROM unnest(%(symbols)s::text[]) AS s(symbol)
            LEFT JOIN silver.funding_rates AS f ON f.symbol = s.symbol
            GROUP BY s.symbol
            HAVING max(f.funding_time) IS NULL
                OR max(f.funding_time) < now() - interval '9 hours'
        """,
    ),
    Check(
        name="funding_value_range",
        target_table=FUNDING, target_column=None,
        rule_type="range", severity="error",
        checked_sql="SELECT count(*) FROM silver.funding_rates",
        bad_rows_sql="""
            SELECT symbol, funding_time, funding_rate, mark_price
            FROM silver.funding_rates
            WHERE abs(funding_rate) > 0.05
               OR mark_price <= 0
        """,
    ),
    Check(
        name="oi_freshness",
        target_table=OI, target_column="ts",
        rule_type="freshness", severity="error",
        checked_sql="SELECT cardinality(%(symbols)s::text[])",
        bad_rows_sql="""
            SELECT s.symbol, max(o.ts) AS last_ts
            FROM unnest(%(symbols)s::text[]) AS s(symbol)
            LEFT JOIN silver.open_interest AS o
                   ON o.symbol = s.symbol AND o.period = %(oi_period)s
            GROUP BY s.symbol
            HAVING max(o.ts) IS NULL
                OR max(o.ts) < now() - interval '30 minutes'
        """,
    ),
    Check(
        name="oi_no_gaps",
        target_table=OI, target_column="ts",
        rule_type="completeness", severity="warn",
        checked_sql="SELECT count(*) FROM silver.open_interest WHERE period = %(oi_period)s",
        bad_rows_sql="""
            SELECT symbol, prev_ts AS gap_after, ts AS gap_until, ts - prev_ts AS gap_length
            FROM (
                SELECT symbol, ts, lag(ts) OVER (PARTITION BY symbol ORDER BY ts) AS prev_ts
                FROM silver.open_interest
                WHERE period = %(oi_period)s
            ) AS t
            WHERE ts - prev_ts > %(oi_step)s::interval
        """,
    ),
    Check(
        name="oi_value_range",
        target_table=OI, target_column=None,
        rule_type="range", severity="error",
        checked_sql="SELECT count(*) FROM silver.open_interest",
        bad_rows_sql="""
            SELECT symbol, period, ts, open_interest, open_interest_value
            FROM silver.open_interest
            WHERE open_interest < 0
               OR open_interest_value < 0
        """,
    ),
    Check(
        name="oi_accepted_values",
        target_table=OI, target_column="symbol",
        rule_type="accepted_values", severity="error",
        checked_sql="SELECT count(*) FROM silver.open_interest",
        bad_rows_sql="""
            SELECT symbol, period, ts
            FROM silver.open_interest
            WHERE NOT (symbol = ANY(%(symbols)s))
               OR NOT (period = ANY(%(accepted_periods)s))
        """,
    ),
    Check(
        name="oi_price_consistency",
        target_table=OI, target_column="open_interest_value",
        rule_type="domain", severity="warn",
        checked_sql="""
            SELECT count(*)
            FROM silver.open_interest AS o
            JOIN silver.klines AS k
              ON k.symbol = o.symbol
             AND k.interval = %(kline_interval)s
             AND k.open_time = o.ts - %(kline_step)s::interval
            WHERE o.period = %(oi_period)s AND o.open_interest > 0
        """,
        bad_rows_sql="""
            SELECT o.symbol, o.ts,
                   round(o.open_interest_value / o.open_interest, 2)               AS implied_price,
                   k.close                                                         AS kline_close,
                   round(o.open_interest_value / o.open_interest / k.close - 1, 4) AS deviation
            FROM silver.open_interest AS o
            JOIN silver.klines AS k
              ON k.symbol = o.symbol
             AND k.interval = %(kline_interval)s
             AND k.open_time = o.ts - %(kline_step)s::interval
            WHERE o.period = %(oi_period)s
              AND o.open_interest > 0
              AND abs(o.open_interest_value / o.open_interest / k.close - 1) > 0.02
        """,
    ),
]


def run() -> RunCounters:
    cfg = load_app_config().binance
    params = {
        "symbols": cfg.symbols,
        "oi_period": cfg.oi_period,
        "oi_step": f"{INTERVAL_MS[cfg.oi_period]} milliseconds",
        "accepted_periods": list(INTERVAL_MS),
        "kline_interval": cfg.kline_interval,
        "kline_step": f"{INTERVAL_MS[cfg.kline_interval]} milliseconds",
    }

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        results = run_checks(conn, run_id, CHECKS, params)
        counters.rows_fetched = sum(r.checked_rows for r in results)
        counters.rows_written = len(results)
        report(results)
        raise_on_errors(results)

    return run_job(JOB_NAME, {"tables": [FUNDING, OI], "checks": len(CHECKS)}, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
