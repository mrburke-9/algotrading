"""Paper trading na żywo: stop/TP i funding co minutę, decyzje strategii co 1h przez risk manager, pełny zapis stanu."""

import logging  # komunikaty
from datetime import datetime, timedelta, timezone  # czas
from typing import Any  # słowniki z wierszami bazy
from uuid import UUID  # typ identyfikatora uruchomienia

import pandas as pd  # wartości puste w danych
import psycopg  # typ połączenia (do adnotacji)
from psycopg.rows import dict_row  # wiersze jako słowniki (czytelniejszy kod)
from psycopg.types.json import Jsonb  # zapis do jsonb

from algotrading.backtest.data import attach_regime, load_bars  # TE SAME dane co w backteście
from algotrading.backtest.strategies import STRATEGIES  # TE SAME strategie co w backteście
from algotrading.core.app_config import AppConfig, BacktestConfig, load_app_config  # konfiguracja
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.risk.risk_manager import AccountState, Proposal, RiskLimits, evaluate  # risk manager

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "paper_trader"  # nazwa zadania
BARS_LOOKBACK = timedelta(days=3)  # ile historii 1h wczytać do decyzji (EMA są już policzone w gold)


def ensure_account(conn: psycopg.Connection, app: AppConfig) -> str:  # tworzy konto przy pierwszym uruchomieniu i je blokuje
    p = app.paper  # skrót
    conn.execute(  # utworzenie, jeśli nie istnieje
        """
        INSERT INTO paper.accounts (account_id, strategy, initial_capital, cash, peak_equity)
        VALUES (%s, %s, %s, %s, %s) ON CONFLICT (account_id) DO NOTHING
        """,
        (p.account_id, p.strategy, p.initial_capital, p.initial_capital, p.initial_capital),  # gotówka i szczyt = kapitał startowy
    )
    conn.execute("SELECT 1 FROM paper.accounts WHERE account_id = %s FOR UPDATE", (p.account_id,))  # blokada wiersza do końca transakcji
    return p.account_id  # identyfikator konta


def latest_price(conn: psycopg.Connection, symbol: str) -> tuple[float, datetime] | None:  # ostatnia cena i moment jej aktualności
    row = conn.execute(  # najnowsza zamknięta świeca 1m
        """
        SELECT close, open_time + interval '1 minute' FROM silver.klines
        WHERE symbol = %s AND interval = '1m' ORDER BY open_time DESC LIMIT 1
        """,
        (symbol,),
    ).fetchone()  # jeden wiersz
    return (float(row[0]), row[1]) if row else None  # (cena zamknięcia, koniec świecy)


def get_open_position(conn: psycopg.Connection, account_id: str, symbol: str) -> dict[str, Any] | None:  # otwarta pozycja symbolu
    with conn.cursor(row_factory=dict_row) as cur:  # wiersz jako słownik
        return cur.execute(  # maks. jedna (gwarantuje indeks unikalny)
            "SELECT * FROM paper.positions WHERE account_id = %s AND symbol = %s AND status = 'open'",
            (account_id, symbol),
        ).fetchone()  # słownik albo None


def apply_funding(conn: psycopg.Connection, pos: dict[str, Any], price: float, now: datetime) -> None:  # rozliczenie fundingu
    rows = conn.execute(  # naliczenia od ostatniego rozliczenia do teraz
        """
        SELECT funding_time, funding_rate FROM silver.funding_rates
        WHERE symbol = %s AND funding_time > %s AND funding_time <= %s ORDER BY funding_time
        """,
        (pos["symbol"], pos["funding_until"], now),
    ).fetchall()  # lista naliczeń
    if not rows:  # nic nowego
        return  # koniec
    received = -sum(pos["side"] * pos["qty"] * price * float(rate) for _, rate in rows)  # dodatnia stawka: long płaci, short otrzymuje
    conn.execute(  # zapis na pozycji
        "UPDATE paper.positions SET funding = funding + %s, funding_until = %s WHERE position_id = %s",
        (received, rows[-1][0], pos["position_id"]),  # rozliczone do ostatniego naliczenia
    )
    conn.execute("UPDATE paper.accounts SET cash = cash + %s WHERE account_id = %s", (received, pos["account_id"]))  # gotówka
    pos["funding"] += received  # aktualizacja kopii w pamięci (potrzebna przy zamknięciu)


def close_position(  # zamyka pozycję po cenie rynkowej (z poślizgiem i prowizją)
    conn: psycopg.Connection, pos: dict[str, Any], raw_price: float, when: datetime, reason: str, bt: BacktestConfig,
) -> None:
    side, qty = pos["side"], pos["qty"]  # skróty
    exit_price = raw_price * (1 - bt.slippage_bps / 10_000 * side)  # poślizg na niekorzyść
    fee = qty * exit_price * bt.taker_fee  # prowizja wyjścia
    gross = side * qty * (exit_price - pos["entry_price"])  # wynik z ruchu ceny
    fees = pos["fees"] + fee  # suma prowizji (wejście + wyjście)
    net = gross - fees + pos["funding"]  # wynik netto
    conn.execute(  # zamknięcie pozycji
        """
        UPDATE paper.positions
        SET status = 'closed', exit_time = %s, exit_price = %s, exit_reason = %s, fees = %s, net_pnl = %s
        WHERE position_id = %s
        """,
        (when, exit_price, reason, fees, net, pos["position_id"]),
    )
    conn.execute(  # realizacja wyniku (prowizja wejścia i funding były już rozliczone w gotówce)
        "UPDATE paper.accounts SET cash = cash + %s WHERE account_id = %s", (gross - fee, pos["account_id"]),
    )
    log.info("%s: ZAMKNIĘTO %s (%s) po %.2f, netto %.2f USDT", pos["symbol"],
             "long" if side == 1 else "short", reason, exit_price, net)  # komunikat


def check_stops(conn: psycopg.Connection, pos: dict[str, Any], bt: BacktestConfig) -> None:  # stop/TP na każdej nowej świecy 1m
    candles = conn.execute(  # świece od ostatniego sprawdzenia
        """
        SELECT open_time, open, high, low FROM silver.klines
        WHERE symbol = %s AND interval = '1m' AND open_time >= %s ORDER BY open_time
        """,
        (pos["symbol"], pos["checked_until"]),
    ).fetchall()  # lista świec
    side, stop, take = pos["side"], pos["stop_price"], pos["take_price"]  # skróty
    for open_time, o, h, l in candles:  # świece po kolei - kolejność ma znaczenie
        o, h, l = float(o), float(h), float(l)  # Decimal -> float
        hit = None  # (cena wyjścia, powód)
        if side == 1 and l <= stop:  # long: stop (najpierw stop - podejście konserwatywne)
            hit = (min(o, stop), "stop")  # luka w dół = wyjście po otwarciu
        elif side == 1 and h >= take:  # long: cel
            hit = (max(o, take), "take")  # luka w górę = lepsza cena
        elif side == -1 and h >= stop:  # short: stop
            hit = (max(o, stop), "stop")  # luka w górę = wyjście po otwarciu
        elif side == -1 and l <= take:  # short: cel
            hit = (min(o, take), "take")  # luka w dół = lepsza cena
        if hit:  # poziom dotknięty
            close_position(conn, pos, hit[0], open_time, hit[1], bt)  # zamknięcie
            return  # pozycja zamknięta - koniec sprawdzania
    if candles:  # pozycja przetrwała - zapamiętujemy, dokąd sprawdzono
        conn.execute(
            "UPDATE paper.positions SET checked_until = %s WHERE position_id = %s",
            (candles[-1][0] + timedelta(minutes=1), pos["position_id"]),  # koniec ostatniej sprawdzonej świecy
        )


def account_snapshot(conn: psycopg.Connection, account_id: str) -> dict[str, float]:  # stan konta wyceniony po bieżących cenach
    row = conn.execute(
        """
        SELECT a.cash,
               coalesce(sum(p.side * p.qty * (lp.close::float8 - p.entry_price)), 0) AS unrealized,
               coalesce(sum(p.qty * lp.close::float8), 0)                           AS open_notional,
               count(p.position_id)                                                 AS open_positions
        FROM paper.accounts AS a
        LEFT JOIN paper.positions AS p ON p.account_id = a.account_id AND p.status = 'open'
        LEFT JOIN LATERAL (
            SELECT close FROM silver.klines k
            WHERE k.symbol = p.symbol AND k.interval = '1m' ORDER BY k.open_time DESC LIMIT 1
        ) AS lp ON true
        WHERE a.account_id = %s
        GROUP BY a.cash
        """,  # LATERAL: dla każdej pozycji najnowsza cena jej symbolu
        (account_id,),
    ).fetchone()  # jeden wiersz
    cash, unrealized, notional, count = float(row[0]), float(row[1]), float(row[2]), int(row[3])  # rozpakowanie
    return {"cash": cash, "unrealized": unrealized, "equity": cash + unrealized,
            "open_notional": notional, "open_positions": count}  # stan konta


def guard_and_snapshot(conn: psycopg.Connection, account_id: str, limits: RiskLimits) -> dict[str, Any]:  # szczyt, kill switch, zapis kapitału
    snap = account_snapshot(conn, account_id)  # bieżący stan
    peak, halted, reason = conn.execute(  # stan kill switcha
        "SELECT peak_equity, halted, halt_reason FROM paper.accounts WHERE account_id = %s", (account_id,),
    ).fetchone()  # jeden wiersz
    peak = max(peak, snap["equity"])  # nowy szczyt
    if not halted and snap["equity"] <= peak * (1 - limits.max_drawdown_halt):  # obsunięcie ponad limit
        halted = True  # zatrzymanie konta
        reason = f"obsunięcie {snap['equity'] / peak - 1:.2%} przekroczyło limit {limits.max_drawdown_halt:.0%}"  # powód
        log.error("KILL SWITCH konta %s: %s", account_id, reason)  # wyraźny komunikat
    conn.execute(  # zapis szczytu i stanu kill switcha
        "UPDATE paper.accounts SET peak_equity = %s, halted = %s, halt_reason = %s, updated_at = now() WHERE account_id = %s",
        (peak, halted, reason, account_id),
    )
    conn.execute(  # punkt krzywej kapitału (jeden na minutę)
        """
        INSERT INTO paper.equity (account_id, ts, equity, cash, unrealized, open_positions)
        VALUES (%s, date_trunc('minute', now()), %s, %s, %s, %s)
        ON CONFLICT (account_id, ts) DO UPDATE SET
            equity = EXCLUDED.equity, cash = EXCLUDED.cash,
            unrealized = EXCLUDED.unrealized, open_positions = EXCLUDED.open_positions
        """,
        (account_id, snap["equity"], snap["cash"], snap["unrealized"], snap["open_positions"]),
    )
    day_start = conn.execute(  # pierwszy zapis kapitału w bieżącym dniu UTC
        """
        SELECT equity FROM paper.equity
        WHERE account_id = %s AND ts >= date_trunc('day', now(), 'UTC') ORDER BY ts LIMIT 1
        """,
        (account_id,),
    ).fetchone()  # jeden wiersz albo None
    snap["daily_return"] = snap["equity"] / float(day_start[0]) - 1 if day_start else 0.0  # wynik dnia
    snap["halted"] = halted  # stan kill switcha
    return snap  # stan konta z kontrolami


def reentry_blocked(conn: psycopg.Connection, account_id: str, symbol: str, side: int) -> bool:  # ta sama reguła co w backteście
    last = conn.execute(  # ostatnia zamknięta pozycja symbolu
        """
        SELECT side, exit_reason, exit_time FROM paper.positions
        WHERE account_id = %s AND symbol = %s AND status = 'closed' ORDER BY exit_time DESC LIMIT 1
        """,
        (account_id, symbol),
    ).fetchone()  # jeden wiersz albo None
    if not last or last[0] != side or last[1] not in ("stop", "take"):  # nie dotyczy
        return False  # brak blokady
    reset = conn.execute(  # czy od tamtej pory sygnał choć raz był inny
        """
        SELECT EXISTS (SELECT 1 FROM paper.decisions
                       WHERE account_id = %s AND symbol = %s AND decided_at > %s AND desired_side <> %s)
        """,
        (account_id, symbol, last[2], side),
    ).fetchone()[0]  # True albo False
    return not reset  # blokada, dopóki sygnał się nie zmienił


def decide(  # decyzja dla jednego symbolu - tylko na nowej pełnej świecy 1h
    conn: psycopg.Connection, app: AppConfig, account_id: str, symbol: str,
    limits: RiskLimits, guard: dict[str, Any], counters: RunCounters,
) -> None:
    bt = app.backtest  # model kosztów i stopów - ten sam co w backteście
    now = datetime.now(timezone.utc)  # bieżący czas
    bars = load_bars(conn, symbol, now - BARS_LOOKBACK, None)  # świece 1h z cechami
    if bars.empty:  # brak danych
        return  # nic do zrobienia
    bar_time = bars.index[-1].to_pydatetime()  # ostatnia pełna świeca
    last_bar = conn.execute(  # ostatnia świeca, na której podjęto decyzję
        "SELECT max(bar) FROM paper.decisions WHERE account_id = %s AND symbol = %s", (account_id, symbol),
    ).fetchone()[0]  # wartość albo None
    if last_bar is not None and bar_time <= last_bar:  # brak nowej świecy
        return  # decyzja już była

    bars = attach_regime(conn, bars, symbol, bt.regime_timeframe)  # reżim znany w chwili decyzji
    desired = int(STRATEGIES[app.paper.strategy](bars).iloc[-1])  # pożądana pozycja na koniec ostatniej świecy
    last = bars.iloc[-1]  # cechy ostatniej świecy
    regime = last["regime_trend"] if isinstance(last["regime_trend"], str) else None  # brak reżimu -> None
    quote = latest_price(conn, symbol)  # bieżąca cena
    if quote is None:  # brak ceny
        return  # nic do zrobienia
    price, price_time = quote  # rozpakowanie
    data_age = (now - price_time).total_seconds() / 60  # wiek danych w minutach
    pos = get_open_position(conn, account_id, symbol)  # obecna pozycja
    current = pos["side"] if pos else 0  # obecny kierunek
    context = {  # dane wejściowe decyzji - pozwalają ją później odtworzyć i ocenić
        "close_1h": float(last["close"]), "ema_20": float(last["ema_20"]), "ema_50": float(last["ema_50"]),
        "atr_14": float(last["atr_14"]), "regime_trend": regime, "price": price, "data_age_min": round(data_age, 2),
    }
    action, approved, reasons = "hold", None, []  # domyślnie: brak zmian

    if desired != current:  # strategia chce zmiany
        if pos:  # zamknięcie obecnej pozycji - ZAWSZE dozwolone, bez risk managera
            close_position(conn, pos, price, price_time, "signal", bt)  # wyjście na sygnał
            action = "close"  # zapis akcji
        if desired != 0:  # propozycja nowej pozycji
            snap = account_snapshot(conn, account_id)  # stan po ewentualnym zamknięciu
            entry = price * (1 + bt.slippage_bps / 10_000 * desired)  # oczekiwana cena wejścia z poślizgiem
            state = AccountState(  # stan konta dla risk managera
                equity=snap["equity"], open_notional=snap["open_notional"], open_positions=snap["open_positions"],
                has_position=get_open_position(conn, account_id, symbol) is not None, halted=guard["halted"],
                daily_return=guard["daily_return"], data_age_minutes=data_age,
                reentry_blocked=reentry_blocked(conn, account_id, symbol, desired),
            )
            verdict = evaluate(Proposal(symbol, desired, entry, float(last["atr_14"]), regime),
                               state, limits, bt.atr_stop_mult, bt.atr_take_mult)  # ocena propozycji
            approved, reasons = verdict.approved, verdict.reasons  # zapis werdyktu
            if verdict.approved:  # zatwierdzono
                fee = verdict.qty * entry * bt.taker_fee  # prowizja wejścia
                conn.execute(  # nowa pozycja
                    """
                    INSERT INTO paper.positions (account_id, symbol, side, qty, entry_time, entry_price,
                        stop_price, take_price, checked_until, funding_until, fees)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (account_id, symbol, desired, verdict.qty, price_time, entry, verdict.stop, verdict.take,
                     price_time, price_time, fee),  # stopy i funding liczone od momentu wejścia
                )
                conn.execute("UPDATE paper.accounts SET cash = cash - %s WHERE account_id = %s", (fee, account_id))  # prowizja
                action = "flip" if action == "close" else "open"  # zamiana kierunku albo nowe wejście
                log.info("%s: OTWARTO %s %.6f po %.2f (stop %.2f, cel %.2f)", symbol,
                         "long" if desired == 1 else "short", verdict.qty, entry, verdict.stop, verdict.take)  # komunikat
            else:  # odrzucono
                if action == "hold":  # nic innego się nie stało
                    action = "rejected"  # zapis odrzucenia
                log.info("%s: risk manager ODRZUCIŁ %s: %s", symbol, "long" if desired == 1 else "short", "; ".join(reasons))  # powody

    conn.execute(  # zapis decyzji - także "hold" (pełna historia rozumowania)
        """
        INSERT INTO paper.decisions (account_id, symbol, bar, current_side, desired_side, action, approved, reasons, context)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (account_id, symbol, bar_time, current, desired, action, approved, reasons, Jsonb(context)),
    )
    counters.rows_written += 1  # liczymy decyzje


def run() -> RunCounters:  # jeden przebieg paper tradingu
    app = load_app_config()  # konfiguracja
    limits = RiskLimits(**app.risk.model_dump())  # limity z [risk] -> obiekt risk managera

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        with conn.transaction():  # cały przebieg atomowo: stan konta zawsze spójny
            account_id = ensure_account(conn, app)  # konto (zablokowane do końca transakcji)
            for symbol in app.binance.symbols:  # 1. zarządzanie otwartymi pozycjami
                pos = get_open_position(conn, account_id, symbol)  # otwarta pozycja
                quote = latest_price(conn, symbol)  # cena
                if pos and quote:  # jest co sprawdzać
                    apply_funding(conn, pos, quote[0], quote[1])  # funding
                    check_stops(conn, pos, app.backtest)  # stop/TP
            guard = guard_and_snapshot(conn, account_id, limits)  # 2. kill switch, wynik dnia, zapis kapitału
            for symbol in app.binance.symbols:  # 3. decyzje (tylko na nowych świecach 1h)
                decide(conn, app, account_id, symbol, limits, guard, counters)  # decyzja
            final = guard_and_snapshot(conn, account_id, limits)  # 4. stan po decyzjach
            counters.rows_fetched = final["open_positions"]  # informacyjnie: liczba otwartych pozycji
            if counters.rows_written:  # były decyzje - krótkie podsumowanie
                log.info("Konto %s: kapitał %.2f USDT, otwartych pozycji %d", account_id, final["equity"], final["open_positions"])

    return run_job(JOB_NAME, {"account": app.paper.account_id, "strategy": app.paper.strategy}, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start