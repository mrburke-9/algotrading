"""Testy jednostkowe risk managera - każda reguła sprawdzana w izolacji."""

import pytest

from algotrading.risk.risk_manager import AccountState, Proposal, RiskLimits, evaluate

LIMITS = RiskLimits()


def state(**overrides: object) -> AccountState:
    base = dict(equity=10_000.0, open_notional=0.0, open_positions=0, has_position=False, halted=False,
                daily_return=0.0, data_age_minutes=1.0, reentry_blocked=False)
    base.update(overrides)
    return AccountState(**base)


def proposal(side: int = 1, regime: str | None = "up", atr: float = 500.0, price: float = 50_000.0) -> Proposal:
    return Proposal("BTCUSDT", side, price, atr, regime)


def test_approves_and_sizes_by_risk() -> None:
    v = evaluate(proposal(), state(), LIMITS, 2.0, 4.0)
    assert v.approved
    assert v.qty == pytest.approx(10_000 * 0.01 / (2 * 500))
    assert v.stop == pytest.approx(49_000)
    assert v.take == pytest.approx(52_000)


def test_short_levels_are_mirrored() -> None:
    v = evaluate(proposal(side=-1, regime="down"), state(), LIMITS, 2.0, 4.0)
    assert v.approved and v.stop == pytest.approx(51_000) and v.take == pytest.approx(48_000)


def test_rejects_when_halted() -> None:
    v = evaluate(proposal(), state(halted=True), LIMITS, 2.0, 4.0)
    assert not v.approved and any("zatrzymane" in r for r in v.reasons)


def test_rejects_stale_data() -> None:
    v = evaluate(proposal(), state(data_age_minutes=12.0), LIMITS, 2.0, 4.0)
    assert not v.approved and any("nieaktualne" in r for r in v.reasons)


def test_rejects_against_regime() -> None:
    v = evaluate(proposal(side=-1, regime="up"), state(), LIMITS, 2.0, 4.0)
    assert not v.approved and any("reżimem" in r for r in v.reasons)


def test_rejects_after_daily_loss_limit() -> None:
    v = evaluate(proposal(), state(daily_return=-0.035), LIMITS, 2.0, 4.0)
    assert not v.approved


def test_leverage_cap_trims_size() -> None:
    v = evaluate(proposal(atr=10.0), state(), LIMITS, 2.0, 4.0)
    assert v.approved
    assert v.qty * 50_000 == pytest.approx(10_000)
    assert any("przycięta" in r for r in v.reasons)


def test_rejects_when_leverage_exhausted() -> None:
    v = evaluate(proposal(), state(open_notional=10_000.0, open_positions=2), LIMITS, 2.0, 4.0)
    assert not v.approved and any("za mała" in r for r in v.reasons)


def test_collects_all_reasons() -> None:
    v = evaluate(proposal(regime="down"), state(halted=True, data_age_minutes=30.0), LIMITS, 2.0, 4.0)
    assert len(v.reasons) == 3
