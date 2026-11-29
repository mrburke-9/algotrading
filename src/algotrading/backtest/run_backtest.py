"""Uruchomienie backtestu: symulacja każdego symbolu + portfel, zapis do schematu backtest."""

import logging  # komunikaty
from uuid import UUID  # typ identyfikatora

import pandas as pd  # szeregi czasowe
import psycopg  # typ połączenia (do adnotacji)
from psycopg.types.json import Jsonb  # zapis do jsonb

from algotrading.backtest.data import attach_regime, load_bars, load_funding  # dane
from algotrading.backtest.engine import BacktestResult, simulate  # silnik
from algotrading.backtest.metrics import buy_and_hold, equity_metrics, trade_metrics  # metryki
from algotrading.backtest.strategies import STRATEGIES  # strategie
from algotrading.core.app_config import load_app_config  # konfiguracja
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "backtest"  # nazwa zadania


def save_result(  # zapis wyniku jednego symbolu (albo portfela) do bazy
    conn: psycopg.Connection, run_id: UUID, strategy: str, params: dict, symbol: str,
    equity: pd.Series, metrics: dict, result: BacktestResult | None,
) -> None:
    backtest_id = conn.execute(  # nagłówek wyniku
        """
        INSERT INTO backtest.runs (run_id, strategy, params, symbol, period_start, period_end, metrics)
        VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING backtest_id
        """,
        (run_id, strategy, Jsonb(params), symbol, equity.index[0].to_pydatetime(),
         equity.index[-1].to_pydatetime(), Jsonb(metrics)),
    ).fetchone()[0]  # wygenerowany identyfikator
    with conn.cursor() as cur:  # zapis wsadowy
        if result is not None:  # transakcje (portfel ich nie ma - są w wynikach symboli)
            cur.executemany(  # wszystkie transakcje
                """
                INSERT INTO backtest.trades (backtest_id, trade_no, side, entry_time, entry_price, exit_time,
                    exit_price, qty, exit_reason, gross_pnl, fees, funding, net_pnl)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [(backtest_id, n, "long" if t.side == 1 else "short", t.entry_time.to_pydatetime(), t.entry_price,
                  t.exit_time.to_pydatetime(), t.exit_price, t.qty, t.exit_reason, t.gross_pnl, t.fees,
                  t.funding, t.net_pnl) for n, t in enumerate(result.trades, start=1)],  # numeracja od 1
            )
        position = result.position if result is not None else pd.Series(0, index=equity.index)  # portfel: bez pozycji
        cur.executemany(  # krzywa kapitału
            "INSERT INTO backtest.equity (backtest_id, ts, equity, position) VALUES (%s, %s, %s, %s)",
            [(backtest_id, ts.to_pydatetime(), float(eq), int(p)) for ts, eq, p in zip(equity.index, equity, position)],
        )


def run() -> RunCounters:  # backtest wszystkich symboli z konfiguracji
    app = load_app_config()  # konfiguracja
    cfg, symbols = app.backtest, app.binance.symbols  # parametry testu i symbole
    strategy = STRATEGIES[cfg.strategy]  # funkcja strategii (błędna nazwa = KeyError od razu)
    params = cfg.model_dump(mode="json")  # parametry jako słownik JSON (do zapisu)
    capital_each = cfg.initial_capital / len(symbols)  # równy podział kapitału

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        curves = {}  # krzywe kapitału symboli (do portfela)
        for symbol in symbols:  # każdy symbol osobno
            bars = load_bars(conn, symbol, cfg.start, cfg.end)  # świece z cechami
            bars = attach_regime(conn, bars, symbol, cfg.regime_timeframe)  # reżim znany w chwili decyzji
            result = simulate(bars, strategy(bars), load_funding(conn, symbol), cfg, capital_each)  # symulacja
            metrics = {  # komplet metryk
                **equity_metrics(result.equity, capital_each),  # z krzywej kapitału
                **trade_metrics(result.trades, result.position),  # z transakcji
                "benchmark_buy_and_hold": buy_and_hold(bars["close"], capital_each),  # porównanie
            }
            with conn.transaction():  # wynik symbolu zapisany w całości albo wcale
                save_result(conn, run_id, cfg.strategy, params, symbol, result.equity, metrics, result)  # zapis
            curves[symbol] = result.equity  # zapamiętanie krzywej
            counters.rows_fetched += len(bars)  # wczytane świece
            counters.rows_written += len(result.trades)  # zapisane transakcje
            bh = metrics["benchmark_buy_and_hold"]  # skrót
            log.info(  # podsumowanie symbolu
                "%s: zwrot %.1f%% (B&H %.1f%%), Sharpe %.2f (B&H %.2f), maxDD %.1f%% (B&H %.1f%%), transakcji %d, win %.0f%%",
                symbol, 100 * metrics["total_return"], 100 * bh["total_return"], metrics["sharpe"], bh["sharpe"],
                100 * metrics["max_drawdown"], 100 * bh["max_drawdown"], metrics["trades"], 100 * metrics["win_rate"],
            )

        portfolio = pd.concat(curves, axis=1).ffill().dropna().sum(axis=1)  # portfel: suma krzywych (wspólny okres)
        p_metrics = equity_metrics(portfolio, cfg.initial_capital)  # metryki portfela
        with conn.transaction():  # zapis portfela
            save_result(conn, run_id, cfg.strategy, params, "PORTFOLIO", portfolio, p_metrics, None)  # bez transakcji
        log.info(  # podsumowanie portfela
            "PORTFEL: zwrot %.1f%%, CAGR %.1f%%, Sharpe %.2f, maxDD %.1f%%",
            100 * p_metrics["total_return"], 100 * p_metrics["cagr"], p_metrics["sharpe"], 100 * p_metrics["max_drawdown"],
        )

    return run_job(JOB_NAME, params, work)  # wykonanie z rejestracją (parametry trafiają do meta.pipeline_runs)


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start