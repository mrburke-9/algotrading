"""Parametry systemu z pliku config/settings.toml, walidowane przez pydantic."""

import tomllib  # wbudowany parser TOML
from datetime import date  # typ daty (sekcja [fred])
from typing import Literal  # typ "jedna z podanych wartości"

from pydantic import AwareDatetime, BaseModel, Field  # modele z walidacją

from algotrading.core.config import PROJECT_ROOT  # katalog główny projektu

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

class AppConfig(BaseModel):  # cały plik settings.toml
    binance: BinanceConfig  # sekcja [binance]
    fred: FredConfig  # sekcja [fred]
    regime: RegimeConfig = RegimeConfig()

def load_app_config() -> AppConfig:  # wczytuje i waliduje plik
    with SETTINGS_PATH.open("rb") as file:  # tryb binarny wymagany przez tomllib
        data = tomllib.load(file)  # TOML -> słownik
    return AppConfig.model_validate(data)  # walidacja i obiekt konfiguracji