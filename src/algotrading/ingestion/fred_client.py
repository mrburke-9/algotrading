"""Klient REST FRED: dołączanie klucza API, ponawianie, bezpieczne komunikaty błędów."""

import logging
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)


class FredAPIError(Exception):
    """Błąd zapytania do FRED."""


class FredClient:
    def __init__(self, base_url: str, api_key: str, max_retries: int = 5, timeout: float = 20.0) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=timeout)
        self._api_key = api_key
        self._max_retries = max_retries
        self.requests = 0
        self.retries = 0

    def __enter__(self) -> "FredClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._http.close()

    def get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        full_params = {**params, "api_key": self._api_key, "file_type": "json"}
        for attempt in range(self._max_retries + 1):
            try:
                response = self._http.get(path, params=full_params)
            except httpx.TransportError as exc:
                self._backoff(attempt, f"błąd sieci ({type(exc).__name__})")
                continue
            self.requests += 1
            if response.status_code == 200:
                return response.json()
            if response.status_code == 429 or response.status_code >= 500:
                self._backoff(attempt, f"HTTP {response.status_code}")
                continue
            raise FredAPIError(f"HTTP {response.status_code}: {self._error_message(response)}")
        raise FredAPIError(f"Przekroczono liczbę prób dla {path}")

    def _backoff(self, attempt: int, reason: str) -> None:
        delay = min(2 ** attempt, 60)
        log.warning("FRED: %s - ponowienie za %d s", reason, delay)
        self.retries += 1
        time.sleep(delay)

    @staticmethod
    def _error_message(response: httpx.Response) -> str:
        try:
            return response.json().get("error_message", "brak opisu")
        except ValueError:
            return "brak opisu"
