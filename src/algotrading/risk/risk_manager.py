"""Risk manager: twarde reguły ryzyka, niezależne od strategii i agentów. Czysta funkcja - bez bazy, sieci i stanu."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RiskLimits:
    risk_per_trade: float = 0.01
    max_total_leverage: float = 1.0
    max_open_positions: int = 3
    daily_loss_limit: float = 0.03
    max_drawdown_halt: float = 0.10
    max_data_age_minutes: float = 5.0
    min_notional: float = 10.0
    require_regime_alignment: bool = True


@dataclass(frozen=True)
class Proposal:
    symbol: str
    side: int
    price: float
    atr: float
    regime_trend: str | None


@dataclass(frozen=True)
class AccountState:
    equity: float
    open_notional: float
    open_positions: int
    has_position: bool
    halted: bool
    daily_return: float
    data_age_minutes: float
    reentry_blocked: bool


@dataclass
class Verdict:
    approved: bool
    qty: float = 0.0
    stop: float = 0.0
    take: float = 0.0
    reasons: list[str] = field(default_factory=list)


def evaluate(p: Proposal, s: AccountState, limits: RiskLimits, atr_stop_mult: float, atr_take_mult: float) -> Verdict:
    reasons: list[str] = []
    if p.side not in (1, -1):
        reasons.append(f"nieprawidłowy kierunek: {p.side}")
    if s.halted:
        reasons.append("konto zatrzymane (kill switch)")
    if s.data_age_minutes > limits.max_data_age_minutes:
        reasons.append(f"nieaktualne dane: {s.data_age_minutes:.1f} min")
    if s.daily_return <= -limits.daily_loss_limit:
        reasons.append(f"dzienny limit straty: {s.daily_return:.2%}")
    if s.has_position:
        reasons.append("w tym symbolu jest już otwarta pozycja")
    if s.open_positions >= limits.max_open_positions:
        reasons.append(f"osiągnięto maks. liczbę pozycji ({limits.max_open_positions})")
    if limits.require_regime_alignment:
        required = "up" if p.side == 1 else "down"
        if p.regime_trend != required:
            reasons.append(f"kierunek niezgodny z reżimem ({p.regime_trend})")
    if s.reentry_blocked:
        reasons.append("blokada ponownego wejścia po stop/TP do zmiany sygnału")
    stop_dist = atr_stop_mult * p.atr
    if not stop_dist > 0:
        reasons.append("brak ATR - nie da się wyznaczyć stopu")
    if reasons:
        return Verdict(False, reasons=reasons)

    qty_risk = s.equity * limits.risk_per_trade / stop_dist
    free_notional = max(s.equity * limits.max_total_leverage - s.open_notional, 0.0)
    qty = min(qty_risk, free_notional / p.price)
    if qty * p.price < limits.min_notional:
        return Verdict(False, reasons=[f"za mała pozycja po limitach: {qty * p.price:.2f} USDT"])
    notes = ["wielkość przycięta limitem dźwigni"] if qty < qty_risk else []
    stop = p.price - p.side * stop_dist
    take = p.price + p.side * atr_take_mult * p.atr
    return Verdict(True, qty, stop, take, notes)
