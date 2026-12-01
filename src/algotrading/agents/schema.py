"""Schemat odpowiedzi agenta decyzyjnego - jedyny format, jaki system przyjmuje od LLM."""

from typing import Literal  # typ "jedna z podanych wartości"

from pydantic import BaseModel, Field, model_validator  # walidacja


class AgentDecision(BaseModel):  # decyzja agenta
    decision: Literal["approve", "reject", "reduce"]  # zatwierdź / odrzuć / zmniejsz
    size_factor: float = Field(ge=0, le=1)  # mnożnik wielkości pozycji
    confidence: float = Field(ge=0, le=1)  # pewność agenta
    reasoning: str = Field(min_length=1, max_length=500)  # krótkie uzasadnienie
    key_factors: list[str] = Field(min_length=1, max_length=5)  # 1-5 czynników decydujących

    @model_validator(mode="after")  # sprawdzenie zależności między polami
    def consistent_size(self) -> "AgentDecision":  # decyzja musi zgadzać się z mnożnikiem
        if self.decision == "approve" and self.size_factor != 1:  # zatwierdzenie = pełna wielkość
            raise ValueError("approve wymaga size_factor = 1")  # niespójna odpowiedź
        if self.decision == "reject" and self.size_factor != 0:  # odrzucenie = zero
            raise ValueError("reject wymaga size_factor = 0")  # niespójna odpowiedź
        if self.decision == "reduce" and not 0 < self.size_factor < 1:  # redukcja = pomiędzy
            raise ValueError("reduce wymaga 0 < size_factor < 1")  # niespójna odpowiedź
        return self  # spójna decyzja


def safe_reject(reason: str) -> AgentDecision:  # bezpieczna decyzja domyślna przy każdej awarii agenta
    return AgentDecision(  # odrzucenie z opisem przyczyny
        decision="reject", size_factor=0.0, confidence=0.0,
        reasoning=reason[:500], key_factors=["agent_error"],  # przycięcie do limitu pola
    )