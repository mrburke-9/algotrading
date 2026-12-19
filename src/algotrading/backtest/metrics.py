"""Metryki wyników backtestu i benchmark buy & hold."""

import math

import pandas as pd

from algotrading.backtest.engine import Trade

PERIODS_PER_YEAR = 24 * 365


def equity_metrics(equity: pd.Series, capital: float) -> dict[str, float]:
    rets = equity.pct_change().dropna()
    years = (equity.index[-1] - equity.index[0]).total_seconds() / (365 * 86400)
    final = float(equity.iloc[-1])
    std = float(rets.std())
    downside = float(rets[rets < 0].std())
    drawdown = equity / equity.cummax() - 1
    return {
        "final_equity": round(final, 2),
        "total_return": round(final / capital - 1, 4),
        "cagr": round((final / capital) ** (1 / years) - 1, 4) if years > 0 and final > 0 else float("nan"),
        "volatility": round(std * math.sqrt(PERIODS_PER_YEAR), 4),
        "sharpe": round(float(rets.mean()) / std * math.sqrt(PERIODS_PER_YEAR), 3) if std > 0 else float("nan"),
        "sortino": round(float(rets.mean()) / downside * math.sqrt(PERIODS_PER_YEAR), 3) if downside > 0 else float("nan"),
        "max_drawdown": round(float(drawdown.min()), 4),
    }


def trade_metrics(trades: list[Trade], position: pd.Series) -> dict[str, float]:
    net = [t.net_pnl for t in trades]
    wins = [x for x in net if x > 0]
    losses = [x for x in net if x <= 0]
    return {
        "trades": len(trades),
        "win_rate": round(len(wins) / len(net), 3) if net else float("nan"),
        "profit_factor": round(sum(wins) / abs(sum(losses)), 3) if losses and sum(losses) != 0 else float("nan"),
        "avg_trade": round(sum(net) / len(net), 2) if net else float("nan"),
        "total_fees": round(sum(t.fees for t in trades), 2),
        "total_funding": round(sum(t.funding for t in trades), 2),
        "exposure": round(float((position != 0).mean()), 3),
        "stops": sum(t.exit_reason == "stop" for t in trades),
        "takes": sum(t.exit_reason == "take" for t in trades),
    }


def buy_and_hold(close: pd.Series, capital: float) -> dict[str, float]:
    return equity_metrics(capital * close / close.iloc[0], capital)
