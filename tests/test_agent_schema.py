"""Testy schematu odpowiedzi agenta."""

import pytest
from pydantic import ValidationError

from algotrading.agents.schema import AgentDecision, safe_reject

VALID = {"decision": "reduce", "size_factor": 0.5, "confidence": 0.7,
         "reasoning": "Trend potwierdzony na 4h, ale funding wysoki.", "key_factors": ["trend_4h", "funding"]}


def test_valid_decision_parses() -> None:
    assert AgentDecision.model_validate(VALID).size_factor == 0.5


def test_reject_with_nonzero_size_fails() -> None:
    with pytest.raises(ValidationError):
        AgentDecision.model_validate({**VALID, "decision": "reject", "size_factor": 0.5})


def test_approve_requires_full_size() -> None:
    with pytest.raises(ValidationError):
        AgentDecision.model_validate({**VALID, "decision": "approve", "size_factor": 0.9})


def test_too_long_reasoning_fails() -> None:
    with pytest.raises(ValidationError):
        AgentDecision.model_validate({**VALID, "reasoning": "x" * 501})


def test_unknown_decision_fails() -> None:
    with pytest.raises(ValidationError):
        AgentDecision.model_validate({**VALID, "decision": "buy"})


def test_safe_reject_is_valid() -> None:
    d = safe_reject("x" * 1000)
    assert d.decision == "reject" and len(d.reasoning) == 500
