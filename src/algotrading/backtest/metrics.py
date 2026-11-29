"""Metryki wyników backtestu i benchmark buy & hold."""

import math  # pierwiastek

import pandas as pd  # szeregi czasowe

from algotrading.backtest.engine import Trade  # transakcja

PERIODS_PER_YEAR = 24 * 365  # świece 1h w roku (krypto handluje 24/7)


def equity_metrics(equity: pd.Series, capital: float) -> dict[str, float]:  # metryki z krzywej kapitału
    rets = equity.pct_change().dropna()  # zwroty godzinowe
    years = (equity.index[-1] - equity.index[0]).total_seconds() / (365 * 86400)  # długość testu w latach
    final = float(equity.iloc[-1])  # kapitał końcowy
    std = float(rets.std())  # odchylenie zwrotów
    downside = float(rets[rets < 0].std())  # odchylenie tylko ujemnych zwrotów
    drawdown = equity / equity.cummax() - 1  # spadek od szczytu w każdym momencie
    return {
        "final_equity": round(final, 2),  # kapitał końcowy
        "total_return": round(final / capital - 1, 4),  # zwrot całkowity
        "cagr": round((final / capital) ** (1 / years) - 1, 4) if years > 0 and final > 0 else float("nan"),  # zwrot roczny składany
        "volatility": round(std * math.sqrt(PERIODS_PER_YEAR), 4),  # zmienność roczna
        "sharpe": round(float(rets.mean()) / std * math.sqrt(PERIODS_PER_YEAR), 3) if std > 0 else float("nan"),  # Sharpe (stopa wolna od ryzyka = 0)
        "sortino": round(float(rets.mean()) / downside * math.sqrt(PERIODS_PER_YEAR), 3) if downside > 0 else float("nan"),  # Sortino
        "max_drawdown": round(float(drawdown.min()), 4),  # największy spadek od szczytu
    }


def trade_metrics(trades: list[Trade], position: pd.Series) -> dict[str, float]:  # metryki transakcji
    net = [t.net_pnl for t in trades]  # wyniki netto
    wins = [x for x in net if x > 0]  # zyskowne
    losses = [x for x in net if x <= 0]  # stratne
    return {
        "trades": len(trades),  # liczba transakcji
        "win_rate": round(len(wins) / len(net), 3) if net else float("nan"),  # odsetek zyskownych
        "profit_factor": round(sum(wins) / abs(sum(losses)), 3) if losses and sum(losses) != 0 else float("nan"),  # zyski / straty
        "avg_trade": round(sum(net) / len(net), 2) if net else float("nan"),  # średni wynik
        "total_fees": round(sum(t.fees for t in trades), 2),  # suma prowizji
        "total_funding": round(sum(t.funding for t in trades), 2),  # suma fundingu
        "exposure": round(float((position != 0).mean()), 3),  # odsetek czasu z otwartą pozycją
        "stops": sum(t.exit_reason == "stop" for t in trades),  # wyjścia na stopie
        "takes": sum(t.exit_reason == "take" for t in trades),  # wyjścia na take-profit
    }


def buy_and_hold(close: pd.Series, capital: float) -> dict[str, float]:  # benchmark: kup na starcie, trzymaj do końca
    return equity_metrics(capital * close / close.iloc[0], capital)  # krzywa kapitału = cena przeskalowana do kapitału