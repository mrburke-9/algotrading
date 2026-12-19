"""Strategie: funkcja świece -> pożądana pozycja na koniec każdej świecy (1 long, -1 short, 0 brak)."""

from collections.abc import Callable

import pandas as pd


def ema_trend_regime(bars: pd.DataFrame) -> pd.Series:
    bullish = bars["ema_20"] > bars["ema_50"]
    bearish = bars["ema_20"] < bars["ema_50"]
    desired = pd.Series(0, index=bars.index, dtype=int)
    desired[bullish & (bars["regime_trend"] == "up")] = 1
    desired[bearish & (bars["regime_trend"] == "down")] = -1
    return desired


STRATEGIES: dict[str, Callable[[pd.DataFrame], pd.Series]] = {
    "ema_trend_regime": ema_trend_regime,
}
