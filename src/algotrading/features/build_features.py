"""Zadanie gold: odświeża świece wyższych interwałów i liczy cechy techniczne do gold.features."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import numpy as np
import pandas as pd
import psycopg

from algotrading.core.app_config import load_app_config
from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters
from algotrading.core.watermarks import get_watermark, set_watermark
from algotrading.features.indicators import atr, ema, log_return, realized_vol, rolling_percentile, rsi

log = logging.getLogger(__name__)

JOB_NAME = "build_features"
WM_SOURCE = "gold"
WM_DATASET = "features"
RV_WINDOW = 24
PCTILE_DAYS = 90


@dataclass(frozen=True)
class Timeframe:
    view: str
    duration: timedelta
    bars_per_day: int


TIMEFRAMES = {
    "15m": Timeframe("gold.candles_15m", timedelta(minutes=15), 96),
    "1h": Timeframe("gold.candles_1h", timedelta(hours=1), 24),
    "4h": Timeframe("gold.candles_4h", timedelta(hours=4), 6),
    "1d": Timeframe("gold.candles_1d", timedelta(days=1), 1),
}

FEATURE_COLUMNS = [
    "close", "ema_20", "ema_50", "ema_200", "ema_50_slope", "dist_ema_200", "rsi_14",
    "ret_1", "ret_4", "ret_24", "atr_14", "atr_pct", "realized_vol", "vol_pctile", "taker_buy_ratio",
]

UPSERT_SQL = (
    f"INSERT INTO gold.features (symbol, timeframe, bucket, {', '.join(FEATURE_COLUMNS)}, source_run_id) "
    f"VALUES ({', '.join(['%s'] * (len(FEATURE_COLUMNS) + 4))}) "
    f"ON CONFLICT (symbol, timeframe, bucket) DO UPDATE SET "
    f"{', '.join(f'{c} = EXCLUDED.{c}' for c in FEATURE_COLUMNS)}, "
    f"source_run_id = EXCLUDED.source_run_id, computed_at = now()"
)


def silver_frontier(conn: psycopg.Connection, symbol: str) -> datetime | None:
    row = conn.execute(
        "SELECT max(open_time) + interval '1 minute' FROM silver.klines WHERE symbol = %s AND interval = '1m'",
        (symbol,),
    ).fetchone()
    return row[0]


def refresh_window_start(conn: psycopg.Connection, timeframe: str, tf: Timeframe, symbols: list[str]) -> datetime | None:
    row = conn.execute(
        """
        SELECT min(high_watermark), count(*) FROM meta.watermarks
        WHERE source = %s AND dataset = %s AND interval = %s AND symbol = ANY(%s)
        """,
        (WM_SOURCE, WM_DATASET, timeframe, symbols),
    ).fetchone()
    oldest, count = row
    if count < len(symbols):
        return None
    return oldest - 3 * tf.duration


def load_candles(conn: psycopg.Connection, tf: Timeframe, symbol: str, frontier: datetime) -> pd.DataFrame:
    rows = conn.execute(
        f"""
        SELECT bucket, open, high, low, close, volume, taker_buy_base_volume
        FROM {tf.view}
        WHERE symbol = %s AND bucket + %s <= %s
        ORDER BY bucket
        """,
        (symbol, tf.duration, frontier),
    ).fetchall()
    columns = ["bucket", "open", "high", "low", "close", "volume", "taker_buy_base_volume"]
    frame = pd.DataFrame(rows, columns=columns).set_index("bucket")
    return frame.astype(float)


def compute_features(candles: pd.DataFrame, bars_per_day: int) -> pd.DataFrame:
    close, high, low = candles["close"], candles["high"], candles["low"]
    out = pd.DataFrame(index=candles.index)
    out["close"] = close
    out["ema_20"] = ema(close, 20)
    out["ema_50"] = ema(close, 50)
    out["ema_200"] = ema(close, 200)
    out["ema_50_slope"] = out["ema_50"] / out["ema_50"].shift(5) - 1
    out["dist_ema_200"] = close / out["ema_200"] - 1
    out["rsi_14"] = rsi(close, 14)
    out["ret_1"] = log_return(close, 1)
    out["ret_4"] = log_return(close, 4)
    out["ret_24"] = log_return(close, 24)
    out["atr_14"] = atr(high, low, close, 14)
    out["atr_pct"] = out["atr_14"] / close
    out["realized_vol"] = realized_vol(close, RV_WINDOW)
    out["vol_pctile"] = rolling_percentile(out["realized_vol"], PCTILE_DAYS * bars_per_day)
    out["taker_buy_ratio"] = candles["taker_buy_base_volume"] / candles["volume"].replace(0, np.nan)
    return out[FEATURE_COLUMNS]


def process(
    conn: psycopg.Connection, run_id: UUID, symbol: str, timeframe: str, tf: Timeframe, counters: RunCounters,
) -> None:
    frontier = silver_frontier(conn, symbol)
    if frontier is None:
        return
    watermark = get_watermark(conn, WM_SOURCE, WM_DATASET, symbol, timeframe)
    if watermark and watermark + 2 * tf.duration > frontier:
        return

    candles = load_candles(conn, tf, symbol, frontier)
    if candles.empty:
        return
    counters.rows_fetched += len(candles)
    features = compute_features(candles, tf.bars_per_day)

    if watermark:
        features = features[features.index > watermark - 2 * tf.duration]
    clean = features.astype(object).where(features.notna(), None)
    records = [
        (symbol, timeframe, bucket, *values, run_id)
        for bucket, values in zip(clean.index, clean.itertuples(index=False))
    ]

    with conn.transaction():
        with conn.cursor() as cur:
            cur.executemany(UPSERT_SQL, records)
        set_watermark(conn, WM_SOURCE, WM_DATASET, symbol, features.index.max().to_pydatetime(), run_id, timeframe)
    counters.rows_written += len(records)
    log.info("%s %s: zapisano cechy %d świec (do %s)", symbol, timeframe, len(records), features.index.max())


def run() -> RunCounters:
    symbols = load_app_config().binance.symbols

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        for timeframe, tf in TIMEFRAMES.items():
            start = refresh_window_start(conn, timeframe, tf, symbols)
            conn.execute(
                "CALL refresh_continuous_aggregate(%s::regclass, %s::timestamptz, NULL)",
                (tf.view, start),
            )
            for symbol in symbols:
                process(conn, run_id, symbol, timeframe, tf, counters)

    return run_job(JOB_NAME, {"symbols": symbols, "timeframes": list(TIMEFRAMES)}, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
