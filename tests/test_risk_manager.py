"""Testy jednostkowe risk managera - każda reguła sprawdzana w izolacji."""

import pytest  # framework testów

from algotrading.risk.risk_manager import AccountState, Proposal, RiskLimits, evaluate  # testowany moduł

LIMITS = RiskLimits()  # domyślne limity


def state(**overrides: object) -> AccountState:  # stan konta "wszystko w porządku" z możliwością nadpisania pól
    base = dict(equity=10_000.0, open_notional=0.0, open_positions=0, has_position=False, halted=False,
                daily_return=0.0, data_age_minutes=1.0, reentry_blocked=False)  # wartości bazowe
    base.update(overrides)  # nadpisanie wybranych pól
    return AccountState(**base)  # obiekt stanu


def proposal(side: int = 1, regime: str | None = "up", atr: float = 500.0, price: float = 50_000.0) -> Proposal:  # typowa propozycja
    return Proposal("BTCUSDT", side, price, atr, regime)  # obiekt propozycji


def test_approves_and_sizes_by_risk() -> None:  # poprawna propozycja: wielkość z ryzyka, poziomy stop/TP
    v = evaluate(proposal(), state(), LIMITS, 2.0, 4.0)  # ocena
    assert v.approved  # zatwierdzona
    assert v.qty == pytest.approx(10_000 * 0.01 / (2 * 500))  # 100 USDT ryzyka / 1000 USDT odległości stopu = 0,1 BTC
    assert v.stop == pytest.approx(49_000)  # 2 x ATR pod ceną
    assert v.take == pytest.approx(52_000)  # 4 x ATR nad ceną


def test_short_levels_are_mirrored() -> None:  # short: stop nad ceną, cel pod ceną
    v = evaluate(proposal(side=-1, regime="down"), state(), LIMITS, 2.0, 4.0)  # ocena shorta
    assert v.approved and v.stop == pytest.approx(51_000) and v.take == pytest.approx(48_000)  # poziomy lustrzane


def test_rejects_when_halted() -> None:  # kill switch blokuje wejścia
    v = evaluate(proposal(), state(halted=True), LIMITS, 2.0, 4.0)  # ocena
    assert not v.approved and any("zatrzymane" in r for r in v.reasons)  # odrzucona z właściwym powodem


def test_rejects_stale_data() -> None:  # nieaktualne dane blokują wejścia
    v = evaluate(proposal(), state(data_age_minutes=12.0), LIMITS, 2.0, 4.0)  # dane sprzed 12 minut
    assert not v.approved and any("nieaktualne" in r for r in v.reasons)  # odrzucona


def test_rejects_against_regime() -> None:  # short w reżimie wzrostowym jest niedozwolony
    v = evaluate(proposal(side=-1, regime="up"), state(), LIMITS, 2.0, 4.0)  # ocena
    assert not v.approved and any("reżimem" in r for r in v.reasons)  # odrzucona


def test_rejects_after_daily_loss_limit() -> None:  # dzienny limit straty
    v = evaluate(proposal(), state(daily_return=-0.035), LIMITS, 2.0, 4.0)  # strata 3,5 procent w dniu
    assert not v.approved  # odrzucona


def test_leverage_cap_trims_size() -> None:  # bardzo mały ATR = ogromna wielkość z ryzyka -> przycięcie do limitu dźwigni
    v = evaluate(proposal(atr=10.0), state(), LIMITS, 2.0, 4.0)  # ocena
    assert v.approved  # zatwierdzona, ale zmniejszona
    assert v.qty * 50_000 == pytest.approx(10_000)  # wartość pozycji = kapitał (dźwignia 1)
    assert any("przycięta" in r for r in v.reasons)  # informacja o modyfikacji


def test_rejects_when_leverage_exhausted() -> None:  # cały limit dźwigni wykorzystany przez inne pozycje
    v = evaluate(proposal(), state(open_notional=10_000.0, open_positions=2), LIMITS, 2.0, 4.0)  # ocena
    assert not v.approved and any("za mała" in r for r in v.reasons)  # brak miejsca na nową pozycję


def test_collects_all_reasons() -> None:  # wszystkie złamane reguły trafiają do uzasadnienia
    v = evaluate(proposal(regime="down"), state(halted=True, data_age_minutes=30.0), LIMITS, 2.0, 4.0)  # trzy problemy naraz
    assert len(v.reasons) == 3  # kill switch + dane + reżim