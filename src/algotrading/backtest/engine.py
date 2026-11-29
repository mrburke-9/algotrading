"""Silnik backtestu: wykonanie na otwarciu kolejnej świecy, stopy wewnątrz świecy, prowizje, poślizg, funding."""

import math  # sprawdzanie wartości NaN
from dataclasses import dataclass, field  # klasy na transakcje i wynik

import numpy as np  # tablice
import pandas as pd  # szeregi czasowe

from algotrading.core.app_config import BacktestConfig  # parametry

HOUR_NS = 3_600_000_000_000  # godzina w nanosekundach (czasy porównujemy jako liczby - szybko i bez problemów ze strefami)


@dataclass
class Trade:  # jedna transakcja
    side: int  # 1 long, -1 short
    entry_time: pd.Timestamp  # moment wejścia
    entry_price: float  # cena wejścia z poślizgiem
    qty: float  # wielkość w walucie bazowej
    stop: float  # poziom stop-loss
    take: float  # poziom take-profit
    fees: float = 0.0  # suma prowizji
    funding: float = 0.0  # funding otrzymany (+) / zapłacony (-)
    exit_time: pd.Timestamp | None = None  # moment wyjścia
    exit_price: float | None = None  # cena wyjścia
    exit_reason: str | None = None  # powód wyjścia

    @property
    def gross_pnl(self) -> float:  # wynik z ruchu ceny
        return self.side * self.qty * (self.exit_price - self.entry_price)  # dla shorta znak się odwraca

    @property
    def net_pnl(self) -> float:  # wynik netto
        return self.gross_pnl - self.fees + self.funding  # po prowizjach i fundingu


@dataclass
class BacktestResult:  # wynik symulacji jednego symbolu
    trades: list[Trade] = field(default_factory=list)  # zamknięte transakcje
    equity: pd.Series | None = None  # kapitał na zamknięcie każdej świecy
    position: pd.Series | None = None  # pozycja na zamknięcie każdej świecy


def simulate(bars: pd.DataFrame, desired: pd.Series, funding: pd.Series, cfg: BacktestConfig, capital: float) -> BacktestResult:
    slip = cfg.slippage_bps / 10_000  # poślizg jako ułamek ceny
    times = bars.index  # czasy świec
    t_ns = times.asi8  # czasy jako liczby (nanosekundy)
    o, h, l, c = (bars[k].to_numpy() for k in ("open", "high", "low", "close"))  # ceny jako tablice
    atr = bars["atr_14"].to_numpy()  # ATR
    want_all = desired.to_numpy()  # pożądane pozycje
    f_ns, f_rate = funding.index.asi8, funding.to_numpy()  # funding: czasy i stawki
    fi = int(np.searchsorted(f_ns, t_ns[0], side="right"))  # pierwszy funding po początku testu

    cash = capital  # gotówka (wynik zrealizowany); niezrealizowany liczymy osobno
    pos: Trade | None = None  # otwarta pozycja
    pending: int | None = None  # zlecenie do wykonania na otwarciu następnej świecy
    pending_atr = math.nan  # ATR z chwili decyzji (do wyznaczenia stopu)
    blocked = 0  # kierunek zablokowany po wyjściu na stopie/TP, do czasu zmiany sygnału
    result = BacktestResult()  # wynik
    equity, positions = [], []  # krzywa kapitału i pozycji

    def close_pos(t: pd.Timestamp, price: float, reason: str) -> None:  # zamyka pozycję
        nonlocal cash, pos
        exit_price = price * (1 - slip * pos.side)  # poślizg na niekorzyść: long sprzedaje taniej, short odkupuje drożej
        fee = pos.qty * exit_price * cfg.taker_fee  # prowizja od wartości transakcji
        pos.fees += fee  # suma prowizji
        pos.exit_time, pos.exit_price, pos.exit_reason = t, exit_price, reason  # dane wyjścia
        cash += pos.gross_pnl - fee  # realizacja wyniku (prowizja wejścia i funding odjęte wcześniej)
        result.trades.append(pos)  # zapis transakcji
        pos = None  # brak pozycji

    def open_pos(t: pd.Timestamp, side: int, price: float, atr_value: float) -> None:  # otwiera pozycję
        nonlocal cash, pos
        stop_dist = cfg.atr_stop_mult * atr_value  # odległość stopu
        if not stop_dist > 0:  # brak ATR (okres rozgrzewki) = nie handlujemy
            return  # wyjście bez otwarcia
        entry = price * (1 + slip * side)  # poślizg: long kupuje drożej, short sprzedaje taniej
        qty = cash * cfg.risk_per_trade / stop_dist  # wielkość: strata na stopie = ryzyko na transakcję
        qty = min(qty, cash * cfg.max_leverage / entry)  # limit dźwigni: wartość pozycji nie większa niż kapitał
        fee = qty * entry * cfg.taker_fee  # prowizja wejścia
        cash -= fee  # pobranie prowizji
        pos = Trade(side, t, entry, qty, entry - side * stop_dist, entry + side * cfg.atr_take_mult * atr_value, fees=fee)  # nowa pozycja

    for i, t in enumerate(times):  # każda świeca 1h
        if pending is not None:  # 1. wykonanie decyzji z poprzedniej świecy na otwarciu bieżącej
            if pos is not None and pos.side != pending:  # trzeba zamknąć obecną pozycję
                close_pos(t, o[i], "signal")  # wyjście na sygnał
            if pending != 0 and pos is None:  # trzeba otworzyć nową
                open_pos(t, pending, o[i], pending_atr)  # wejście
            pending = None  # zlecenie wykonane

        if pos is not None:  # 2. stop-loss / take-profit wewnątrz świecy (najpierw stop - podejście konserwatywne)
            side = pos.side  # kierunek przed zamknięciem
            if side == 1 and l[i] <= pos.stop:  # long: cena spadła do stopu
                close_pos(t, min(o[i], pos.stop), "stop")  # luka w dół = wyjście po otwarciu
            elif side == 1 and h[i] >= pos.take:  # long: cena doszła do celu
                close_pos(t, max(o[i], pos.take), "take")  # luka w górę = lepsza cena otwarcia
            elif side == -1 and h[i] >= pos.stop:  # short: cena wzrosła do stopu
                close_pos(t, max(o[i], pos.stop), "stop")  # luka w górę = wyjście po otwarciu
            elif side == -1 and l[i] <= pos.take:  # short: cena spadła do celu
                close_pos(t, min(o[i], pos.take), "take")  # luka w dół = lepsza cena otwarcia
            if pos is None:  # pozycja zamknięta na stopie lub TP
                blocked = side  # blokada ponownego wejścia w tym samym kierunku

        bar_end = t_ns[i] + HOUR_NS  # koniec świecy
        while fi < len(f_ns) and f_ns[fi] <= bar_end:  # 3. naliczenia fundingu w trakcie tej świecy
            if pos is not None:  # funding dotyczy tylko otwartej pozycji
                payment = pos.side * pos.qty * c[i] * f_rate[fi]  # dodatnia stawka: long płaci, short otrzymuje
                cash -= payment  # rozliczenie
                pos.funding -= payment  # zapis na transakcji (znak: + otrzymany, - zapłacony)
            fi += 1  # następne naliczenie

        unrealized = pos.side * pos.qty * (c[i] - pos.entry_price) if pos else 0.0  # 4. wycena na zamknięcie
        equity.append(cash + unrealized)  # kapitał
        positions.append(pos.side if pos else 0)  # pozycja

        want = int(want_all[i])  # 5. decyzja na zamknięcie świecy (wykonanie na następnym otwarciu)
        if blocked and want != blocked:  # sygnał się zmienił
            blocked = 0  # zdejmujemy blokadę
        if blocked and want == blocked:  # sygnał wciąż ten sam co przed stopem/TP
            want = 0  # nie wchodzimy ponownie
        current = pos.side if pos else 0  # obecna pozycja
        if want != current:  # trzeba zmienić pozycję
            pending, pending_atr = want, atr[i]  # zlecenie na następne otwarcie + ATR z chwili decyzji

    if pos is not None:  # koniec danych z otwartą pozycją
        close_pos(times[-1], c[-1], "end")  # zamknięcie po ostatnim zamknięciu
        equity[-1] = cash  # ostatni punkt krzywej po prowizji wyjścia

    result.equity = pd.Series(equity, index=times)  # krzywa kapitału
    result.position = pd.Series(positions, index=times)  # krzywa pozycji
    return result  # wynik