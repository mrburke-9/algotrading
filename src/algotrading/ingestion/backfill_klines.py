"""Backfill świec z Binance Futures do raw.binance_klines, przyrostowo według watermarków."""

import logging  # komunikaty o postępie
from datetime import datetime, timezone  # operacje na czasie w UTC
from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)
from psycopg.types.json import Jsonb  # zapis list/słowników do kolumn jsonb

from algotrading.core.app_config import load_app_config  # parametry z settings.toml
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.core.watermarks import get_watermark, set_watermark  # watermarki
from algotrading.ingestion.binance_client import BinanceClient  # klient API

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "backfill_klines"  # nazwa zadania w meta.pipeline_runs
SOURCE = "binance_futures"  # źródło w meta.watermarks
DATASET = "klines"  # zbiór danych w meta.watermarks
ENDPOINT = "/fapi/v1/klines"  # ścieżka API świec

INTERVAL_MS = {  # długość interwału w milisekundach
    "1m": 60_000,  # 1 minuta
    "5m": 300_000,  # 5 minut
    "15m": 900_000,  # 15 minut
    "1h": 3_600_000,  # 1 godzina
    "4h": 14_400_000,  # 4 godziny
    "1d": 86_400_000,  # 1 dzień
}

OPEN_TIME = 0  # indeks czasu otwarcia w tablicy świecy Binance
CLOSE_TIME = 6  # indeks czasu zamknięcia


def to_ms(dt: datetime) -> int:  # datetime -> milisekundy od 1970 (format Binance)
    return int(dt.timestamp() * 1000)  # sekundy razy 1000


def from_ms(ms: int) -> datetime:  # milisekundy od 1970 -> datetime w UTC
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)  # sekundy ze strefą UTC


def backfill_symbol(  # pobiera wszystkie brakujące świece jednego symbolu
    conn: psycopg.Connection,  # połączenie z bazą
    client: BinanceClient,  # klient API
    run_id: UUID,  # bieżące uruchomienie
    symbol: str,  # np. 'BTCUSDT'
    interval: str,  # np. '1m'
    default_start: datetime,  # start, gdy brak watermarku
    limit: int,  # świec na zapytanie
    counters: RunCounters,  # liczniki do aktualizacji
) -> None:
    step_ms = INTERVAL_MS[interval]  # długość świecy w ms
    start = get_watermark(conn, SOURCE, DATASET, symbol, interval) or default_start  # od watermarku albo od daty z konfiguracji
    start_ms = to_ms(start)  # format Binance

    while True:  # pętla paginacji
        params = {"symbol": symbol, "interval": interval, "startTime": start_ms, "limit": limit}  # parametry zapytania
        candles = client.get(ENDPOINT, params)  # lista świec
        counters.rows_fetched += len(candles)  # liczymy pobrane

        now_ms = to_ms(datetime.now(timezone.utc))  # bieżący czas
        closed = [c for c in candles if c[CLOSE_TIME] < now_ms]  # tylko zamknięte świece
        if not closed:  # brak zamkniętych = jesteśmy na bieżąco
            break  # koniec

        new_watermark_ms = closed[-1][OPEN_TIME] + step_ms  # następna oczekiwana świeca (granica wyłączna)

        with conn.transaction():  # raw + watermark razem: albo oba, albo nic
            conn.execute(  # zapis całej odpowiedzi do raw
                """
                INSERT INTO raw.binance_klines
                    (run_id, endpoint, symbol, interval, request_params, record_count, payload)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (run_id, ENDPOINT, symbol, interval, Jsonb(params), len(candles), Jsonb(candles)),  # odpowiedź bez zmian
            )
            set_watermark(conn, SOURCE, DATASET, symbol, from_ms(new_watermark_ms), run_id, interval)  # przesunięcie watermarku
        counters.rows_written += 1  # jedna odpowiedź = jeden wiersz raw

        log.info("%s: +%d świec, watermark -> %s", symbol, len(closed), from_ms(new_watermark_ms).isoformat())  # postęp
        start_ms = new_watermark_ms  # następne zapytanie od nowego watermarku

        if len(candles) < limit:  # niepełna odpowiedź = doszliśmy do teraźniejszości
            break  # koniec


def run() -> RunCounters:  # wykonuje backfill dla wszystkich symboli; przy błędzie zgłasza wyjątek
    cfg = load_app_config().binance  # sekcja [binance]
    if cfg.kline_interval not in INTERVAL_MS:  # nieobsługiwany interwał
        raise ValueError(f"Nieobsługiwany interwał: {cfg.kline_interval}")  # błąd konfiguracji

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca zadania
        with BinanceClient(cfg.base_url, cfg.weight_limit_per_minute, cfg.weight_safety_ratio) as client:  # klient API
            try:  # pobieranie
                for symbol in cfg.symbols:  # każdy symbol
                    backfill_symbol(  # brakujące świece symbolu
                        conn, client, run_id, symbol, cfg.kline_interval,
                        cfg.backfill_start, cfg.request_limit, counters,
                    )
            finally:  # zawsze, także po błędzie
                counters.api_requests = client.requests  # liczba zapytań
                counters.retries = client.retries  # liczba ponowień

    params = {  # parametry zapisywane w meta.pipeline_runs
        "symbols": cfg.symbols,  # symbole
        "interval": cfg.kline_interval,  # interwał
        "default_start": cfg.backfill_start.isoformat(),  # data startu jako tekst
    }
    return run_job(JOB_NAME, params, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start