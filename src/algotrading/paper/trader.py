"""Paper trading na żywo dla wielu kont: stop/TP i funding co minutę, decyzje co 1h, opcjonalny filtr agenta LLM."""

import logging  # komunikaty
from datetime import datetime, timedelta, timezone  # czas
from typing import Any  # słowniki z wierszami bazy
from uuid import UUID  # typ identyfikatora uruchomienia
import psycopg  # typ połączenia (do adnotacji)
from psycopg.rows import dict_row  # wiersze jako słowniki
from psycopg.types.json import Jsonb  # zapis do jsonb

from algotrading.agents.context import build_context  # kontekst agenta
from algotrading.agents.decision_agent import evaluate_signal  # agent decyzyjny
from algotrading.backtest.data import attach_regime, load_bars  # te same dane co w backteście
from algotrading.backtest.strategies import STRATEGIES  # te same strategie co w backteście
from algotrading.core.app_config import AppConfig, BacktestConfig, PaperAccountConfig, load_app_config  # konfiguracja
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.risk.risk_manager import AccountState, Proposal, RiskLimits, evaluate  # risk manager

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "paper_trader"  # nazwa zadania
BARS_LOOKBACK = timedelta(days=3)  # historia 1h do decyzji


def ensure_account(conn: psycopg.Connection, acc: PaperAccountConfig) -> str:  # ZMIANA: konto z listy kont
    conn.execute(
        """
        INSERT INTO paper.accounts (account_id, strategy, initial_capital, cash, peak_equity)
        VALUES (%s, %s, %s, %s, %s) ON CONFLICT (account_id) DO NOTHING
        """,
        (acc.account_id, acc.strategy, acc.initial_capital, acc.initial_capital, acc.initial_capital),  # nowe konto
    )
    conn.execute("SELECT 1 FROM paper.accounts WHERE account_id = %s FOR UPDATE", (acc.account_id,))  # blokada konta
    return acc.account_id  # identyfikator


def latest_price(conn: psycopg.Connection, symbol: str) -> tuple[float, datetime] | None:  # bez zmian
    row = conn.execute(
        "SELECT close, open_time + interval '1 minute' FROM silver.klines WHERE symbol = %s AND interval = '1m' ORDER BY open_time DESC LIMIT 1",
        (symbol,),
    ).fetchone()  # najnowsza świeca 1m
    return (float(row[0]), row[1]) if row else None  # (cena, koniec świecy)


def get_open_position(conn: psycopg.Connection, account_id: str, symbol: str) -> dict[str, Any] | None:  # bez zmian
    with conn.cursor(row_factory=dict_row) as cur:  # wiersz jako słownik
        return cur.execute(
            "SELECT * FROM paper.positions WHERE account_id = %s AND symbol = %s AND status = 'open'", (account_id, symbol),
        ).fetchone()  # otwarta pozycja albo None


def apply_funding(conn: psycopg.Connection, pos: dict[str, Any], price: float, now: datetime) -> None:  # bez zmian
    rows = conn.execute(
        "SELECT funding_time, funding_rate FROM silver.funding_rates WHERE symbol = %s AND funding_time > %s AND funding_time <= %s ORDER BY funding_time",
        (pos["symbol"], pos["funding_until"], now),
    ).fetchall()  # nowe naliczenia
    if not rows:  # brak
        return  # koniec
    received = -sum(pos["side"] * pos["qty"] * price * float(rate) for _, rate in rows)  # long płaci przy dodatniej stawce
    conn.execute("UPDATE paper.positions SET funding = funding + %s, funding_until = %s WHERE position_id = %s",
                 (received, rows[-1][0], pos["position_id"]))  # zapis na pozycji
    conn.execute("UPDATE paper.accounts SET cash = cash + %s WHERE account_id = %s", (received, pos["account_id"]))  # gotówka
    pos["funding"] += received  # kopia w pamięci


def close_position(conn: psycopg.Connection, pos: dict[str, Any], raw_price: float, when: datetime, reason: str, bt: BacktestConfig) -> None:  # bez zmian
    side, qty = pos["side"], pos["qty"]  # skróty
    exit_price = raw_price * (1 - bt.slippage_bps / 10_000 * side)  # poślizg
    fee = qty * exit_price * bt.taker_fee  # prowizja
    gross = side * qty * (exit_price - pos["entry_price"])  # wynik z ceny
    fees = pos["fees"] + fee  # suma prowizji
    net = gross - fees + pos["funding"]  # netto
    conn.execute(
        "UPDATE paper.positions SET status = 'closed', exit_time = %s, exit_price = %s, exit_reason = %s, fees = %s, net_pnl = %s WHERE position_id = %s",
        (when, exit_price, reason, fees, net, pos["position_id"]),
    )  # zamknięcie
    conn.execute("UPDATE paper.accounts SET cash = cash + %s WHERE account_id = %s", (gross - fee, pos["account_id"]))  # realizacja
    log.info("[%s] %s: ZAMKNIĘTO %s (%s) po %.2f, netto %.2f", pos["account_id"], pos["symbol"],
             "long" if side == 1 else "short", reason, exit_price, net)  # komunikat


def check_stops(conn: psycopg.Connection, pos: dict[str, Any], bt: BacktestConfig) -> None:  # bez zmian
    candles = conn.execute(
        "SELECT open_time, open, high, low FROM silver.klines WHERE symbol = %s AND interval = '1m' AND open_time >= %s ORDER BY open_time",
        (pos["symbol"], pos["checked_until"]),
    ).fetchall()  # świece od ostatniego sprawdzenia
    side, stop, take = pos["side"], pos["stop_price"], pos["take_price"]  # skróty
    for open_time, o, h, l in candles:  # po kolei
        o, h, l = float(o), float(h), float(l)  # Decimal -> float
        hit = None  # (cena, powód)
        if side == 1 and l <= stop:  # long: stop
            hit = (min(o, stop), "stop")
        elif side == 1 and h >= take:  # long: cel
            hit = (max(o, take), "take")
        elif side == -1 and h >= stop:  # short: stop
            hit = (max(o, stop), "stop")
        elif side == -1 and l <= take:  # short: cel
            hit = (min(o, take), "take")
        if hit:  # dotknięty poziom
            close_position(conn, pos, hit[0], open_time, hit[1], bt)  # zamknięcie
            return  # koniec
    if candles:  # pozycja przetrwała
        conn.execute("UPDATE paper.positions SET checked_until = %s WHERE position_id = %s",
                     (candles[-1][0] + timedelta(minutes=1), pos["position_id"]))  # dokąd sprawdzono


def account_snapshot(conn: psycopg.Connection, account_id: str) -> dict[str, float]:  # bez zmian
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
    ).fetchone()  # stan konta
    cash, unrealized, notional, count = float(row[0]), float(row[1]), float(row[2]), int(row[3])  # rozpakowanie
    return {"cash": cash, "unrealized": unrealized, "equity": cash + unrealized, "open_notional": notional, "open_positions": count}


def guard_and_snapshot(conn: psycopg.Connection, account_id: str, limits: RiskLimits) -> dict[str, Any]:  # bez zmian
    snap = account_snapshot(conn, account_id)  # stan
    peak, halted, reason = conn.execute(
        "SELECT peak_equity, halted, halt_reason FROM paper.accounts WHERE account_id = %s", (account_id,),
    ).fetchone()  # kill switch
    peak = max(peak, snap["equity"])  # szczyt
    if not halted and snap["equity"] <= peak * (1 - limits.max_drawdown_halt):  # obsunięcie ponad limit
        halted, reason = True, f"obsunięcie {snap['equity'] / peak - 1:.2%} przekroczyło limit {limits.max_drawdown_halt:.0%}"
        log.error("KILL SWITCH konta %s: %s", account_id, reason)  # komunikat
    conn.execute("UPDATE paper.accounts SET peak_equity = %s, halted = %s, halt_reason = %s, updated_at = now() WHERE account_id = %s",
                 (peak, halted, reason, account_id))  # zapis
    conn.execute(
        """
        INSERT INTO paper.equity (account_id, ts, equity, cash, unrealized, open_positions)
        VALUES (%s, date_trunc('minute', now()), %s, %s, %s, %s)
        ON CONFLICT (account_id, ts) DO UPDATE SET equity = EXCLUDED.equity, cash = EXCLUDED.cash,
            unrealized = EXCLUDED.unrealized, open_positions = EXCLUDED.open_positions
        """,
        (account_id, snap["equity"], snap["cash"], snap["unrealized"], snap["open_positions"]),
    )  # krzywa kapitału
    day_start = conn.execute(
        "SELECT equity FROM paper.equity WHERE account_id = %s AND ts >= date_trunc('day', now(), 'UTC') ORDER BY ts LIMIT 1",
        (account_id,),
    ).fetchone()  # pierwszy zapis dnia
    snap["daily_return"] = snap["equity"] / float(day_start[0]) - 1 if day_start else 0.0  # wynik dnia
    snap["halted"] = halted  # kill switch
    return snap  # stan z kontrolami


def reentry_blocked(conn: psycopg.Connection, account_id: str, symbol: str, side: int) -> bool:  # bez zmian
    last = conn.execute(
        "SELECT side, exit_reason, exit_time FROM paper.positions WHERE account_id = %s AND symbol = %s AND status = 'closed' ORDER BY exit_time DESC LIMIT 1",
        (account_id, symbol),
    ).fetchone()  # ostatnia zamknięta pozycja
    if not last or last[0] != side or last[1] not in ("stop", "take"):  # nie dotyczy
        return False  # brak blokady
    reset = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM paper.decisions WHERE account_id = %s AND symbol = %s AND decided_at > %s AND desired_side <> %s)",
        (account_id, symbol, last[2], side),
    ).fetchone()[0]  # czy sygnał się zmienił
    return not reset  # blokada do zmiany sygnału


def decide(  # ZMIANA: konto z konfiguracji + opcjonalny filtr agenta
    conn: psycopg.Connection, app: AppConfig, acc: PaperAccountConfig, symbol: str,
    limits: RiskLimits, guard: dict[str, Any], counters: RunCounters,
) -> None:
    bt, account_id = app.backtest, acc.account_id  # skróty
    now = datetime.now(timezone.utc)  # bieżący czas
    bars = load_bars(conn, symbol, now - BARS_LOOKBACK, None)  # świece 1h z cechami
    if bars.empty:  # brak danych
        return  # nic do zrobienia
    bar_time = bars.index[-1].to_pydatetime()  # ostatnia pełna świeca
    last_bar = conn.execute("SELECT max(bar) FROM paper.decisions WHERE account_id = %s AND symbol = %s",
                            (account_id, symbol)).fetchone()[0]  # ostatnia decyzja
    if last_bar is not None and bar_time <= last_bar:  # brak nowej świecy
        return  # decyzja już była

    bars = attach_regime(conn, bars, symbol, bt.regime_timeframe)  # reżim
    desired = int(STRATEGIES[acc.strategy](bars).iloc[-1])  # sygnał strategii
    last = bars.iloc[-1]  # cechy ostatniej świecy
    regime = last["regime_trend"] if isinstance(last["regime_trend"], str) else None  # reżim albo brak
    quote = latest_price(conn, symbol)  # cena
    if quote is None:  # brak ceny
        return  # nic do zrobienia
    price, price_time = quote  # rozpakowanie
    data_age = (now - price_time).total_seconds() / 60  # wiek danych
    pos = get_open_position(conn, account_id, symbol)  # obecna pozycja
    current = pos["side"] if pos else 0  # obecny kierunek
    context: dict[str, Any] = {
        "close_1h": float(last["close"]), "ema_20": float(last["ema_20"]), "ema_50": float(last["ema_50"]),
        "atr_14": float(last["atr_14"]), "regime_trend": regime, "price": price, "data_age_min": round(data_age, 2),
    }  # dane wejściowe decyzji
    action, approved, reasons, agent_call_id = "hold", None, [], None  # domyślnie bez zmian

    if desired != current:  # strategia chce zmiany
        if pos:  # zamknięcie - zawsze dozwolone, bez risk managera i bez agenta
            close_position(conn, pos, price, price_time, "signal", bt)  # wyjście
            action = "close"  # zapis akcji
        if desired != 0:  # propozycja nowej pozycji
            snap = account_snapshot(conn, account_id)  # stan po zamknięciu
            entry = price * (1 + bt.slippage_bps / 10_000 * desired)  # cena wejścia z poślizgiem
            atr = float(last["atr_14"])  # ATR
            state = AccountState(
                equity=snap["equity"], open_notional=snap["open_notional"], open_positions=snap["open_positions"],
                has_position=get_open_position(conn, account_id, symbol) is not None, halted=guard["halted"],
                daily_return=guard["daily_return"], data_age_minutes=data_age,
                reentry_blocked=reentry_blocked(conn, account_id, symbol, desired),
            )  # stan dla risk managera
            verdict = evaluate(Proposal(symbol, desired, entry, atr, regime), state, limits, bt.atr_stop_mult, bt.atr_take_mult)  # 1. risk manager
            approved, reasons, qty = verdict.approved, list(verdict.reasons), verdict.qty  # werdykt

            if approved and acc.use_agent:  # 2. agent - TYLKO gdy risk manager dopuszcza transakcję
                if not app.agent.enabled:  # agent wyłączony w konfiguracji
                    approved, reasons = False, ["agent wyłączony w konfiguracji - konto agenta nie otwiera pozycji"]
                else:  # pytamy agenta
                    agent_ctx = build_context(conn, account_id, symbol, desired, entry, atr, verdict.stop, verdict.take, now)  # kontekst
                    result = evaluate_signal(conn, app.agent, account_id, symbol, bar_time, desired, agent_ctx)  # decyzja agenta
                    agent_call_id = result.call_id  # powiązanie decyzji z wywołaniem
                    context["agent"] = {"decision": result.decision.decision, "size_factor": result.decision.size_factor,
                                        "confidence": result.decision.confidence, "ok": result.ok}  # skrót w kontekście
                    if result.decision.decision == "reject":  # agent odrzucił
                        approved, reasons = False, [f"agent odrzucił: {result.decision.reasoning}"]
                    else:  # zatwierdził lub zmniejszył
                        qty *= result.decision.size_factor  # agent może TYLKO zmniejszyć wielkość (mnożnik <= 1)
                        if result.decision.decision == "reduce":  # informacja o redukcji
                            reasons.append(f"agent zmniejszył pozycję x{result.decision.size_factor:.2f}: {result.decision.reasoning}")
                        if qty * entry < limits.min_notional:  # po redukcji za mała
                            approved = False  # odrzucenie
                            reasons.append(f"za mała pozycja po redukcji agenta: {qty * entry:.2f} USDT")

            if approved:  # 3. wykonanie
                fee = qty * entry * bt.taker_fee  # prowizja
                conn.execute(
                    """
                    INSERT INTO paper.positions (account_id, symbol, side, qty, entry_time, entry_price,
                        stop_price, take_price, checked_until, funding_until, fees)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (account_id, symbol, desired, qty, price_time, entry, verdict.stop, verdict.take, price_time, price_time, fee),
                )  # nowa pozycja
                conn.execute("UPDATE paper.accounts SET cash = cash - %s WHERE account_id = %s", (fee, account_id))  # prowizja
                action = "flip" if action == "close" else "open"  # akcja
                log.info("[%s] %s: OTWARTO %s %.6f po %.2f (stop %.2f, cel %.2f)", account_id, symbol,
                         "long" if desired == 1 else "short", qty, entry, verdict.stop, verdict.take)  # komunikat
            else:  # odrzucono
                if action == "hold":  # nic innego się nie stało
                    action = "rejected"  # zapis
                log.info("[%s] %s: ODRZUCONO %s: %s", account_id, symbol, "long" if desired == 1 else "short", "; ".join(reasons))  # powody

    conn.execute(
        """
        INSERT INTO paper.decisions (account_id, symbol, bar, current_side, desired_side, action, approved, reasons, context, agent_call_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (account_id, symbol, bar_time, current, desired, action, approved, reasons, Jsonb(context), agent_call_id),
    )  # zapis decyzji
    counters.rows_written += 1  # licznik


def run() -> RunCounters:  # ZMIANA: pętla po kontach, każde konto we własnej transakcji
    app = load_app_config()  # konfiguracja
    limits = RiskLimits(**app.risk.model_dump())  # limity

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        for acc in app.paper.accounts:  # każde konto osobno
            with conn.transaction():  # błąd jednego konta nie cofa zmian drugiego
                account_id = ensure_account(conn, acc)  # konto (zablokowane)
                for symbol in app.binance.symbols:  # 1. otwarte pozycje: funding, stop/TP
                    pos = get_open_position(conn, account_id, symbol)  # pozycja
                    quote = latest_price(conn, symbol)  # cena
                    if pos and quote:  # jest co sprawdzać
                        apply_funding(conn, pos, quote[0], quote[1])  # funding
                        check_stops(conn, pos, app.backtest)  # stop/TP
                guard = guard_and_snapshot(conn, account_id, limits)  # 2. kill switch i kapitał
                for symbol in app.binance.symbols:  # 3. decyzje
                    decide(conn, app, acc, symbol, limits, guard, counters)  # decyzja
                guard_and_snapshot(conn, account_id, limits)  # 4. stan po decyzjach

    return run_job(JOB_NAME, {"accounts": [a.account_id for a in app.paper.accounts]}, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start