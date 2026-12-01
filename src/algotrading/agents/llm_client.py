"""Klient Ollamy: wymuszony schemat JSON, temperatura 0, timeout, ponowienia, metadane wywołania."""

import time  # pomiar czasu odpowiedzi
from dataclasses import dataclass  # wynik wywołania
from typing import Any  # schemat JSON

import httpx  # zapytania HTTP


class LLMError(Exception):  # błąd komunikacji z modelem
    """Nie udało się uzyskać odpowiedzi od modelu."""


@dataclass(frozen=True)
class LLMResponse:  # odpowiedź modelu z metadanymi
    content: str  # treść (JSON jako tekst)
    model: str  # model, który odpowiedział
    latency_ms: int  # czas odpowiedzi
    prompt_tokens: int | None  # tokeny wejścia
    completion_tokens: int | None  # tokeny wyjścia


class OllamaClient:  # klient /api/chat
    def __init__(self, base_url: str, model: str, timeout: float, max_retries: int, think: bool) -> None:  # konstruktor
        self._http = httpx.Client(base_url=base_url, timeout=timeout)  # klient HTTP z limitem czasu
        self._model, self._retries, self._think = model, max_retries, think  # parametry

    def __enter__(self) -> "OllamaClient":  # obsługa bloku "with"
        return self  # zwraca siebie

    def __exit__(self, *exc_info: object) -> None:  # wyjście z bloku "with"
        self._http.close()  # zamyka połączenia

    def chat(self, system: str, user: str, schema: dict[str, Any]) -> LLMResponse:  # jedno pytanie, jedna odpowiedź
        payload = {
            "model": self._model,  # model
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],  # prompt + kontekst
            "format": schema,  # wymuszenie odpowiedzi zgodnej ze schematem JSON
            "stream": False,  # cała odpowiedź naraz
            "think": self._think,  # tryb rozumowania
            "options": {"temperature": 0},  # jak najbardziej powtarzalne odpowiedzi
        }
        last_error = "brak prób"  # opis ostatniego błędu
        for _ in range(self._retries + 1):  # pierwsza próba + ponowienia
            start = time.perf_counter()  # start pomiaru
            try:  # błędy sieci
                response = self._http.post("/api/chat", json=payload)  # zapytanie
            except httpx.TransportError as exc:  # brak połączenia, timeout
                last_error = f"{type(exc).__name__}: {exc}"  # zapamiętanie
                continue  # następna próba
            if response.status_code != 200:  # błąd po stronie Ollamy (np. brak modelu)
                last_error = f"HTTP {response.status_code}: {response.text[:200]}"  # zapamiętanie
                continue  # następna próba
            data = response.json()  # odpowiedź
            return LLMResponse(
                content=data["message"]["content"],  # treść odpowiedzi
                model=data.get("model", self._model),  # model
                latency_ms=int((time.perf_counter() - start) * 1000),  # czas w ms
                prompt_tokens=data.get("prompt_eval_count"),  # tokeny wejścia (pole Ollamy)
                completion_tokens=data.get("eval_count"),  # tokeny wyjścia (pole Ollamy)
            )
        raise LLMError(last_error)  # wszystkie próby nieudane