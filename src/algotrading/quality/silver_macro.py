"""Testy jakości silver.macro_observations."""

from uuid import UUID

import psycopg

from algotrading.core.app_config import load_app_config
from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters
from algotrading.quality.framework import Check, raise_on_errors, report, run_checks

JOB_NAME = "dq_silver_macro"
TABLE = "silver.macro_observations"

CHECKS = [
    Check(
        name="macro_freshness",
        target_table=TABLE, target_column="obs_date",
        rule_type="freshness", severity="error",
        checked_sql="SELECT cardinality(%(series_ids)s::text[])",
        bad_rows_sql="""
            SELECT s.series_id, max(o.obs_date) AS last_obs_date, ms.max_staleness_days
            FROM unnest(%(series_ids)s::text[]) AS s(series_id)
            LEFT JOIN silver.macro_series AS ms ON ms.series_id = s.series_id
            LEFT JOIN silver.macro_observations AS o ON o.series_id = s.series_id
            GROUP BY s.series_id, ms.max_staleness_days
            HAVING max(o.obs_date) IS NULL
                OR ms.max_staleness_days IS NULL
                OR max(o.obs_date) < current_date - ms.max_staleness_days
        """,
    ),
    Check(
        name="macro_value_range",
        target_table=TABLE, target_column="value",
        rule_type="range", severity="error",
        checked_sql="SELECT count(*) FROM silver.macro_observations",
        bad_rows_sql="""
            SELECT o.series_id, o.obs_date, o.value, ms.units
            FROM silver.macro_observations AS o
            JOIN silver.macro_series AS ms ON ms.series_id = o.series_id
            WHERE (ms.units = 'percent' AND (o.value < -10 OR o.value > 50))
               OR (ms.units <> 'percent' AND o.value <= 0)
        """,
    ),
    Check(
        name="macro_jump",
        target_table=TABLE, target_column="value",
        rule_type="domain", severity="warn",
        checked_sql="SELECT count(*) FROM silver.macro_observations",
        bad_rows_sql="""
            SELECT series_id, obs_date, prev_value, value, units
            FROM (
                SELECT o.series_id, o.obs_date, o.value, ms.units,
                       lag(o.value) OVER (PARTITION BY o.series_id ORDER BY o.obs_date) AS prev_value
                FROM silver.macro_observations AS o
                JOIN silver.macro_series AS ms ON ms.series_id = o.series_id
            ) AS t
            WHERE prev_value IS NOT NULL
              AND ((units = 'percent' AND abs(value - prev_value) > 1.5)
                   OR (units <> 'percent' AND prev_value > 0 AND abs(value / prev_value - 1) > 0.2))
        """,
    ),
    Check(
        name="macro_accepted_values",
        target_table=TABLE, target_column="series_id",
        rule_type="accepted_values", severity="error",
        checked_sql="SELECT count(*) FROM silver.macro_observations",
        bad_rows_sql="""
            SELECT DISTINCT series_id
            FROM silver.macro_observations
            WHERE NOT (series_id = ANY(%(series_ids)s))
        """,
    ),
]


def run() -> RunCounters:
    cfg = load_app_config().fred
    params = {"series_ids": [s.id for s in cfg.series]}

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        results = run_checks(conn, run_id, CHECKS, params)
        counters.rows_fetched = sum(r.checked_rows for r in results)
        counters.rows_written = len(results)
        report(results)
        raise_on_errors(results)

    return run_job(JOB_NAME, {"table": TABLE, "checks": len(CHECKS)}, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
