"""Pobieranie obserwacji makro z FRED do raw.fred_observations (z oknem wstecz na rewizje)."""

import logging  # komunikaty
from datetime import date, datetime, time, timedelta, timezone  # operacje na datach
from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)
from psycopg.types.json import Jsonb  # zapis do jsonb

from algotrading.core.app_config import FredSeries, load_app_config  # konfiguracja
from algotrading.core.config import settings  # sekrety (klucz FRED)
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.core.watermarks import get_watermark, set_watermark  # watermarki
from algotrading.ingestion.fred_client import FredClient  # klient API

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "backfill_fred"  # nazwa zadania
SOURCE = "fred"  # źródło w meta.watermarks
DATASET = "macro"  # zbiór danych w meta.watermarks
ENDPOINT = "/series/observations"  # ścieżka API obserwacji


def backfill_series(  # pobiera obserwacje jednej serii
    conn: psycopg.Connection,  # połączenie z bazą
    client: FredClient,  # klient API
    run_id: UUID,  # bieżące uruchomienie
    series: FredSeries,  # opis serii z konfiguracji
    default_start: date,  # start, gdy brak watermarku
    lookback_days: int,  # ile dni wstecz od watermarku pobierać ponownie
    counters: RunCounters,  # liczniki
) -> None:
    watermark = get_watermark(conn, SOURCE, DATASET, series.id)  # ostatnia znana data obserwacji
    if watermark:  # seria była już pobierana
        start = max(watermark.date() - timedelta(days=lookback_days), default_start)  # cofamy się o okno rewizji, ale nie przed start
    else:  # pierwsze pobranie
        start = default_start  # pełna historia od daty z konfiguracji

    params = {"series_id": series.id, "observation_start": start.isoformat()}  # parametry BEZ klucza - te trafią do raw
    data = client.get(ENDPOINT, params)  # odpowiedź: słownik z listą "observations"
    observations = data.get("observations", [])  # lista obserwacji (date, value, ...)
    counters.rows_fetched += len(observations)  # liczymy pobrane
    if not observations:  # brak danych w zakresie
        log.info("%s: brak obserwacji od %s", series.id, start)  # informacja
        return  # nic do zapisania

    last_date = max(date.fromisoformat(o["date"]) for o in observations)  # najnowsza data obserwacji
    with conn.transaction():  # raw + watermark razem
        conn.execute(  # zapis całej odpowiedzi do raw
            """
            INSERT INTO raw.fred_observations (run_id, endpoint, series_id, request_params, record_count, payload)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (run_id, ENDPOINT, series.id, Jsonb(params), len(observations), Jsonb(data)),  # odpowiedź bez zmian
        )
        set_watermark(  # watermark = najnowsza data obserwacji (północ UTC)
            conn, SOURCE, DATASET, series.id,
            datetime.combine(last_date, time.min, tzinfo=timezone.utc), run_id,
        )
    counters.rows_written += 1  # jedna odpowiedź = jeden wiersz raw
    log.info("%s: %d obserwacji od %s, ostatnia %s", series.id, len(observations), start, last_date)  # postęp


def run() -> RunCounters:  # pobiera wszystkie serie z konfiguracji
    cfg = load_app_config().fred  # sekcja [fred]
    if settings.fred_api_key is None:  # brak klucza w .env
        raise ValueError("Brak FRED_API_KEY w pliku .env")  # czytelny błąd zamiast niezrozumiałej odpowiedzi API
    api_key = settings.fred_api_key.get_secret_value()  # jawna wartość klucza, tylko do przekazania klientowi

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        with FredClient(cfg.base_url, api_key) as client:  # klient API
            try:  # pobieranie
                for series in cfg.series:  # każda seria
                    backfill_series(conn, client, run_id, series, cfg.start, cfg.lookback_days, counters)  # obserwacje serii
            finally:  # zawsze
                counters.api_requests = client.requests  # liczba zapytań
                counters.retries = client.retries  # liczba ponowień

    params = {"series": [s.id for s in cfg.series], "start": cfg.start.isoformat()}  # parametry uruchomienia
    return run_job(JOB_NAME, params, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start