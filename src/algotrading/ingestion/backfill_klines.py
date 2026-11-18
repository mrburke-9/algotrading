import logging  # komunikaty o postępie
import sys  # kod wyjścia programu
from datetime import datetime, timezone  # operacje na czasie w UTC
from uuid import UUID  # typ identyfikatora uruchomienia
import psycopg  # typ połączenia (do adnotacji)
from psycopg.types.json import Jsonb  # zapis list/słowników do kolumn jsonb
from algotrading.core.app_config import load_app_config  # parametry z settings.toml
from algotrading.core.db import get_connection  # połączenie z bazą
from algotrading.core.runs import RunCounters, finish_run, start_run  # rejestr uruchomień
from algotrading.ingestion.binance_client import BinanceClient  # klient API

log = logging.getLogger(__name__)  # logger tego modułu

JOB_NAME = "backfill_klines"  # nazwa zadania w meta.pipeline_runs
SOURCE = "binance_futures" 
DATASET = "klines"  
ENDPOINT = "/fapi/v1/klines"  # ścieżka API świec

INTERVAL_MS = {  # długość interwału w milisekundach
    "1m": 60_000,  # 1 minuta
    "5m": 300_000,  # 5 minut
    "15m": 900_000,  # 15 minut
    "1h": 3_600_000,  # 1 godzina
    "4h": 14_400_000,  # 4 godziny
    "1d": 86_400_000,  # 1 dzień
}

# Indeksy pól w tablicy świecy zwracanej przez Binance
OPEN_TIME = 0  # czas otwarcia (ms od 1970-01-01 UTC)
CLOSE_TIME = 6  # czas zamknięcia (ms)


def to_ms(dt: datetime) -> int:  # datetime -> milisekundy od 1970
    return int(dt.timestamp() * 1000)  # timestap zwraca sekundy, więc trzeba mnożyć przez 1000


def from_ms(ms: int) -> datetime:  # milisekundy od 1970 -> datetime w UTC
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)  # dzielimy na sekundy i ustawiamy strefę UTC


def get_watermark(conn: psycopg.Connection, symbol: str, interval: str) -> datetime | None:  # odczytanie watermarka
    row = conn.execute(  # zapytanie o bieżący watermark
        """
        SELECT high_watermark FROM meta.watermarks
        WHERE source = %s AND dataset = %s AND symbol = %s AND interval = %s
        """,
        (SOURCE, DATASET, symbol, interval),  # identyfikator strumienia
    ).fetchone()  # jeden wiersz albo None
    return row[0] if row else None  # wartość watermarku albo None, gdy strumień jest nowy


def backfill_symbol(  # pobiera wszystkie brakujące świece jednego symbolu
    conn: psycopg.Connection,  # połączenie z bazą (autocommit, transakcje otwieramy jawnie)
    client: BinanceClient,  # klient API
    run_id: UUID,  # bieżące uruchomienie
    symbol: str,  # np. 'BTCUSDT'
    interval: str,  # np. '1m'
    default_start: datetime,  # start, gdy brak watermarku
    limit: int,  # świec na zapytanie
    counters: RunCounters,  # liczniki do aktualizacji
) -> None:
    step_ms = INTERVAL_MS[interval]  # długość jednej świecy w ms
    start = get_watermark(conn, symbol, interval) or default_start  # kontynuujemy od watermarku albo zaczynamy od daty z konfiguracji
    start_ms = to_ms(start)  # format Binance
    log.info("%s %s: start od %s", symbol, interval, start.isoformat())  # informacja, skąd zaczynamy

    while True:  # pętla paginacji - jedna iteracja = jedno zapytanie
        params = {"symbol": symbol, "interval": interval, "startTime": start_ms, "limit": limit}  # parametry zapytania
        candles = client.get(ENDPOINT, params)  # lista świec; każda świeca to lista pól
        counters.rows_fetched += len(candles)  # liczymy pobrane świece

        now_ms = to_ms(datetime.now(timezone.utc))  # bieżący czas
        closed = [c for c in candles if c[CLOSE_TIME] < now_ms]  # tylko świece już zamknięte - trwająca świeca ma niepełne dane
        if not closed:  # brak zamkniętych świec = jesteśmy na bieżąco
            break  # koniec paginacji

        new_watermark_ms = closed[-1][OPEN_TIME] + step_ms  # następna oczekiwana świeca (granica wyłączna)

        with conn.transaction():  # zapis raw i przesunięcie watermarku razem: albo oba, albo nic
            conn.execute(  # zapis całej odpowiedzi do warstwy raw
                """
                INSERT INTO raw.binance_klines
                    (run_id, endpoint, symbol, interval, request_params, record_count, payload)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (run_id, ENDPOINT, symbol, interval, Jsonb(params), len(candles), Jsonb(candles)),  # payload bez zmian, także z trwającą świecą
            )
            conn.execute(  # wstawienie lub aktualizacja watermarku (upsert)
                """
                INSERT INTO meta.watermarks (source, dataset, symbol, interval, high_watermark, last_run_id)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (source, dataset, symbol, interval)
                DO UPDATE SET high_watermark = EXCLUDED.high_watermark,
                              last_run_id    = EXCLUDED.last_run_id,
                              updated_at     = now()
                """,  # EXCLUDED = wartości, które próbowaliśmy wstawić
                (SOURCE, DATASET, symbol, interval, from_ms(new_watermark_ms), run_id),  # nowy stan strumienia
            )
        counters.rows_written += 1  # jedna odpowiedź = jeden wiersz w raw

        log.info("%s: +%d świec, watermark -> %s", symbol, len(closed), from_ms(new_watermark_ms).isoformat())  # postęp
        start_ms = new_watermark_ms  # następne zapytanie zaczyna od nowego watermarku

        if len(candles) < limit:  # odpowiedź niepełna = doszliśmy do teraźniejszości
            break  # koniec paginacji


def main() -> None:  # punkt wejścia
    logging.basicConfig(  # konfiguracja logów na konsolę
        level=logging.INFO,  # od poziomu INFO
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",  # czas, poziom, moduł, treść
    )
    cfg = load_app_config().binance  # sekcja [binance] z settings.toml
    if cfg.kline_interval not in INTERVAL_MS:  # nieobsługiwany interwał
        sys.exit(f"Nieobsługiwany interwał: {cfg.kline_interval}")  # kończymy z czytelnym komunikatem

    counters = RunCounters()  # zerowe liczniki
    with get_connection(autocommit=True) as conn:  # autocommit: wpis uruchomienia widoczny od razu, nawet gdy później coś padnie
        run_id = start_run(  # rejestruje start uruchomienia
            conn,  # połączenie
            JOB_NAME,  # nazwa zadania
            {  # parametry zapisane w kolumnie params (jsonb)
                "symbols": cfg.symbols,  # lista symboli
                "interval": cfg.kline_interval,  # interwał
                "default_start": cfg.backfill_start.isoformat(),  # data jako tekst (JSON nie ma typu daty)
            },
        )
        log.info("Start uruchomienia %s", run_id)  # identyfikator do odszukania w bazie

        try:  # wszystko, co może się nie udać
            with BinanceClient(cfg.base_url, cfg.weight_limit_per_minute, cfg.weight_safety_ratio) as client:  # klient zamknie się sam
                try:  # wewnętrzny blok, żeby zawsze przepisać liczniki klienta
                    for symbol in cfg.symbols:  # po kolei każdy symbol
                        backfill_symbol(  # pobranie brakujących świec
                            conn, client, run_id, symbol, cfg.kline_interval,  # połączenie, klient, uruchomienie, symbol, interwał
                            cfg.backfill_start, cfg.request_limit, counters,  # start domyślny, limit, liczniki
                        )
                finally:  # wykonuje się zawsze, także po błędzie
                    counters.api_requests = client.requests  # liczba zapytań z klienta
                    counters.retries = client.retries  # liczba ponowień z klienta
        except KeyboardInterrupt:  # użytkownik nacisnął Ctrl+C
            finish_run(conn, run_id, "aborted", counters, "Przerwane przez użytkownika")  # zapis stanu: przerwane
            log.warning("Przerwano - watermarki wskazują miejsce, od którego wznowić")  # dzięki transakcjom nic nie jest w połowie
            sys.exit(130)  # standardowy kod wyjścia po Ctrl+C
        except Exception as exc:  # każdy inny błąd
            log.exception("Backfill nie powiódł się")  # pełny ślad błędu w logach
            finish_run(conn, run_id, "failed", counters, f"{type(exc).__name__}: {exc}")  # zapis błędu (typ + treść, nigdy pusty)
            sys.exit(1)  # kod wyjścia oznaczający błąd

        finish_run(conn, run_id, "success", counters)  # wszystko się udało
        log.info("Zakończono: %s", counters)  # podsumowanie liczników


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start