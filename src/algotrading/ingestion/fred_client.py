"""Klient REST FRED: dołączanie klucza API, ponawianie, bezpieczne komunikaty błędów."""

import logging  # komunikaty
import time  # przerwy między próbami
from typing import Any  # odpowiedź JSON

import httpx  # zapytania HTTP

log = logging.getLogger(__name__)  # logger modułu


class FredAPIError(Exception):  # błąd, którego nie warto ponawiać
    """Błąd zapytania do FRED."""


class FredClient:  # klient API FRED
    def __init__(self, base_url: str, api_key: str, max_retries: int = 5, timeout: float = 20.0) -> None:  # konstruktor
        self._http = httpx.Client(base_url=base_url, timeout=timeout)  # klient HTTP z adresem bazowym
        self._api_key = api_key  # klucz trzymany tylko w pamięci obiektu
        self._max_retries = max_retries  # limit ponowień
        self.requests = 0  # licznik zapytań
        self.retries = 0  # licznik ponowień

    def __enter__(self) -> "FredClient":  # obsługa bloku "with"
        return self  # zwraca siebie

    def __exit__(self, *exc_info: object) -> None:  # wyjście z bloku "with"
        self._http.close()  # zamyka połączenia

    def get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:  # zapytanie GET; params BEZ klucza
        full_params = {**params, "api_key": self._api_key, "file_type": "json"}  # klucz i format doklejane tylko tutaj
        for attempt in range(self._max_retries + 1):  # pierwsza próba + ponowienia
            try:  # błędy sieci jako wyjątki
                response = self._http.get(path, params=full_params)  # właściwe zapytanie
            except httpx.TransportError as exc:  # timeout, zerwane połączenie
                self._backoff(attempt, f"błąd sieci ({type(exc).__name__})")  # tylko typ błędu - treść mogłaby zawierać adres z kluczem
                continue  # następna próba
            self.requests += 1  # zapytanie dotarło do serwera
            if response.status_code == 200:  # sukces
                return response.json()  # JSON -> słownik
            if response.status_code == 429 or response.status_code >= 500:  # limit zapytań albo błąd serwera
                self._backoff(attempt, f"HTTP {response.status_code}")  # czekamy i ponawiamy
                continue  # następna próba
            raise FredAPIError(f"HTTP {response.status_code}: {self._error_message(response)}")  # inne błędy = złe zapytanie
        raise FredAPIError(f"Przekroczono liczbę prób dla {path}")  # wszystkie próby nieudane

    def _backoff(self, attempt: int, reason: str) -> None:  # wykładnicze wydłużanie przerw
        delay = min(2 ** attempt, 60)  # 1, 2, 4... maks. 60 s
        log.warning("FRED: %s - ponowienie za %d s", reason, delay)  # komunikat
        self.retries += 1  # licznik ponowień
        time.sleep(delay)  # czekamy

    @staticmethod  # metoda niekorzystająca z danych obiektu
    def _error_message(response: httpx.Response) -> str:  # wyciąga komunikat błędu z odpowiedzi FRED
        try:  # odpowiedź błędu powinna być w JSON
            return response.json().get("error_message", "brak opisu")  # pole z opisem błędu
        except ValueError:  # odpowiedź nie jest JSON-em
            return "brak opisu"  # nie wypisujemy surowej treści