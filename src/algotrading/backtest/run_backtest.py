"""Uruchomienie backtestu: symulacja każdego symbolu + portfel, zapis do schematu backtest."""

import logging
from uuid import UUID

import pandas as pd
import psycopg
from psycopg.types.json import Jsonb

from algotrading.backtest.data import attach_regime, load_bars, load_funding
from algotrading.backtest.engine import BacktestResult, simulate
from algotrading.backtest.metrics import buy_and_hold, equity_metrics, trade_metrics
from algotrading.backtest.strategies import STRATEGIES
from algotrading.core.app_config import load_app_config
from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters

log = logging.getLogger(__name__)

JOB_NAME = "backtest"


def save_result(
    conn: psycopg.Connection, run_id: UUID, strategy: str, params: dict, symbol: str,
    equity: pd.Series, metrics: dict, result: BacktestResult | None,
) -> None:
    backtest_id = conn.execute(
        """
        INSERT INTO backtest.runs (run_id, strategy, params, symbol, period_start, period_end, metrics)
        VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING backtest_id
        """,
        (run_id, strategy, Jsonb(params), symbol, equity.index[0].to_pydatetime(),
         equity.index[-1].to_pydatetime(), Jsonb(metrics)),
    ).fetchone()[0]
    with conn.cursor() as cur:
        if result is not None:
            cur.executemany(
                """
                INSERT INTO backtest.trades (backtest_id, trade_no, side, entry_time, entry_price, exit_time,
                    exit_price, qty, exit_reason, gross_pnl, fees, funding, net_pnl)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [(backtest_id, n, "long" if t.side == 1 else "short", t.entry_time.to_pydatetime(), t.entry_price,
                  t.exit_time.to_pydatetime(), t.exit_price, t.qty, t.exit_reason, t.gross_pnl, t.fees,
                  t.funding, t.net_pnl) for n, t in enumerate(result.trades, start=1)],
            )
        position = result.position if result is not None else pd.Series(0, index=equity.index)
        cur.executemany(
            "INSERT INTO backtest.equity (backtest_id, ts, equity, position) VALUES (%s, %s, %s, %s)",
            [(backtest_id, ts.to_pydatetime(), float(eq), int(p)) for ts, eq, p in zip(equity.index, equity, position)],
        )


def run() -> RunCounters:
    app = load_app_config()
    cfg, symbols = app.backtest, app.binance.symbols
    strategy = STRATEGIES[cfg.strategy]
    params = cfg.model_dump(mode="json")
    capital_each = cfg.initial_capital / len(symbols)

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        curves = {}
        for symbol in symbols:
            bars = load_bars(conn, symbol, cfg.start, cfg.end)
            bars = attach_regime(conn, bars, symbol, cfg.regime_timeframe)
            result = simulate(bars, strategy(bars), load_funding(conn, symbol), cfg, capital_each)
            metrics = {
                **equity_metrics(result.equity, capital_each),
                **trade_metrics(result.trades, result.position),
                "benchmark_buy_and_hold": buy_and_hold(bars["close"], capital_each),
            }
            with conn.transaction():
                save_result(conn, run_id, cfg.strategy, params, symbol, result.equity, metrics, result)
            curves[symbol] = result.equity
            counters.rows_fetched += len(bars)
            counters.rows_written += len(result.trades)
            bh = metrics["benchmark_buy_and_hold"]
            log.info(
                "%s: zwrot %.1f%% (B&H %.1f%%), Sharpe %.2f (B&H %.2f), maxDD %.1f%% (B&H %.1f%%), transakcji %d, win %.0f%%",
                symbol, 100 * metrics["total_return"], 100 * bh["total_return"], metrics["sharpe"], bh["sharpe"],
                100 * metrics["max_drawdown"], 100 * bh["max_drawdown"], metrics["trades"], 100 * metrics["win_rate"],
            )

        portfolio = pd.concat(curves, axis=1).ffill().dropna().sum(axis=1)
        p_metrics = equity_metrics(portfolio, cfg.initial_capital)
        with conn.transaction():
            save_result(conn, run_id, cfg.strategy, params, "PORTFOLIO", portfolio, p_metrics, None)
        log.info(
            "PORTFEL: zwrot %.1f%%, CAGR %.1f%%, Sharpe %.2f, maxDD %.1f%%",
            100 * p_metrics["total_return"], 100 * p_metrics["cagr"], p_metrics["sharpe"], 100 * p_metrics["max_drawdown"],
        )

    return run_job(JOB_NAME, params, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
