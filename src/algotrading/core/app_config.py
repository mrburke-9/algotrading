"""Parametry systemu z pliku config/settings.toml, walidowane przez pydantic."""
import os
import tomllib  # wbudowany parser TOML
from datetime import date  # typ daty (sekcja [fred])
from typing import Literal  # typ "jedna z podanych wartości"

from pydantic import AwareDatetime, BaseModel, Field  # modele z walidacją

from algotrading.core.config import PROJECT_ROOT  # katalog główny projektu
from pydantic import AwareDatetime, BaseModel, Field, model_validator

SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.toml"  # ścieżka do pliku


class BinanceConfig(BaseModel):  # sekcja [binance]
    base_url: str  # adres API
    symbols: list[str] = Field(min_length=1)  # lista symboli, co najmniej jeden
    kline_interval: str  # interwał świec
    backfill_start: AwareDatetime  # data startu ze strefą czasową
    request_limit: int = Field(ge=1, le=1500)  # świec na zapytanie
    weight_limit_per_minute: int = Field(gt=0)  # limit wagi na minutę
    weight_safety_ratio: float = Field(gt=0, le=1)  # próg bezpieczeństwa
    funding_limit: int = Field(default=1000, ge=1, le=1000)  # rekordów fundingu na zapytanie
    oi_period: str = "5m"  # okres OI
    oi_limit: int = Field(default=500, ge=1, le=500)  # rekordów OI na zapytanie


class FredSeries(BaseModel):  # opis jednej serii z listy [[fred.series]]
    id: str  # identyfikator FRED
    name: str  # pełna nazwa
    frequency: Literal["daily", "weekly", "monthly"]  # tylko te trzy wartości są dozwolone
    units: str  # jednostka
    publication_lag_days: int = Field(ge=0)  # opóźnienie publikacji w dniach
    max_staleness_days: int = Field(gt=0)  # dopuszczalny wiek ostatniej obserwacji


class FredConfig(BaseModel):  # sekcja [fred]
    base_url: str  # adres API
    start: date  # od kiedy historia
    lookback_days: int = Field(ge=0)  # okno ponownego pobierania (rewizje)
    series: list[FredSeries] = Field(min_length=1)  # lista serii, co najmniej jedna

class RegimeConfig(BaseModel):  # sekcja [regime]
    trend_band: float = Field(default=0.02, ge=0)  # strefa neutralna wokół EMA 200
    vol_low: float = Field(default=0.33, gt=0, lt=1)  # próg niskiej zmienności
    vol_high: float = Field(default=0.67, gt=0, lt=1)  # próg wysokiej zmienności 

class BacktestConfig(BaseModel):  # sekcja [backtest]
    strategy: str = "ema_trend_regime"  # nazwa strategii
    start: AwareDatetime  # początek testu
    end: AwareDatetime | None = None  # koniec testu; brak = do teraz
    initial_capital: float = Field(default=10_000.0, gt=0)  # kapitał początkowy
    taker_fee: float = Field(default=0.0005, ge=0)  # prowizja takera
    slippage_bps: float = Field(default=2.0, ge=0)  # poślizg w punktach bazowych
    risk_per_trade: float = Field(default=0.01, gt=0, le=0.05)  # ryzyko na transakcję, maks. 5 procent
    atr_stop_mult: float = Field(default=2.0, gt=0)  # stop w wielokrotnościach ATR
    atr_take_mult: float = Field(default=4.0, gt=0)  # take-profit w wielokrotnościach ATR
    max_leverage: float = Field(default=1.0, gt=0, le=1.0)  # projekt zakłada brak dźwigni - walidacja nie pozwoli przekroczyć 1
    regime_timeframe: Literal["4h", "1d"] = "1d"  # interwał reżimu

class RiskConfig(BaseModel):  # sekcja [risk] - walidacja ogranicza też to, co da się wpisać w konfiguracji
    risk_per_trade: float = Field(default=0.01, gt=0, le=0.02)  # maks. 2 procent nawet przy błędzie w konfiguracji
    max_total_leverage: float = Field(default=1.0, gt=0, le=1.0)  # projekt: bez dźwigni
    max_open_positions: int = Field(default=3, ge=1)  # liczba pozycji
    daily_loss_limit: float = Field(default=0.03, gt=0, lt=1)  # dzienny limit straty
    max_drawdown_halt: float = Field(default=0.10, gt=0, lt=1)  # próg kill switcha
    max_data_age_minutes: float = Field(default=5.0, gt=0)  # maks. wiek danych
    min_notional: float = Field(default=10.0, ge=0)  # minimalna pozycja
    require_regime_alignment: bool = True  # zgodność kierunku z reżimem


class AgentConfig(BaseModel):  # sekcja [agent]
    enabled: bool = False  # domyślnie wyłączony - projekt działa bez Ollamy
    base_url: str = "http://localhost:11434"  # adres Ollamy
    model: str = "qwen3:8b"  # model
    timeout_seconds: float = Field(default=120.0, gt=0)  # limit czasu odpowiedzi
    max_retries: int = Field(default=1, ge=0, le=3)  # ponowienia
    prompt_version: str = "decision_v1"  # wersja promptu
    think: bool = False  # tryb rozumowania


class PaperAccountConfig(BaseModel):  # jeden element listy [[paper.accounts]]
    account_id: str  # nazwa konta
    strategy: str = "ema_trend_regime"  # strategia
    initial_capital: float = Field(default=10_000.0, gt=0)  # kapitał startowy
    use_agent: bool = False  # czy sygnały przechodzą przez agenta

class PaperConfig(BaseModel):  # sekcja [paper]
    accounts: list[PaperAccountConfig] = Field(min_length=1)  # co najmniej jedno konto

    @model_validator(mode="after")  # walidacja po wczytaniu wszystkich pól
    def unique_ids(self) -> "PaperConfig":  # nazwy kont muszą być unikalne
        ids = [a.account_id for a in self.accounts]  # lista nazw
        if len(ids) != len(set(ids)):  # duplikat
            raise ValueError(f"Zduplikowane account_id w [paper]: {ids}")  # błąd konfiguracji
        return self  # poprawna konfiguracja

class AppConfig(BaseModel):  # cały plik settings.toml
    binance: BinanceConfig  # sekcja [binance]
    fred: FredConfig  # sekcja [fred]
    regime: RegimeConfig = RegimeConfig()
    backtest: BacktestConfig #sekcja backtest
    risk: RiskConfig = RiskConfig()  # sekcja [risk]
    paper: PaperConfig  # sekcja [paper] z listą kont
    agent: AgentConfig = AgentConfig()  # sekcja [agent]

def load_app_config() -> AppConfig:  # wczytuje i waliduje plik; pozwala nadpisać wybrane wartości zmiennymi środowiskowymi
    with SETTINGS_PATH.open("rb") as file:  # tryb binarny wymagany przez tomllib
        data = tomllib.load(file)  # TOML -> słownik
    config = AppConfig.model_validate(data)  # walidacja
    if url := os.environ.get("AGENT_BASE_URL"):  # w kontenerze: adres usługi ollama w sieci Dockera
        config.agent.base_url = url  # nadpisanie wartości z settings.toml
    if model := os.environ.get("AGENT_MODEL"):  # na serwerze: mniejszy model z .env (np. qwen3:4b)
        config.agent.model = model  # nadpisanie wartości z settings.toml
    return config  # konfiguracja