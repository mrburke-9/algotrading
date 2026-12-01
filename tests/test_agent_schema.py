"""Testy schematu odpowiedzi agenta."""

import pytest  # framework testów
from pydantic import ValidationError  # błąd walidacji

from algotrading.agents.schema import AgentDecision, safe_reject  # testowany moduł

VALID = {"decision": "reduce", "size_factor": 0.5, "confidence": 0.7,
         "reasoning": "Trend potwierdzony na 4h, ale funding wysoki.", "key_factors": ["trend_4h", "funding"]}  # poprawna odpowiedź


def test_valid_decision_parses() -> None:  # poprawna odpowiedź przechodzi
    assert AgentDecision.model_validate(VALID).size_factor == 0.5  # sparsowana


def test_reject_with_nonzero_size_fails() -> None:  # niespójne odrzucenie
    with pytest.raises(ValidationError):  # oczekiwany błąd
        AgentDecision.model_validate({**VALID, "decision": "reject", "size_factor": 0.5})  # reject z mnożnikiem 0,5


def test_approve_requires_full_size() -> None:  # niespójne zatwierdzenie
    with pytest.raises(ValidationError):  # oczekiwany błąd
        AgentDecision.model_validate({**VALID, "decision": "approve", "size_factor": 0.9})  # approve z 0,9


def test_too_long_reasoning_fails() -> None:  # za długie uzasadnienie
    with pytest.raises(ValidationError):  # oczekiwany błąd
        AgentDecision.model_validate({**VALID, "reasoning": "x" * 501})  # 501 znaków


def test_unknown_decision_fails() -> None:  # wartość spoza listy
    with pytest.raises(ValidationError):  # oczekiwany błąd
        AgentDecision.model_validate({**VALID, "decision": "buy"})  # "buy" nie jest dozwolone


def test_safe_reject_is_valid() -> None:  # decyzja awaryjna sama spełnia schemat
    d = safe_reject("x" * 1000)  # bardzo długi opis błędu
    assert d.decision == "reject" and len(d.reasoning) == 500  # przycięty i poprawny