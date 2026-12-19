"""Paper trading na żywo dla wielu kont: stop/TP i funding co minutę, decyzje co 1h, opcjonalny filtr agenta LLM."""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from algotrading.agents.context import build_context
from algotrading.agents.decision_agent import evaluate_signal
from algotrading.backtest.data import attach_regime, load_bars
from algotrading.backtest.strategies import STRATEGIES
from algotrading.core.app_config import AppConfig, BacktestConfig, PaperAccountConfig, load_app_config
from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters
from algotrading.risk.risk_manager import AccountState, Proposal, RiskLimits, evaluate

log = logging.getLogger(__name__)

JOB_NAME = "paper_trader"
BARS_LOOKBACK = timedelta(days=3)


def ensure_account(conn: psycopg.Connection, acc: PaperAccountConfig) -> str:
    conn.execute(
        """
        INSERT INTO paper.accounts (account_id, strategy, initial_capital, cash, peak_equity)
        VALUES (%s, %s, %s, %s, %s) ON CONFLICT (account_id) DO NOTHING
        """,
        (acc.account_id, acc.strategy, acc.initial_capital, acc.initial_capital, acc.initial_capital),
    )
    conn.execute("SELECT 1 FROM paper.accounts WHERE account_id = %s FOR UPDATE", (acc.account_id,))
    return acc.account_id


def latest_price(conn: psycopg.Connection, symbol: str) -> tuple[float, datetime] | None:
    row = conn.execute(
        "SELECT close, open_time + interval '1 minute' FROM silver.klines WHERE symbol = %s AND interval = '1m' ORDER BY open_time DESC LIMIT 1",
        (symbol,),
    ).fetchone()
    return (float(row[0]), row[1]) if row else None


def get_open_position(conn: psycopg.Connection, account_id: str, symbol: str) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            "SELECT * FROM paper.positions WHERE account_id = %s AND symbol = %s AND status = 'open'", (account_id, symbol),
        ).fetchone()


def apply_funding(conn: psycopg.Connection, pos: dict[str, Any], price: float, now: datetime) -> None:
    rows = conn.execute(
        "SELECT funding_time, funding_rate FROM silver.funding_rates WHERE symbol = %s AND funding_time > %s AND funding_time <= %s ORDER BY funding_time",
        (pos["symbol"], pos["funding_until"], now),
    ).fetchall()
    if not rows:
        return
    received = -sum(pos["side"] * pos["qty"] * price * float(rate) for _, rate in rows)
    conn.execute("UPDATE paper.positions SET funding = funding + %s, funding_until = %s WHERE position_id = %s",
                 (received, rows[-1][0], pos["position_id"]))
    conn.execute("UPDATE paper.accounts SET cash = cash + %s WHERE account_id = %s", (received, pos["account_id"]))
    pos["funding"] += received


def close_position(conn: psycopg.Connection, pos: dict[str, Any], raw_price: float, when: datetime, reason: str, bt: BacktestConfig) -> None:
    side, qty = pos["side"], pos["qty"]
    exit_price = raw_price * (1 - bt.slippage_bps / 10_000 * side)
    fee = qty * exit_price * bt.taker_fee
    gross = side * qty * (exit_price - pos["entry_price"])
    fees = pos["fees"] + fee
    net = gross - fees + pos["funding"]
    conn.execute(
        "UPDATE paper.positions SET status = 'closed', exit_time = %s, exit_price = %s, exit_reason = %s, fees = %s, net_pnl = %s WHERE position_id = %s",
        (when, exit_price, reason, fees, net, pos["position_id"]),
    )
    conn.execute("UPDATE paper.accounts SET cash = cash + %s WHERE account_id = %s", (gross - fee, pos["account_id"]))
    log.info("[%s] %s: ZAMKNIĘTO %s (%s) po %.2f, netto %.2f", pos["account_id"], pos["symbol"],
             "long" if side == 1 else "short", reason, exit_price, net)


def check_stops(conn: psycopg.Connection, pos: dict[str, Any], bt: BacktestConfig) -> None:
    candles = conn.execute(
        "SELECT open_time, open, high, low FROM silver.klines WHERE symbol = %s AND interval = '1m' AND open_time >= %s ORDER BY open_time",
        (pos["symbol"], pos["checked_until"]),
    ).fetchall()
    side, stop, take = pos["side"], pos["stop_price"], pos["take_price"]
    for open_time, o, h, l in candles:
        o, h, l = float(o), float(h), float(l)
        hit = None
        if side == 1 and l <= stop:
            hit = (min(o, stop), "stop")
        elif side == 1 and h >= take:
            hit = (max(o, take), "take")
        elif side == -1 and h >= stop:
            hit = (max(o, stop), "stop")
        elif side == -1 and l <= take:
            hit = (min(o, take), "take")
        if hit:
            close_position(conn, pos, hit[0], open_time, hit[1], bt)
            return
    if candles:
        conn.execute("UPDATE paper.positions SET checked_until = %s WHERE position_id = %s",
                     (candles[-1][0] + timedelta(minutes=1), pos["position_id"]))


def account_snapshot(conn: psycopg.Connection, account_id: str) -> dict[str, float]:
    row = conn.execute(
        """
        SELECT a.cash,
               coalesce(sum(p.side * p.qty * (lp.close::float8 - p.entry_price)), 0),
               coalesce(sum(p.qty * lp.close::float8), 0),
               count(p.position_id)
        FROM paper.accounts AS a
        LEFT JOIN paper.positions AS p ON p.account_id = a.account_id AND p.status = 'open'
        LEFT JOIN LATERAL (SELECT close FROM silver.klines k WHERE k.symbol = p.symbol AND k.interval = '1m'
                           ORDER BY k.open_time DESC LIMIT 1) AS lp ON true
        WHERE a.account_id = %s GROUP BY a.cash
        """,
        (account_id,),
    ).fetchone()
    cash, unrealized, notional, count = float(row[0]), float(row[1]), float(row[2]), int(row[3])
    return {"cash": cash, "unrealized": unrealized, "equity": cash + unrealized, "open_notional": notional, "open_positions": count}


def guard_and_snapshot(conn: psycopg.Connection, account_id: str, limits: RiskLimits) -> dict[str, Any]:
    snap = account_snapshot(conn, account_id)
    peak, halted, reason = conn.execute(
        "SELECT peak_equity, halted, halt_reason FROM paper.accounts WHERE account_id = %s", (account_id,),
    ).fetchone()
    peak = max(peak, snap["equity"])
    if not halted and snap["equity"] <= peak * (1 - limits.max_drawdown_halt):
        halted, reason = True, f"obsunięcie {snap['equity'] / peak - 1:.2%} przekroczyło limit {limits.max_drawdown_halt:.0%}"
        log.error("KILL SWITCH konta %s: %s", account_id, reason)
    conn.execute("UPDATE paper.accounts SET peak_equity = %s, halted = %s, halt_reason = %s, updated_at = now() WHERE account_id = %s",
                 (peak, halted, reason, account_id))
    conn.execute(
        """
        INSERT INTO paper.equity (account_id, ts, equity, cash, unrealized, open_positions)
        VALUES (%s, date_trunc('minute', now()), %s, %s, %s, %s)
        ON CONFLICT (account_id, ts) DO UPDATE SET equity = EXCLUDED.equity, cash = EXCLUDED.cash,
            unrealized = EXCLUDED.unrealized, open_positions = EXCLUDED.open_positions
        """,
        (account_id, snap["equity"], snap["cash"], snap["unrealized"], snap["open_positions"]),
    )
    day_start = conn.execute(
        "SELECT equity FROM paper.equity WHERE account_id = %s AND ts >= date_trunc('day', now(), 'UTC') ORDER BY ts LIMIT 1",
        (account_id,),
    ).fetchone()
    snap["daily_return"] = snap["equity"] / float(day_start[0]) - 1 if day_start else 0.0
    snap["halted"] = halted
    return snap


def reentry_blocked(conn: psycopg.Connection, account_id: str, symbol: str, side: int) -> bool:
    last = conn.execute(
        "SELECT side, exit_reason, exit_time FROM paper.positions WHERE account_id = %s AND symbol = %s AND status = 'closed' ORDER BY exit_time DESC LIMIT 1",
        (account_id, symbol),
    ).fetchone()
    if not last or last[0] != side or last[1] not in ("stop", "take"):
        return False
    reset = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM paper.decisions WHERE account_id = %s AND symbol = %s AND decided_at > %s AND desired_side <> %s)",
        (account_id, symbol, last[2], side),
    ).fetchone()[0]
    return not reset


def decide(
    conn: psycopg.Connection, app: AppConfig, acc: PaperAccountConfig, symbol: str,
    limits: RiskLimits, guard: dict[str, Any], counters: RunCounters,
) -> None:
    bt, account_id = app.backtest, acc.account_id
    now = datetime.now(timezone.utc)
    bars = load_bars(conn, symbol, now - BARS_LOOKBACK, None)
    if bars.empty:
        return
    bar_time = bars.index[-1].to_pydatetime()
    last_bar = conn.execute("SELECT max(bar) FROM paper.decisions WHERE account_id = %s AND symbol = %s",
                            (account_id, symbol)).fetchone()[0]
    if last_bar is not None and bar_time <= last_bar:
        return

    bars = attach_regime(conn, bars, symbol, bt.regime_timeframe)
    desired = int(STRATEGIES[acc.strategy](bars).iloc[-1])
    last = bars.iloc[-1]
    regime = last["regime_trend"] if isinstance(last["regime_trend"], str) else None
    quote = latest_price(conn, symbol)
    if quote is None:
        return
    price, price_time = quote
    data_age = (now - price_time).total_seconds() / 60
    pos = get_open_position(conn, account_id, symbol)
    current = pos["side"] if pos else 0
    context: dict[str, Any] = {
        "close_1h": float(last["close"]), "ema_20": float(last["ema_20"]), "ema_50": float(last["ema_50"]),
        "atr_14": float(last["atr_14"]), "regime_trend": regime, "price": price, "data_age_min": round(data_age, 2),
    }
    action, approved, reasons, agent_call_id = "hold", None, [], None

    if desired != current:
        if pos:
            close_position(conn, pos, price, price_time, "signal", bt)
            action = "close"
        if desired != 0:
            snap = account_snapshot(conn, account_id)
            entry = price * (1 + bt.slippage_bps / 10_000 * desired)
            atr = float(last["atr_14"])
            state = AccountState(
                equity=snap["equity"], open_notional=snap["open_notional"], open_positions=snap["open_positions"],
                has_position=get_open_position(conn, account_id, symbol) is not None, halted=guard["halted"],
                daily_return=guard["daily_return"], data_age_minutes=data_age,
                reentry_blocked=reentry_blocked(conn, account_id, symbol, desired),
            )
            verdict = evaluate(Proposal(symbol, desired, entry, atr, regime), state, limits, bt.atr_stop_mult, bt.atr_take_mult)
            approved, reasons, qty = verdict.approved, list(verdict.reasons), verdict.qty

            if approved and acc.use_agent:
                if not app.agent.enabled:
                    approved, reasons = False, ["agent wyłączony w konfiguracji - konto agenta nie otwiera pozycji"]
                else:
                    agent_ctx = build_context(conn, account_id, symbol, desired, entry, atr, verdict.stop, verdict.take, now)
                    result = evaluate_signal(conn, app.agent, account_id, symbol, bar_time, desired, agent_ctx)
                    agent_call_id = result.call_id
                    context["agent"] = {"decision": result.decision.decision, "size_factor": result.decision.size_factor,
                                        "confidence": result.decision.confidence, "ok": result.ok}
                    if result.decision.decision == "reject":
                        approved, reasons = False, [f"agent odrzucił: {result.decision.reasoning}"]
                    else:
                        qty *= result.decision.size_factor
                        if result.decision.decision == "reduce":
                            reasons.append(f"agent zmniejszył pozycję x{result.decision.size_factor:.2f}: {result.decision.reasoning}")
                        if qty * entry < limits.min_notional:
                            approved = False
                            reasons.append(f"za mała pozycja po redukcji agenta: {qty * entry:.2f} USDT")

            if approved:
                fee = qty * entry * bt.taker_fee
                conn.execute(
                    """
                    INSERT INTO paper.positions (account_id, symbol, side, qty, entry_time, entry_price,
                        stop_price, take_price, checked_until, funding_until, fees)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (account_id, symbol, desired, qty, price_time, entry, verdict.stop, verdict.take, price_time, price_time, fee),
                )
                conn.execute("UPDATE paper.accounts SET cash = cash - %s WHERE account_id = %s", (fee, account_id))
                action = "flip" if action == "close" else "open"
                log.info("[%s] %s: OTWARTO %s %.6f po %.2f (stop %.2f, cel %.2f)", account_id, symbol,
                         "long" if desired == 1 else "short", qty, entry, verdict.stop, verdict.take)
            else:
                if action == "hold":
                    action = "rejected"
                log.info("[%s] %s: ODRZUCONO %s: %s", account_id, symbol, "long" if desired == 1 else "short", "; ".join(reasons))

    conn.execute(
        """
        INSERT INTO paper.decisions (account_id, symbol, bar, current_side, desired_side, action, approved, reasons, context, agent_call_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (account_id, symbol, bar_time, current, desired, action, approved, reasons, Jsonb(context), agent_call_id),
    )
    counters.rows_written += 1


def run() -> RunCounters:
    app = load_app_config()
    limits = RiskLimits(**app.risk.model_dump())

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        for acc in app.paper.accounts:
            with conn.transaction():
                account_id = ensure_account(conn, acc)
                for symbol in app.binance.symbols:
                    pos = get_open_position(conn, account_id, symbol)
                    quote = latest_price(conn, symbol)
                    if pos and quote:
                        apply_funding(conn, pos, quote[0], quote[1])
                        check_stops(conn, pos, app.backtest)
                guard = guard_and_snapshot(conn, account_id, limits)
                for symbol in app.binance.symbols:
                    decide(conn, app, acc, symbol, limits, guard, counters)
                guard_and_snapshot(conn, account_id, limits)

    return run_job(JOB_NAME, {"accounts": [a.account_id for a in app.paper.accounts]}, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
