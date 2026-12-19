"""Transformacja raw.fred_observations -> silver.macro_observations (+ synchronizacja opisu serii)."""

from algotrading.core.app_config import FredConfig, load_app_config
from algotrading.core.db import get_connection
from algotrading.core.jobs import cli
from algotrading.core.runs import RunCounters
from algotrading.transform.common import run_incremental_transform

JOB_NAME = "transform_silver_macro"

SYNC_SERIES_SQL = """
INSERT INTO silver.macro_series
    (series_id, name, frequency, units, publication_lag_days, max_staleness_days)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (series_id) DO UPDATE SET
    name                 = EXCLUDED.name,
    frequency            = EXCLUDED.frequency,
    units                = EXCLUDED.units,
    publication_lag_days = EXCLUDED.publication_lag_days,
    max_staleness_days   = EXCLUDED.max_staleness_days,
    updated_at           = now()
"""

TRANSFORM_SQL = """
WITH batch AS (
    SELECT r.series_id, r.ingested_at, e.obs
    FROM raw.fred_observations AS r
    CROSS JOIN LATERAL jsonb_array_elements(r.payload->'observations') AS e(obs)
    WHERE r.ingested_at > %(lower)s
      AND r.ingested_at <= %(upper)s
),
parsed AS (
    SELECT
        series_id,
        ingested_at,
        (obs->>'date')::date                                            AS obs_date,
        nullif(obs->>'value', '.')::numeric                             AS value,
        min(ingested_at) OVER (PARTITION BY series_id, obs->>'date')    AS first_seen_at
    FROM batch
),
latest AS (
    SELECT DISTINCT ON (series_id, obs_date) *
    FROM parsed
    ORDER BY series_id, obs_date, ingested_at DESC
)
INSERT INTO silver.macro_observations (series_id, obs_date, value, first_seen_at, source_run_id)
SELECT series_id, obs_date, value, first_seen_at, %(run_id)s
FROM latest
WHERE value IS NOT NULL
ON CONFLICT (series_id, obs_date) DO UPDATE SET
    value         = EXCLUDED.value,
    source_run_id = EXCLUDED.source_run_id,
    updated_at    = now()
WHERE silver.macro_observations.value IS DISTINCT FROM EXCLUDED.value
"""


def sync_series_dimension(cfg: FredConfig) -> None:
    with get_connection() as conn:
        for s in cfg.series:
            conn.execute(
                SYNC_SERIES_SQL,
                (s.id, s.name, s.frequency, s.units, s.publication_lag_days, s.max_staleness_days),
            )


def run() -> RunCounters:
    sync_series_dimension(load_app_config().fred)
    return run_incremental_transform(
        JOB_NAME, "raw.fred_observations", "silver.macro_observations", TRANSFORM_SQL,
    )


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
