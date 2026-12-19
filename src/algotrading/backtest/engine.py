"""Silnik backtestu: wykonanie na otwarciu kolejnej świecy, stopy wewnątrz świecy, prowizje, poślizg, funding."""

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from algotrading.core.app_config import BacktestConfig

HOUR_NS = 3_600_000_000_000


@dataclass
class Trade:
    side: int
    entry_time: pd.Timestamp
    entry_price: float
    qty: float
    stop: float
    take: float
    fees: float = 0.0
    funding: float = 0.0
    exit_time: pd.Timestamp | None = None
    exit_price: float | None = None
    exit_reason: str | None = None

    @property
    def gross_pnl(self) -> float:
        return self.side * self.qty * (self.exit_price - self.entry_price)

    @property
    def net_pnl(self) -> float:
        return self.gross_pnl - self.fees + self.funding


@dataclass
class BacktestResult:
    trades: list[Trade] = field(default_factory=list)
    equity: pd.Series | None = None
    position: pd.Series | None = None


def simulate(bars: pd.DataFrame, desired: pd.Series, funding: pd.Series, cfg: BacktestConfig, capital: float) -> BacktestResult:
    slip = cfg.slippage_bps / 10_000
    times = bars.index
    t_ns = times.asi8
    o, h, l, c = (bars[k].to_numpy() for k in ("open", "high", "low", "close"))
    atr = bars["atr_14"].to_numpy()
    want_all = desired.to_numpy()
    f_ns, f_rate = funding.index.asi8, funding.to_numpy()
    fi = int(np.searchsorted(f_ns, t_ns[0], side="right"))

    cash = capital
    pos: Trade | None = None
    pending: int | None = None
    pending_atr = math.nan
    blocked = 0
    result = BacktestResult()
    equity, positions = [], []

    def close_pos(t: pd.Timestamp, price: float, reason: str) -> None:
        nonlocal cash, pos
        exit_price = price * (1 - slip * pos.side)
        fee = pos.qty * exit_price * cfg.taker_fee
        pos.fees += fee
        pos.exit_time, pos.exit_price, pos.exit_reason = t, exit_price, reason
        cash += pos.gross_pnl - fee
        result.trades.append(pos)
        pos = None

    def open_pos(t: pd.Timestamp, side: int, price: float, atr_value: float) -> None:
        nonlocal cash, pos
        stop_dist = cfg.atr_stop_mult * atr_value
        if not stop_dist > 0:
            return
        entry = price * (1 + slip * side)
        qty = cash * cfg.risk_per_trade / stop_dist
        qty = min(qty, cash * cfg.max_leverage / entry)
        fee = qty * entry * cfg.taker_fee
        cash -= fee
        pos = Trade(side, t, entry, qty, entry - side * stop_dist, entry + side * cfg.atr_take_mult * atr_value, fees=fee)

    for i, t in enumerate(times):
        if pending is not None:
            if pos is not None and pos.side != pending:
                close_pos(t, o[i], "signal")
            if pending != 0 and pos is None:
                open_pos(t, pending, o[i], pending_atr)
            pending = None

        if pos is not None:
            side = pos.side
            if side == 1 and l[i] <= pos.stop:
                close_pos(t, min(o[i], pos.stop), "stop")
            elif side == 1 and h[i] >= pos.take:
                close_pos(t, max(o[i], pos.take), "take")
            elif side == -1 and h[i] >= pos.stop:
                close_pos(t, max(o[i], pos.stop), "stop")
            elif side == -1 and l[i] <= pos.take:
                close_pos(t, min(o[i], pos.take), "take")
            if pos is None:
                blocked = side

        bar_end = t_ns[i] + HOUR_NS
        while fi < len(f_ns) and f_ns[fi] <= bar_end:
            if pos is not None:
                payment = pos.side * pos.qty * c[i] * f_rate[fi]
                cash -= payment
                pos.funding -= payment
            fi += 1

        unrealized = pos.side * pos.qty * (c[i] - pos.entry_price) if pos else 0.0
        equity.append(cash + unrealized)
        positions.append(pos.side if pos else 0)

        want = int(want_all[i])
        if blocked and want != blocked:
            blocked = 0
        if blocked and want == blocked:
            want = 0
        current = pos.side if pos else 0
        if want != current:
            pending, pending_atr = want, atr[i]

    if pos is not None:
        close_pos(times[-1], c[-1], "end")
        equity[-1] = cash

    result.equity = pd.Series(equity, index=times)
    result.position = pd.Series(positions, index=times)
    return result
