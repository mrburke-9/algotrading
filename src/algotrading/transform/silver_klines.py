"""Transformacja raw.binance_klines -> silver.klines: przyrostowo, idempotentnie, w jednej transakcji."""

import logging  # komunikaty o przebiegu
import sys  # kod wyjścia
from datetime import datetime, timezone  # domyślny początek, gdy brak watermarku

from algotrading.core.db import get_connection  # połączenie z bazą
from algotrading.core.runs import RunCounters, finish_run, start_run  # rejestr uruchomień
from algotrading.core.watermarks import get_watermark, set_watermark  # watermarki

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "transform_silver_klines"  # nazwa zadania w meta.pipeline_runs
WM_SOURCE = "transform"  # "źródło" watermarku - etap przetwarzania, nie zewnętrzne API
WM_DATASET = "silver.klines"  # tabela docelowa
WM_SYMBOL = "all"  # jeden watermark dla wszystkich symboli (przetwarzamy raw całościowo)
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)  # początek czasu - pierwsze uruchomienie bierze cały raw
SAFETY_LAG = "1 minute"  # nie przetwarzamy zapisów z ostatniej minuty - mogą należeć do jeszcze trwających transakcji

COUNT_SQL = """
SELECT count(*) FROM raw.binance_klines
WHERE ingested_at > %(lower)s AND ingested_at <= %(upper)s
"""  # liczba odpowiedzi raw w przetwarzanym oknie (do licznika rows_fetched)

TRANSFORM_SQL = """
WITH batch AS (
    -- odpowiedzi raw z okna czasowego, rozpakowane: jeden wiersz = jedna świeca (element tablicy JSON)
    SELECT r.symbol, r.interval, r.ingested_at, c.candle
    FROM raw.binance_klines AS r
    CROSS JOIN LATERAL jsonb_array_elements(r.payload) AS c(candle)
    WHERE r.ingested_at > %(lower)s
      AND r.ingested_at <= %(upper)s
),
parsed AS (
    -- pola tablicy Binance zamienione na kolumny z właściwymi typami
    SELECT
        symbol,
        interval,
        ingested_at,
        to_timestamp((candle->>0)::bigint / 1000.0) AS open_time,          -- pole 0: czas otwarcia w ms -> timestamptz (UTC)
        to_timestamp((candle->>6)::bigint / 1000.0) AS close_time,         -- pole 6: czas zamknięcia w ms
        (candle->>1)::numeric  AS open,                                     -- pole 1: cena otwarcia (Binance zwraca tekst)
        (candle->>2)::numeric  AS high,                                     -- pole 2: maksimum
        (candle->>3)::numeric  AS low,                                      -- pole 3: minimum
        (candle->>4)::numeric  AS close,                                    -- pole 4: zamknięcie
        (candle->>5)::numeric  AS volume,                                   -- pole 5: wolumen w walucie bazowej
        (candle->>7)::numeric  AS quote_volume,                             -- pole 7: wolumen w USDT
        (candle->>8)::integer  AS trade_count,                              -- pole 8: liczba transakcji
        (candle->>9)::numeric  AS taker_buy_base_volume,                    -- pole 9: wolumen kupna takerów (baza)
        (candle->>10)::numeric AS taker_buy_quote_volume                    -- pole 10: wolumen kupna takerów (USDT)
    FROM batch
),
latest AS (
    -- tylko świece zamknięte w chwili pobrania; przy duplikatach najnowsza wersja
    SELECT DISTINCT ON (symbol, interval, open_time) *
    FROM parsed
    WHERE close_time < ingested_at
    ORDER BY symbol, interval, open_time, ingested_at DESC
)
INSERT INTO silver.klines (
    symbol, interval, open_time, close_time, open, high, low, close,
    volume, quote_volume, trade_count, taker_buy_base_volume, taker_buy_quote_volume,
    source_run_id
)
SELECT
    symbol, interval, open_time, close_time, open, high, low, close,
    volume, quote_volume, trade_count, taker_buy_base_volume, taker_buy_quote_volume,
    %(run_id)s
FROM latest
ON CONFLICT (symbol, interval, open_time) DO UPDATE SET
    -- świeca już istnieje: nadpisujemy wartościami z nowszego pobrania
    close_time             = EXCLUDED.close_time,
    open                   = EXCLUDED.open,
    high                   = EXCLUDED.high,
    low                    = EXCLUDED.low,
    close                  = EXCLUDED.close,
    volume                 = EXCLUDED.volume,
    quote_volume           = EXCLUDED.quote_volume,
    trade_count            = EXCLUDED.trade_count,
    taker_buy_base_volume  = EXCLUDED.taker_buy_base_volume,
    taker_buy_quote_volume = EXCLUDED.taker_buy_quote_volume,
    source_run_id          = EXCLUDED.source_run_id,
    updated_at             = now()
"""  # całe przetwarzanie w jednym poleceniu SQL - baza robi to dużo szybciej niż pętla w Pythonie


def main() -> None:  # punkt wejścia
    logging.basicConfig(  # konfiguracja logów
        level=logging.INFO,  # od poziomu INFO
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",  # czas, poziom, moduł, treść
    )
    counters = RunCounters()  # zerowe liczniki
    with get_connection(autocommit=True) as conn:  # autocommit dla wpisu uruchomienia; dane w jawnej transakcji niżej
        run_id = start_run(conn, JOB_NAME, {"target": "silver.klines"})  # rejestracja startu
        try:  # wszystko, co może się nie udać
            with conn.transaction():  # zapis do silver i przesunięcie watermarku razem: albo oba, albo nic
                lower = get_watermark(conn, WM_SOURCE, WM_DATASET, WM_SYMBOL) or EPOCH  # od kiedy przetwarzać
                upper = conn.execute(  # do kiedy przetwarzać: teraz minus margines bezpieczeństwa
                    "SELECT now() - %s::interval", (SAFETY_LAG,)  # czas serwera bazy, ten sam co w ingested_at
                ).fetchone()[0]  # pierwsza kolumna pierwszego wiersza
                if lower >= upper:  # okno puste - nic nowego do przetworzenia
                    log.info("Brak nowych danych w raw")  # informacja
                else:  # jest co przetwarzać
                    window = {"lower": lower, "upper": upper, "run_id": run_id}  # parametry nazwane dla zapytań SQL
                    counters.rows_fetched = conn.execute(COUNT_SQL, window).fetchone()[0]  # ile odpowiedzi raw w oknie
                    result = conn.execute(TRANSFORM_SQL, window)  # właściwa transformacja
                    counters.rows_written = result.rowcount  # ile świec wstawiono lub zaktualizowano
                    set_watermark(conn, WM_SOURCE, WM_DATASET, WM_SYMBOL, upper, run_id)  # przesunięcie watermarku
                    log.info(  # podsumowanie
                        "Przetworzono %d odpowiedzi raw -> %d świec w silver (okno %s - %s)",
                        counters.rows_fetched, counters.rows_written, lower.isoformat(), upper.isoformat(),
                    )
        except Exception as exc:  # dowolny błąd - transakcja została już wycofana automatycznie
            log.exception("Transformacja nie powiodła się")  # pełny ślad błędu
            finish_run(conn, run_id, "failed", counters, f"{type(exc).__name__}: {exc}")  # zapis błędu
            sys.exit(1)  # kod błędu
        finish_run(conn, run_id, "success", counters)  # sukces


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start