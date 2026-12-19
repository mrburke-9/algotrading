"""Klient Ollamy: wymuszony schemat JSON, temperatura 0, timeout, ponowienia, metadane wywołania."""

import time
from dataclasses import dataclass
from typing import Any

import httpx


class LLMError(Exception):
    """Nie udało się uzyskać odpowiedzi od modelu."""


@dataclass(frozen=True)
class LLMResponse:
    content: str
    model: str
    latency_ms: int
    prompt_tokens: int | None
    completion_tokens: int | None


class OllamaClient:
    def __init__(self, base_url: str, model: str, timeout: float, max_retries: int, think: bool) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=timeout)
        self._model, self._retries, self._think = model, max_retries, think

    def __enter__(self) -> "OllamaClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._http.close()

    def chat(self, system: str, user: str, schema: dict[str, Any]) -> LLMResponse:
        payload = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "format": schema,
            "stream": False,
            "think": self._think,
            "options": {"temperature": 0},
        }
        last_error = "brak prób"
        for _ in range(self._retries + 1):
            start = time.perf_counter()
            try:
                response = self._http.post("/api/chat", json=payload)
            except httpx.TransportError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if response.status_code != 200:
                last_error = f"HTTP {response.status_code}: {response.text[:200]}"
                continue
            data = response.json()
            return LLMResponse(
                content=data["message"]["content"],
                model=data.get("model", self._model),
                latency_ms=int((time.perf_counter() - start) * 1000),
                prompt_tokens=data.get("prompt_eval_count"),
                completion_tokens=data.get("eval_count"),
            )
        raise LLMError(last_error)
