import logging
import time
from typing import Any
import httpx

log = logging.getLogger(__name__)


class BinanceAPIError(Exception):
    """Błąd zapytania do Binance, którego nie należy ponawiać."""


class BinanceClient:
    def __init__(
        self,
        base_url: str,
        weight_limit: int,
        safety_ratio: float,
        max_retries: int = 5,
        timeout: float = 10.0,
    ) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=timeout)
        self._weight_threshold = int(weight_limit * safety_ratio)
        self._max_retries = max_retries
        self.requests = 0
        self.retries = 0

    def __enter__(self) -> "BinanceClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._http.close()

    def get(self, path: str, params: dict[str, Any]) -> Any:
        for attempt in range(self._max_retries + 1):
            try:
                response = self._http.get(path, params=params)
            except httpx.TransportError as exc:
                self._backoff(attempt, f"błąd sieci: {exc}")
                continue

            self.requests += 1
            self._respect_weight(response)

            if response.status_code == 200:
                return response.json()

            if response.status_code == 418:
                raise BinanceAPIError("HTTP 418: IP tymczasowo zablokowane. Nie ponawiaj, odczekaj.")

            if response.status_code == 429:
                wait = int(response.headers.get("Retry-After", "60"))
                log.warning("HTTP 429 - limit przekroczony, czekam %d s", wait)
                self.retries += 1
                time.sleep(wait)
                continue

            if response.status_code >= 500:
                self._backoff(attempt, f"HTTP {response.status_code}")
                continue

            raise BinanceAPIError(f"HTTP {response.status_code}: {response.text}")

        raise BinanceAPIError(f"Przekroczono liczbę prób ({self._max_retries}) dla {path}")

    def _backoff(self, attempt: int, reason: str) -> None:
        delay = min(2 ** attempt, 60)
        log.warning("%s - ponowienie za %d s (próba %d)", reason, delay, attempt + 1)
        self.retries += 1
        time.sleep(delay)

    def _respect_weight(self, response: httpx.Response) -> None:
        used = int(response.headers.get("X-MBX-USED-WEIGHT-1M", "0"))
        if used >= self._weight_threshold:
            wait = 61 - (time.time() % 60)
            log.info("Zużyta waga %d - czekam %.0f s na reset limitu", used, wait)
            time.sleep(wait)
