"""Zadanie gold: cechy fundingu i open interest na siatce świec 1h -> gold.derivatives_features."""

import logging
from uuid import UUID

import numpy as np
import pandas as pd
import psycopg

from algotrading.core.app_config import load_app_config
from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters
from algotrading.core.watermarks import get_watermark, set_watermark
from algotrading.features.build_features import TIMEFRAMES, load_candles, silver_frontier

log = logging.getLogger(__name__)

JOB_NAME = "build_derivatives_features"
WM_SOURCE = "gold"
WM_DATASET = "derivatives_features"
TIMEFRAME = "1h"
OI_TOLERANCE = pd.Timedelta(minutes=15)

COLUMNS = [
    "funding_rate", "funding_7d_avg", "funding_pctile_90d",
    "oi_value", "oi_change_1h", "oi_change_24h", "price_ret_24h",
]

UPSERT_SQL = (
    f"INSERT INTO gold.derivatives_features (symbol, bucket, {', '.join(COLUMNS)}, source_run_id) "
    f"VALUES ({', '.join(['%s'] * (len(COLUMNS) + 3))}) "
    f"ON CONFLICT (symbol, bucket) DO UPDATE SET "
    f"{', '.join(f'{c} = EXCLUDED.{c}' for c in COLUMNS)}, "
    f"source_run_id = EXCLUDED.source_run_id, computed_at = now()"
)


def to_utc(values: object) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(pd.to_datetime(values, utc=True)).astype("datetime64[ns, UTC]")


def pct_rank_last(window: np.ndarray) -> float:
    return float((window <= window[-1]).mean())


def load_funding(conn: psycopg.Connection, symbol: str) -> pd.DataFrame:
    rows = conn.execute(
        "SELECT funding_time, funding_rate FROM silver.funding_rates WHERE symbol = %s ORDER BY funding_time",
        (symbol,),
    ).fetchall()
    if not rows:
        return pd.DataFrame(columns=["funding_rate", "funding_7d_avg", "funding_pctile_90d"])
    frame = pd.DataFrame(rows, columns=["time", "funding_rate"])
    frame.index = to_utc(frame.pop("time"))
    frame["funding_rate"] = frame["funding_rate"].astype(float)
    frame["funding_7d_avg"] = frame["funding_rate"].rolling("7D").mean()
    frame["funding_pctile_90d"] = (
        frame["funding_rate"].rolling("90D", min_periods=30).apply(pct_rank_last, raw=True)
    )
    return frame


def load_oi(conn: psycopg.Connection, symbol: str, period: str) -> pd.DataFrame:
    rows = conn.execute(
        "SELECT ts, open_interest_value FROM silver.open_interest WHERE symbol = %s AND period = %s ORDER BY ts",
        (symbol, period),
    ).fetchall()
    if not rows:
        return pd.DataFrame(columns=["oi_value"])
    frame = pd.DataFrame(rows, columns=["ts", "oi_value"])
    frame.index = to_utc(frame.pop("ts"))
    return frame.astype(float)


def asof_join(base: pd.DataFrame, right: pd.DataFrame, tolerance: pd.Timedelta | None = None) -> pd.DataFrame:
    if right.empty:
        return base.assign(**{c: np.nan for c in right.columns})
    return pd.merge_asof(
        base, right, left_on="as_of", right_index=True,
        direction="backward", tolerance=tolerance,
    )


def compute(candles: pd.DataFrame, funding: pd.DataFrame, oi: pd.DataFrame) -> pd.DataFrame:
    base = pd.DataFrame({"bucket": to_utc(candles.index), "close": candles["close"].to_numpy()})
    base["as_of"] = base["bucket"] + TIMEFRAMES[TIMEFRAME].duration
    base = asof_join(base, funding)
    base = asof_join(base, oi, tolerance=OI_TOLERANCE)
    base = base.set_index("bucket")
    base["oi_change_1h"] = base["oi_value"] / base["oi_value"].shift(1) - 1
    base["oi_change_24h"] = base["oi_value"] / base["oi_value"].shift(24) - 1
    base["price_ret_24h"] = np.log(base["close"] / base["close"].shift(24))
    return base[COLUMNS]


def process(conn: psycopg.Connection, run_id: UUID, symbol: str, oi_period: str, counters: RunCounters) -> None:
    tf = TIMEFRAMES[TIMEFRAME]
    frontier = silver_frontier(conn, symbol)
    if frontier is None:
        return
    watermark = get_watermark(conn, WM_SOURCE, WM_DATASET, symbol, TIMEFRAME)
    if watermark and watermark + 2 * tf.duration > frontier:
        return

    candles = load_candles(conn, tf, symbol, frontier)
    if candles.empty:
        return
    features = compute(candles, load_funding(conn, symbol), load_oi(conn, symbol, oi_period))
    counters.rows_fetched += len(candles)

    if watermark:
        features = features[features.index > watermark - 2 * tf.duration]
    clean = features.astype(object).where(features.notna(), None)
    records = [(symbol, bucket, *values, run_id) for bucket, values in zip(clean.index, clean.itertuples(index=False))]

    with conn.transaction():
        with conn.cursor() as cur:
            cur.executemany(UPSERT_SQL, records)
        set_watermark(conn, WM_SOURCE, WM_DATASET, symbol, features.index.max().to_pydatetime(), run_id, TIMEFRAME)
    counters.rows_written += len(records)
    log.info("%s: cechy pochodnych dla %d świec 1h (do %s)", symbol, len(records), features.index.max())


def run() -> RunCounters:
    cfg = load_app_config().binance

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        for symbol in cfg.symbols:
            process(conn, run_id, symbol, cfg.oi_period, counters)

    return run_job(JOB_NAME, {"symbols": cfg.symbols, "timeframe": TIMEFRAME}, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
