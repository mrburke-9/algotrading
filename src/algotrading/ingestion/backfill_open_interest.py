"""Backfill historii open interest (liczby otwartych pozycji) z Binance Futures do raw.binance_open_interest."""

import logging  # komunikaty o postępie
from datetime import datetime, timedelta, timezone  # czas w UTC i różnice czasu
from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)
from psycopg.types.json import Jsonb  # zapis odpowiedzi do kolumny jsonb

from algotrading.core.app_config import load_app_config  # konfiguracja
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.core.watermarks import get_watermark, set_watermark  # watermarki
from algotrading.ingestion.backfill_klines import INTERVAL_MS, from_ms, to_ms  # długości okresów i konwersje czasu
from algotrading.ingestion.binance_client import BinanceClient  # klient API

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "backfill_open_interest"  # nazwa zadania w meta.pipeline_runs
SOURCE = "binance_futures"  # źródło w meta.watermarks
DATASET = "open_interest"  # zbiór danych w meta.watermarks
ENDPOINT = "/futures/data/openInterestHist"  # ścieżka API historii OI
MAX_HISTORY = timedelta(days=29)  # Binance udostępnia tylko ok. ostatni miesiąc; 29 dni z zapasem, żeby nie dostać błędu


def backfill_symbol(  # pobiera brakującą historię OI jednego symbolu
    conn: psycopg.Connection,  # połączenie z bazą
    client: BinanceClient,  # klient API
    run_id: UUID,  # bieżące uruchomienie
    symbol: str,  # np. 'BTCUSDT'
    period: str,  # okres agregacji, np. '5m'
    default_start: datetime,  # start, gdy brak watermarku
    limit: int,  # rekordów na zapytanie
    counters: RunCounters,  # liczniki
) -> None:
    step_ms = INTERVAL_MS[period]  # długość okresu w ms
    earliest = datetime.now(timezone.utc) - MAX_HISTORY  # najstarszy moment, jaki Binance jeszcze zwróci
    start = max(get_watermark(conn, SOURCE, DATASET, symbol, period) or default_start, earliest)  # nie wcześniej niż dostępna historia
    start_ms = to_ms(start)  # format Binance

    while True:  # pętla paginacji po oknach czasowych
        now_ms = to_ms(datetime.now(timezone.utc))  # bieżący czas
        if start_ms >= now_ms:  # doszliśmy do teraźniejszości
            break  # koniec
        end_ms = min(start_ms + step_ms * limit - 1, now_ms)  # koniec okna: tyle okresów, ile mieści się w jednym zapytaniu
        params = {"symbol": symbol, "period": period, "startTime": start_ms, "endTime": end_ms, "limit": limit}  # parametry
        records = client.get(ENDPOINT, params)  # lista słowników: symbol, sumOpenInterest, sumOpenInterestValue, timestamp
        counters.rows_fetched += len(records)  # liczymy pobrane

        if records:  # są dane w tym oknie
            new_watermark_ms = max(r["timestamp"] for r in records) + step_ms  # następny oczekiwany pomiar
            with conn.transaction():  # raw + watermark razem
                conn.execute(  # zapis całej odpowiedzi do raw
                    """
                    INSERT INTO raw.binance_open_interest
                        (run_id, endpoint, symbol, period, request_params, record_count, payload)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (run_id, ENDPOINT, symbol, period, Jsonb(params), len(records), Jsonb(records)),  # odpowiedź bez zmian
                )
                set_watermark(conn, SOURCE, DATASET, symbol, from_ms(new_watermark_ms), run_id, period)  # przesunięcie watermarku
            counters.rows_written += 1  # jedna odpowiedź = jeden wiersz raw
            log.info("%s: +%d pomiarów OI, watermark -> %s", symbol, len(records), from_ms(new_watermark_ms).isoformat())  # postęp
            start_ms = new_watermark_ms  # następne okno od nowego watermarku
        else:  # puste okno (np. przerwa po stronie Binance)
            start_ms = end_ms + 1  # przesuwamy okno dalej; watermark zostaje - test kompletności wykaże dziurę

        if end_ms >= now_ms:  # to było ostatnie okno
            break  # koniec


def run() -> RunCounters:  # wykonuje backfill OI dla wszystkich symboli
    cfg = load_app_config().binance  # konfiguracja
    if cfg.oi_period not in INTERVAL_MS:  # nieobsługiwany okres
        raise ValueError(f"Nieobsługiwany okres OI: {cfg.oi_period}")  # błąd konfiguracji

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        with BinanceClient(cfg.base_url, cfg.weight_limit_per_minute, cfg.weight_safety_ratio) as client:  # klient API
            try:  # pobieranie
                for symbol in cfg.symbols:  # każdy symbol
                    backfill_symbol(  # historia symbolu
                        conn, client, run_id, symbol, cfg.oi_period,
                        cfg.backfill_start, cfg.oi_limit, counters,
                    )
            finally:  # zawsze
                counters.api_requests = client.requests  # liczba zapytań
                counters.retries = client.retries  # liczba ponowień

    params = {"symbols": cfg.symbols, "period": cfg.oi_period, "default_start": cfg.backfill_start.isoformat()}  # parametry uruchomienia
    return run_job(JOB_NAME, params, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start