"""Risk manager: twarde reguły ryzyka, niezależne od strategii i agentów. Czysta funkcja - bez bazy, sieci i stanu."""

from dataclasses import dataclass, field  # proste klasy danych


@dataclass(frozen=True)
class RiskLimits:  # limity (te same pola co sekcja [risk] w settings.toml)
    risk_per_trade: float = 0.01  # ryzyko na transakcję
    max_total_leverage: float = 1.0  # łączna dźwignia
    max_open_positions: int = 3  # liczba pozycji
    daily_loss_limit: float = 0.03  # dzienny limit straty
    max_drawdown_halt: float = 0.10  # próg kill switcha (sprawdzany przez silnik paper tradingu)
    max_data_age_minutes: float = 5.0  # maks. wiek danych
    min_notional: float = 10.0  # minimalna pozycja
    require_regime_alignment: bool = True  # zgodność z reżimem


@dataclass(frozen=True)
class Proposal:  # propozycja otwarcia pozycji (od strategii, później od agenta)
    symbol: str  # symbol
    side: int  # 1 long, -1 short
    price: float  # oczekiwana cena wejścia (z poślizgiem)
    atr: float  # ATR z chwili decyzji
    regime_trend: str | None  # trend reżimu: up / down / range / brak


@dataclass(frozen=True)
class AccountState:  # stan konta w chwili decyzji
    equity: float  # kapitał
    open_notional: float  # łączna wartość otwartych pozycji
    open_positions: int  # liczba otwartych pozycji
    has_position: bool  # czy w tym symbolu jest już pozycja
    halted: bool  # kill switch
    daily_return: float  # wynik od początku dnia UTC
    data_age_minutes: float  # wiek najnowszych danych
    reentry_blocked: bool  # blokada ponownego wejścia po stop/TP


@dataclass
class Verdict:  # werdykt
    approved: bool  # czy zatwierdzono
    qty: float = 0.0  # zatwierdzona wielkość
    stop: float = 0.0  # poziom stop-loss
    take: float = 0.0  # poziom take-profit
    reasons: list[str] = field(default_factory=list)  # uzasadnienie (odrzucenia albo modyfikacji)


def evaluate(p: Proposal, s: AccountState, limits: RiskLimits, atr_stop_mult: float, atr_take_mult: float) -> Verdict:  # ocena propozycji
    reasons: list[str] = []  # zebrane powody odrzucenia - sprawdzamy WSZYSTKIE reguły, żeby log był kompletny
    if p.side not in (1, -1):  # nieprawidłowy kierunek
        reasons.append(f"nieprawidłowy kierunek: {p.side}")
    if s.halted:  # kill switch
        reasons.append("konto zatrzymane (kill switch)")
    if s.data_age_minutes > limits.max_data_age_minutes:  # nieaktualne dane
        reasons.append(f"nieaktualne dane: {s.data_age_minutes:.1f} min")
    if s.daily_return <= -limits.daily_loss_limit:  # dzienny limit straty
        reasons.append(f"dzienny limit straty: {s.daily_return:.2%}")
    if s.has_position:  # pozycja już otwarta
        reasons.append("w tym symbolu jest już otwarta pozycja")
    if s.open_positions >= limits.max_open_positions:  # za dużo pozycji
        reasons.append(f"osiągnięto maks. liczbę pozycji ({limits.max_open_positions})")
    if limits.require_regime_alignment:  # zgodność z reżimem
        required = "up" if p.side == 1 else "down"  # wymagany trend dla kierunku
        if p.regime_trend != required:  # niezgodność
            reasons.append(f"kierunek niezgodny z reżimem ({p.regime_trend})")
    if s.reentry_blocked:  # blokada po stop/TP
        reasons.append("blokada ponownego wejścia po stop/TP do zmiany sygnału")
    stop_dist = atr_stop_mult * p.atr  # odległość stopu
    if not stop_dist > 0:  # brak ATR (także NaN)
        reasons.append("brak ATR - nie da się wyznaczyć stopu")
    if reasons:  # jakakolwiek reguła złamana
        return Verdict(False, reasons=reasons)  # odrzucenie z kompletem powodów

    qty_risk = s.equity * limits.risk_per_trade / stop_dist  # wielkość: strata na stopie = ryzyko na transakcję
    free_notional = max(s.equity * limits.max_total_leverage - s.open_notional, 0.0)  # ile wartości pozycji zostało w limicie dźwigni
    qty = min(qty_risk, free_notional / p.price)  # mniejsza z dwóch wielkości
    if qty * p.price < limits.min_notional:  # pozycja za mała po przycięciu
        return Verdict(False, reasons=[f"za mała pozycja po limitach: {qty * p.price:.2f} USDT"])  # odrzucenie
    notes = ["wielkość przycięta limitem dźwigni"] if qty < qty_risk else []  # informacja o modyfikacji
    stop = p.price - p.side * stop_dist  # stop po przeciwnej stronie ceny
    take = p.price + p.side * atr_take_mult * p.atr  # cel po stronie kierunku
    return Verdict(True, qty, stop, take, notes)  # zatwierdzenie