"""Wczytywanie danych do backtestu: świece 1h z cechami, reżim (as-of), funding."""

from datetime import datetime, timedelta, timezone

import pandas as pd
import psycopg

from algotrading.features.build_derivatives_features import to_utc
from algotrading.features.build_features import TIMEFRAMES

HOUR = timedelta(hours=1)


def load_bars(conn: psycopg.Connection, symbol: str, start: datetime, end: datetime | None) -> pd.DataFrame:
    rows = conn.execute(
        """
        SELECT c.bucket, c.open, c.high, c.low, c.close, f.ema_20, f.ema_50, f.atr_14
        FROM gold.candles_1h AS c
        JOIN gold.features AS f
          ON f.symbol = c.symbol AND f.timeframe = '1h' AND f.bucket = c.bucket
        WHERE c.symbol = %s AND c.bucket >= %s AND c.bucket < %s
        ORDER BY c.bucket
        """,
        (symbol, start, end or datetime.now(timezone.utc)),
    ).fetchall()
    columns = ["bucket", "open", "high", "low", "close", "ema_20", "ema_50", "atr_14"]
    frame = pd.DataFrame(rows, columns=columns)
    frame.index = to_utc(frame.pop("bucket"))
    return frame.astype(float)


def attach_regime(conn: psycopg.Connection, bars: pd.DataFrame, symbol: str, timeframe: str) -> pd.DataFrame:
    rows = conn.execute(
        "SELECT bucket, trend FROM gold.market_regime WHERE symbol = %s AND timeframe = %s ORDER BY bucket",
        (symbol, timeframe),
    ).fetchall()
    regime = pd.DataFrame(rows, columns=["bucket", "trend"])
    regime["available_at"] = to_utc(regime["bucket"]) + TIMEFRAMES[timeframe].duration
    decisions = pd.DataFrame({"decision_at": bars.index + HOUR})
    merged = pd.merge_asof(
        decisions, regime[["available_at", "trend"]].sort_values("available_at"),
        left_on="decision_at", right_on="available_at", direction="backward",
    )
    out = bars.copy()
    out["regime_trend"] = merged["trend"].to_numpy()
    return out


def load_funding(conn: psycopg.Connection, symbol: str) -> pd.Series:
    rows = conn.execute(
        "SELECT funding_time, funding_rate FROM silver.funding_rates WHERE symbol = %s ORDER BY funding_time",
        (symbol,),
    ).fetchall()
    frame = pd.DataFrame(rows, columns=["time", "rate"])
    return pd.Series(frame["rate"].astype(float).to_numpy(), index=to_utc(frame["time"]))
