"""Konfiguracja aplikacji: sekrety z pliku .env, walidowane przy starcie."""

from pathlib import Path  # obiektowa obsługa ścieżek, działa tak samo na Windows i Linux

from pydantic import SecretStr  # typ ukrywający wartość - hasło nie wypisze się przypadkiem w logach
from pydantic_settings import BaseSettings, SettingsConfigDict  # klasa bazowa, która czyta zmienne środowiskowe i plik .env

# Katalog główny projektu: config.py -> core -> algotrading -> src -> katalog główny
PROJECT_ROOT = Path(__file__).resolve().parents[3]  # resolve() daje ścieżkę absolutną, parents[3] to cztery poziomy wyżej


class Settings(BaseSettings):  # każde pole klasy odpowiada jednej zmiennej środowiskowej (wielkość liter bez znaczenia)
    model_config = SettingsConfigDict(  # ustawienia sposobu wczytywania konfiguracji
        env_file=PROJECT_ROOT / ".env",  # zawsze plik .env z katalogu głównego, niezależnie od miejsca uruchomienia
        env_file_encoding="utf-8",  # jawne kodowanie - Windows domyślnie używa innego
        extra="ignore",  # zmienne z .env nieopisane w klasie są pomijane zamiast powodować błąd
    )

    postgres_user: str  # POSTGRES_USER - wymagane; brak w .env = błąd przy starcie
    postgres_password: SecretStr  # POSTGRES_PASSWORD - wymagane, ukryte przy wypisywaniu obiektu
    postgres_db: str  # POSTGRES_DB - nazwa bazy
    db_host: str = "localhost"  # DB_HOST - z Twojego komputera "localhost", z kontenera później "db"
    db_port: int = 5432  # DB_PORT - pydantic sam zamieni tekst z .env na liczbę i sprawdzi poprawność
    fred_api_key: SecretStr | None = None  # FRED_API_KEY - opcjonalny, potrzebny dopiero przy danych makro
    dashboard_db_password: SecretStr | None = None  # DASHBOARD_DB_PASSWORD - hasło roli dashboard_ro (tylko odczyt)


settings = Settings()  # jedna instancja tworzona przy imporcie modułu - błędy konfiguracji wychodzą od razu