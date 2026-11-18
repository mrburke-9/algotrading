import tomllib  # wbudowany w Pythona (3.11+) parser plików TOML
from pydantic import AwareDatetime, BaseModel, Field  # modele z walidacją; AwareDatetime wymaga strefy czasowej
from algotrading.core.config import PROJECT_ROOT  # katalog główny projektu

SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.toml"  # ścieżka do pliku z parametrami

class BinanceConfig(BaseModel):
    base_url: str
    symbols: list[str] = Field(min_length=1)
    kline_interval: str
    backfill_start: AwareDatetime
    request_limit: int = Field(ge=1, le= 1500) #liczba zapytań dopuszczona przez Binance 
    weight_limit_per_minute: int = Field(gt=0) #dodatnia waga na minutę
    weight_safety_ratio: float = Field(gt=0, le=1)

class AppConfig(BaseModel): 
    binance: BinanceConfig  


def load_app_config() -> AppConfig:  # wczytuje i waliduje plik; błąd = czytelny komunikat od razu przy starcie
    with SETTINGS_PATH.open("rb") as file:  
        data = tomllib.load(file)  
    return AppConfig.model_validate(data)  


