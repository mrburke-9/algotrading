"""Backfill historii stóp finansowania (funding rate) z Binance Futures do raw.binance_funding."""

import logging  # komunikaty o postępie
from datetime import datetime, timezone  # bieżący czas w UTC
from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)
from psycopg.types.json import Jsonb  # zapis odpowiedzi do kolumny jsonb

from algotrading.core.app_config import load_app_config  # konfiguracja
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.core.watermarks import get_watermark, set_watermark  # watermarki
from algotrading.ingestion.backfill_klines import from_ms, to_ms  # konwersje czasu (wspólne z klines)
from algotrading.ingestion.binance_client import BinanceClient  # klient API

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "backfill_funding"  # nazwa zadania w meta.pipeline_runs
SOURCE = "binance_futures"  # źródło w meta.watermarks
DATASET = "funding"  # zbiór danych w meta.watermarks
ENDPOINT = "/fapi/v1/fundingRate"  # ścieżka API historii fundingu


def backfill_symbol(  # pobiera brakującą historię fundingu jednego symbolu
    conn: psycopg.Connection,  # połączenie z bazą
    client: BinanceClient,  # klient API
    run_id: UUID,  # bieżące uruchomienie
    symbol: str,  # np. 'BTCUSDT'
    default_start: datetime,  # start, gdy brak watermarku
    limit: int,  # rekordów na zapytanie
    counters: RunCounters,  # liczniki
) -> None:
    start = get_watermark(conn, SOURCE, DATASET, symbol) or default_start  # od watermarku albo od daty z konfiguracji
    start_ms = to_ms(start)  # format Binance

    while True:  # pętla paginacji
        now_ms = to_ms(datetime.now(timezone.utc))  # bieżący czas
        params = {"symbol": symbol, "startTime": start_ms, "endTime": now_ms, "limit": limit}  # zakres od watermarku do teraz
        records = client.get(ENDPOINT, params)  # lista słowników: symbol, fundingTime, fundingRate, markPrice
        counters.rows_fetched += len(records)  # liczymy pobrane rekordy
        if not records:  # brak nowych naliczeń
            break  # koniec

        last_ms = max(r["fundingTime"] for r in records)  # najpóźniejsze naliczenie w odpowiedzi (max - nie zakładamy kolejności)
        new_watermark_ms = last_ms + 1  # granica wyłączna: 1 ms po ostatnim naliczeniu (czasy fundingu nie leżą na równej siatce)

        with conn.transaction():  # raw + watermark razem
            conn.execute(  # zapis całej odpowiedzi do raw
                """
                INSERT INTO raw.binance_funding (run_id, endpoint, symbol, request_params, record_count, payload)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (run_id, ENDPOINT, symbol, Jsonb(params), len(records), Jsonb(records)),  # odpowiedź bez zmian
            )
            set_watermark(conn, SOURCE, DATASET, symbol, from_ms(new_watermark_ms), run_id)  # przesunięcie watermarku
        counters.rows_written += 1  # jedna odpowiedź = jeden wiersz raw

        log.info("%s: +%d naliczeń fundingu, watermark -> %s", symbol, len(records), from_ms(new_watermark_ms).isoformat())  # postęp
        start_ms = new_watermark_ms  # następne zapytanie od nowego watermarku
        if len(records) < limit:  # niepełna odpowiedź = koniec historii
            break  # koniec


def run() -> RunCounters:  # wykonuje backfill fundingu dla wszystkich symboli
    cfg = load_app_config().binance  # konfiguracja

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        with BinanceClient(cfg.base_url, cfg.weight_limit_per_minute, cfg.weight_safety_ratio) as client:  # klient API
            try:  # pobieranie
                for symbol in cfg.symbols:  # każdy symbol
                    backfill_symbol(conn, client, run_id, symbol, cfg.backfill_start, cfg.funding_limit, counters)  # historia symbolu
            finally:  # zawsze
                counters.api_requests = client.requests  # liczba zapytań
                counters.retries = client.retries  # liczba ponowień

    params = {"symbols": cfg.symbols, "default_start": cfg.backfill_start.isoformat()}  # parametry uruchomienia
    return run_job(JOB_NAME, params, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start