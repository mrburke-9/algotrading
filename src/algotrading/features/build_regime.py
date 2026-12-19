"""Zadanie gold: regułowa klasyfikacja reżimu rynku (trend x zmienność) dla świec 4h i 1d -> gold.market_regime."""

import logging
from datetime import datetime, timezone
from uuid import UUID

import psycopg

from algotrading.core.app_config import load_app_config
from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters
from algotrading.core.watermarks import get_watermark, set_watermark

log = logging.getLogger(__name__)

JOB_NAME = "build_regime"
WM = ("gold", "market_regime", "all")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

UPPER_SQL = """
SELECT max(computed_at) FROM gold.features
WHERE timeframe IN ('4h', '1d') AND computed_at > %(lower)s
"""

CLASSIFY_SQL = """
WITH src AS (
    SELECT symbol, timeframe, bucket, dist_ema_200, ema_50_slope, vol_pctile
    FROM gold.features
    WHERE timeframe IN ('4h', '1d')
      AND computed_at >  %(lower)s
      AND computed_at <= %(upper)s
      AND dist_ema_200 IS NOT NULL
      AND ema_50_slope IS NOT NULL
      AND vol_pctile   IS NOT NULL
),
classified AS (
    SELECT
        *,
        CASE
            WHEN dist_ema_200 >  %(band)s AND ema_50_slope > 0 THEN 'up'
            WHEN dist_ema_200 < -%(band)s AND ema_50_slope < 0 THEN 'down'
            ELSE 'range'
        END AS trend,
        CASE
            WHEN vol_pctile < %(vol_low)s  THEN 'low'
            WHEN vol_pctile > %(vol_high)s THEN 'high'
            ELSE 'normal'
        END AS volatility
    FROM src
)
INSERT INTO gold.market_regime
    (symbol, timeframe, bucket, trend, volatility, regime, dist_ema_200, ema_50_slope, vol_pctile, source_run_id)
SELECT symbol, timeframe, bucket, trend, volatility, trend || '/' || volatility,
       dist_ema_200, ema_50_slope, vol_pctile, %(run_id)s
FROM classified
ON CONFLICT (symbol, timeframe, bucket) DO UPDATE SET
    trend         = EXCLUDED.trend,
    volatility    = EXCLUDED.volatility,
    regime        = EXCLUDED.regime,
    dist_ema_200  = EXCLUDED.dist_ema_200,
    ema_50_slope  = EXCLUDED.ema_50_slope,
    vol_pctile    = EXCLUDED.vol_pctile,
    source_run_id = EXCLUDED.source_run_id,
    computed_at   = now()
"""


def run() -> RunCounters:
    cfg = load_app_config().regime

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        with conn.transaction():
            lower = get_watermark(conn, *WM) or EPOCH
            upper = conn.execute(UPPER_SQL, {"lower": lower}).fetchone()[0]
            if upper is None:
                log.info("Reżim: brak nowych cech 4h/1d")
                return
            params = {
                "lower": lower, "upper": upper, "run_id": run_id,
                "band": cfg.trend_band, "vol_low": cfg.vol_low, "vol_high": cfg.vol_high,
            }
            counters.rows_written = conn.execute(CLASSIFY_SQL, params).rowcount
            set_watermark(conn, *WM, upper, run_id)
        log.info("Reżim: sklasyfikowano %d świec", counters.rows_written)

    return run_job(JOB_NAME, {"trend_band": cfg.trend_band, "vol_low": cfg.vol_low, "vol_high": cfg.vol_high}, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
