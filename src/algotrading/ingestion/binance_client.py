
import logging  # komunikaty o ponowieniach i oczekiwaniu
import time  # usypianie programu na czas oczekiwania
from typing import Any  # odpowiedź API może być listą lub słownikiem
import httpx  # biblioteka do zapytań HTTP

log = logging.getLogger(__name__)  # logger nazwany ścieżką modułu


class BinanceAPIError(Exception):  # własny typ błędu dla problemów, których nie ma sensu ponawiać
    """Błąd zapytania do Binance, którego nie należy ponawiać."""


class BinanceClient:  # opakowanie na httpx z logiką specyficzną dla Binance
    def __init__(  # konstruktor - ustawia parametry klienta
        self,
        base_url: str,  # adres API
        weight_limit: int,  # limit wagi zapytań na minutę
        safety_ratio: float,  # przy jakim ułamku limitu zaczynamy czekać
        max_retries: int = 5,  # ile razy ponawiać przy błędach przejściowych
        timeout: float = 10.0,  # maks. czas oczekiwania na odpowiedź w sekundach
    ) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=timeout)  # jeden klient HTTP = ponowne użycie połączeń (szybciej)
        self._weight_threshold = int(weight_limit * safety_ratio)  # próg wagi, po którym czekamy do następnej minuty
        self._max_retries = max_retries  # zapamiętany limit ponowień
        self.requests = 0  # licznik wysłanych zapytań (trafi do meta.pipeline_runs)
        self.retries = 0  # licznik ponowień (trafi do meta.pipeline_runs)

    def __enter__(self) -> "BinanceClient":  # pozwala używać klienta w bloku "with"
        return self  # zwraca samego siebie

    def __exit__(self, *exc_info: object) -> None:  # wywoływane przy wyjściu z bloku "with", także po błędzie
        self._http.close()  # zamyka połączenia sieciowe

    def get(self, path: str, params: dict[str, Any]) -> Any:  # wysyła zapytanie GET i zwraca odpowiedź jako obiekt Pythona
        for attempt in range(self._max_retries + 1):  # pierwsza próba + max_retries ponowień
            try:  # błędy sieci zgłaszane są jako wyjątki
                response = self._http.get(path, params=params)  # właściwe zapytanie
            except httpx.TransportError as exc:  # timeout, zerwane połączenie, brak internetu
                self._backoff(attempt, f"błąd sieci: {exc}")  # czekamy coraz dłużej i próbujemy ponownie
                continue  # następna próba

            self.requests += 1  # zapytanie dotarło do serwera
            self._respect_weight(response)  # sprawdza zużycie limitu i w razie potrzeby czeka

            if response.status_code == 200:  # sukces
                return response.json()  # zamienia JSON z odpowiedzi na listę/słownik

            if response.status_code == 418:  # IP zablokowane za ignorowanie limitów
                raise BinanceAPIError("HTTP 418: IP tymczasowo zablokowane. Nie ponawiaj, odczekaj.")  # przerywamy natychmiast

            if response.status_code == 429:  # przekroczony limit zapytań
                wait = int(response.headers.get("Retry-After", "60"))  # ile sekund każe czekać serwer (domyślnie 60)
                log.warning("HTTP 429 - limit przekroczony, czekam %d s", wait)  # informacja w logach
                self.retries += 1  # liczymy jako ponowienie
                time.sleep(wait)  # czekamy tyle, ile kazał serwer
                continue  # następna próba

            if response.status_code >= 500:  # błąd po stronie serwera Binance - zwykle przejściowy
                self._backoff(attempt, f"HTTP {response.status_code}")  # czekamy i ponawiamy
                continue  # następna próba

            raise BinanceAPIError(f"HTTP {response.status_code}: {response.text}")  # inne 4xx = błąd w naszym zapytaniu, ponawianie nic nie da

        raise BinanceAPIError(f"Przekroczono liczbę prób ({self._max_retries}) dla {path}")  # wszystkie próby nieudane

    def _backoff(self, attempt: int, reason: str) -> None:  # wykładnicze wydłużanie przerwy między próbami
        delay = min(2 ** attempt, 60)  # 1, 2, 4, 8, 16... sekund, ale nie więcej niż 60
        log.warning("%s - ponowienie za %d s (próba %d)", reason, delay, attempt + 1)  # informacja w logach
        self.retries += 1  # liczymy ponowienie
        time.sleep(delay)  # czekamy

    def _respect_weight(self, response: httpx.Response) -> None:  # pilnuje limitu wagi na podstawie nagłówka odpowiedzi
        used = int(response.headers.get("X-MBX-USED-WEIGHT-1M", "0"))  # zużyta waga w bieżącej minucie (wg Binance)
        if used >= self._weight_threshold:  # zbliżamy się do limitu
            wait = 61 - (time.time() % 60)  # sekundy do początku następnej minuty, plus 1 s zapasu
            log.info("Zużyta waga %d - czekam %.0f s na reset limitu", used, wait)  # informacja w logach
            time.sleep(wait)  # czekamy na reset licznika