"""Schemat odpowiedzi agenta decyzyjnego - jedyny format, jaki system przyjmuje od LLM."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class AgentDecision(BaseModel):
    decision: Literal["approve", "reject", "reduce"]
    size_factor: float = Field(ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    reasoning: str = Field(min_length=1, max_length=500)
    key_factors: list[str] = Field(min_length=1, max_length=5)

    @model_validator(mode="after")
    def consistent_size(self) -> "AgentDecision":
        if self.decision == "approve" and self.size_factor != 1:
            raise ValueError("approve wymaga size_factor = 1")
        if self.decision == "reject" and self.size_factor != 0:
            raise ValueError("reject wymaga size_factor = 0")
        if self.decision == "reduce" and not 0 < self.size_factor < 1:
            raise ValueError("reduce wymaga 0 < size_factor < 1")
        return self


def safe_reject(reason: str) -> AgentDecision:
    return AgentDecision(
        decision="reject", size_factor=0.0, confidence=0.0,
        reasoning=reason[:500], key_factors=["agent_error"],
    )
