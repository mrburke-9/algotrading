"""Wczytywanie danych do backtestu: świece 1h z cechami, reżim (as-of), funding."""

from datetime import datetime, timedelta, timezone  # czas

import pandas as pd  # szeregi czasowe
import psycopg  # typ połączenia (do adnotacji)

from algotrading.features.build_derivatives_features import to_utc  # ujednolicenie typu czasu
from algotrading.features.build_features import TIMEFRAMES  # długości interwałów

HOUR = timedelta(hours=1)  # długość świecy decyzyjnej


def load_bars(conn: psycopg.Connection, symbol: str, start: datetime, end: datetime | None) -> pd.DataFrame:  # świece 1h z cechami
    rows = conn.execute(  # tylko świece z policzonymi cechami (czyli pełne)
        """
        SELECT c.bucket, c.open, c.high, c.low, c.close, f.ema_20, f.ema_50, f.atr_14
        FROM gold.candles_1h AS c
        JOIN gold.features AS f
          ON f.symbol = c.symbol AND f.timeframe = '1h' AND f.bucket = c.bucket
        WHERE c.symbol = %s AND c.bucket >= %s AND c.bucket < %s
        ORDER BY c.bucket
        """,
        (symbol, start, end or datetime.now(timezone.utc)),  # brak końca = do teraz
    ).fetchall()  # wszystkie wiersze
    columns = ["bucket", "open", "high", "low", "close", "ema_20", "ema_50", "atr_14"]  # nazwy kolumn
    frame = pd.DataFrame(rows, columns=columns)  # tabela
    frame.index = to_utc(frame.pop("bucket"))  # czas świecy jako indeks
    return frame.astype(float)  # Decimal -> float


def attach_regime(conn: psycopg.Connection, bars: pd.DataFrame, symbol: str, timeframe: str) -> pd.DataFrame:  # reżim znany w chwili decyzji
    rows = conn.execute(  # historia reżimu symbolu
        "SELECT bucket, trend FROM gold.market_regime WHERE symbol = %s AND timeframe = %s ORDER BY bucket",
        (symbol, timeframe),
    ).fetchall()  # wszystkie wiersze
    regime = pd.DataFrame(rows, columns=["bucket", "trend"])  # tabela
    regime["available_at"] = to_utc(regime["bucket"]) + TIMEFRAMES[timeframe].duration  # reżim znany dopiero po zamknięciu świecy
    decisions = pd.DataFrame({"decision_at": bars.index + HOUR})  # decyzja zapada na zamknięciu świecy 1h
    merged = pd.merge_asof(  # do każdej decyzji: ostatni reżim dostępny nie później niż w chwili decyzji
        decisions, regime[["available_at", "trend"]].sort_values("available_at"),
        left_on="decision_at", right_on="available_at", direction="backward",
    )
    out = bars.copy()  # nie modyfikujemy wejścia
    out["regime_trend"] = merged["trend"].to_numpy()  # etykieta trendu przypisana do świecy
    return out  # świece z reżimem


def load_funding(conn: psycopg.Connection, symbol: str) -> pd.Series:  # naliczenia fundingu
    rows = conn.execute(  # wszystkie naliczenia symbolu
        "SELECT funding_time, funding_rate FROM silver.funding_rates WHERE symbol = %s ORDER BY funding_time",
        (symbol,),
    ).fetchall()  # wszystkie wiersze
    frame = pd.DataFrame(rows, columns=["time", "rate"])  # tabela
    return pd.Series(frame["rate"].astype(float).to_numpy(), index=to_utc(frame["time"]))  # szereg: czas -> stawka