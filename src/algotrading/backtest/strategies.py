"""Strategie: funkcja świece -> pożądana pozycja na koniec każdej świecy (1 long, -1 short, 0 brak)."""

from collections.abc import Callable  # typ "funkcja"

import pandas as pd  # szeregi czasowe


def ema_trend_regime(bars: pd.DataFrame) -> pd.Series:  # trend EMA 20/50 z filtrem kierunku według reżimu
    bullish = bars["ema_20"] > bars["ema_50"]  # krótka średnia nad długą = trend wzrostowy na 1h
    bearish = bars["ema_20"] < bars["ema_50"]  # odwrotnie = trend spadkowy
    desired = pd.Series(0, index=bars.index, dtype=int)  # domyślnie brak pozycji
    desired[bullish & (bars["regime_trend"] == "up")] = 1  # long tylko w reżimie wzrostowym
    desired[bearish & (bars["regime_trend"] == "down")] = -1  # short tylko w reżimie spadkowym
    return desired  # puste cechy (okres rozgrzewki) dają False w porównaniach, więc 0


STRATEGIES: dict[str, Callable[[pd.DataFrame], pd.Series]] = {  # rejestr strategii - nazwa z settings.toml
    "ema_trend_regime": ema_trend_regime,  # strategia bazowa
}