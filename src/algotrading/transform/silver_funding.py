"""Transformacja raw.binance_funding -> silver.funding_rates."""

from algotrading.core.jobs import cli
from algotrading.core.runs import RunCounters
from algotrading.transform.common import run_incremental_transform

JOB_NAME = "transform_silver_funding"

TRANSFORM_SQL = """
WITH batch AS (
    SELECT r.symbol, r.ingested_at, e.rec
    FROM raw.binance_funding AS r
    CROSS JOIN LATERAL jsonb_array_elements(r.payload) AS e(rec)
    WHERE r.ingested_at > %(lower)s
      AND r.ingested_at <= %(upper)s
),
parsed AS (
    SELECT
        symbol,
        ingested_at,
        to_timestamp((rec->>'fundingTime')::bigint / 1000.0) AS funding_time,
        (rec->>'fundingRate')::numeric                      AS funding_rate,
        nullif(rec->>'markPrice', '')::numeric              AS mark_price
    FROM batch
),
latest AS (
    SELECT DISTINCT ON (symbol, funding_time) *
    FROM parsed
    ORDER BY symbol, funding_time, ingested_at DESC
)
INSERT INTO silver.funding_rates (symbol, funding_time, funding_rate, mark_price, source_run_id)
SELECT symbol, funding_time, funding_rate, mark_price, %(run_id)s
FROM latest
ON CONFLICT (symbol, funding_time) DO UPDATE SET
    funding_rate  = EXCLUDED.funding_rate,
    mark_price    = EXCLUDED.mark_price,
    source_run_id = EXCLUDED.source_run_id,
    updated_at    = now()
"""


def run() -> RunCounters:
    return run_incremental_transform(JOB_NAME, "raw.binance_funding", "silver.funding_rates", TRANSFORM_SQL)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
