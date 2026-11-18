"""Testy jakości tabeli silver.klines - uruchamiane po każdej transformacji."""

import logging  # komunikaty
from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)

from algotrading.core.app_config import load_app_config  # konfiguracja
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.ingestion.backfill_klines import INTERVAL_MS  # długości interwałów
from algotrading.quality.framework import Check, raise_on_errors, report, run_checks  # silnik testów

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "dq_silver_klines"  # nazwa zadania w meta.pipeline_runs
TABLE = "silver.klines"  # testowana tabela
FRESHNESS_LIMIT = "15 minutes"  # maks. dopuszczalny wiek ostatniej świecy

# Wspólne zapytanie "ile wierszy sprawdzamy" dla testów wierszowych
ALL_ROWS = "SELECT count(*) FROM silver.klines WHERE interval = %(interval)s"

CHECKS = [  # lista testów; kolejność = kolejność w raporcie
    Check(
        name="klines_no_gaps",  # brak dziur w szeregu czasowym
        target_table=TABLE, target_column="open_time",  # testowana kolumna
        rule_type="completeness", severity="warn",  # dziury bywają prawdziwe (przerwy giełdy), więc tylko ostrzeżenie
        checked_sql=ALL_ROWS,  # sprawdzamy wszystkie świece
        bad_rows_sql="""
            SELECT symbol, prev_open_time AS gap_after, open_time AS gap_until,
                   open_time - prev_open_time AS gap_length
            FROM (
                SELECT symbol, open_time,
                       lag(open_time) OVER (PARTITION BY symbol ORDER BY open_time) AS prev_open_time
                FROM silver.klines
                WHERE interval = %(interval)s
            ) AS t
            WHERE open_time - prev_open_time > %(step)s::interval
        """,  # lag() = poprzednia świeca tego samego symbolu; odstęp większy niż interwał = dziura
    ),
    Check(
        name="klines_freshness",  # czy dane są aktualne
        target_table=TABLE, target_column="open_time",  # testowana kolumna
        rule_type="freshness", severity="error",  # nieaktualne dane = agent nie powinien podejmować decyzji
        checked_sql="SELECT cardinality(%(symbols)s::text[])",  # sprawdzamy każdy symbol z konfiguracji
        bad_rows_sql=f"""
            SELECT s.symbol, max(k.open_time) AS last_open_time
            FROM unnest(%(symbols)s::text[]) AS s(symbol)
            LEFT JOIN silver.klines AS k
                   ON k.symbol = s.symbol AND k.interval = %(interval)s
            GROUP BY s.symbol
            HAVING max(k.open_time) IS NULL
                OR max(k.open_time) < now() - interval '{FRESHNESS_LIMIT}'
        """,  # LEFT JOIN łapie też symbol bez żadnych danych (max = NULL)
    ),
    Check(
        name="klines_ohlc_consistency",  # spójność cen w świecy
        target_table=TABLE, target_column=None,  # dotyczy kilku kolumn naraz
        rule_type="domain", severity="error",  # błędne ceny = błędne wskaźniki i decyzje
        checked_sql=ALL_ROWS,  # wszystkie świece
        bad_rows_sql="""
            SELECT symbol, open_time, open, high, low, close
            FROM silver.klines
            WHERE interval = %(interval)s
              AND (high < greatest(open, close)
                   OR low > least(open, close)
                   OR low <= 0)
        """,  # maksimum nie może być niższe od otwarcia/zamknięcia, minimum nie może być wyższe, cena musi być dodatnia
    ),
    Check(
        name="klines_close_time_consistency",  # spójność czasu zamknięcia z interwałem
        target_table=TABLE, target_column="close_time",  # testowana kolumna
        rule_type="domain", severity="error",  # niezgodność = zły interwał albo błąd parsowania
        checked_sql=ALL_ROWS,  # wszystkie świece
        bad_rows_sql="""
            SELECT symbol, open_time, close_time
            FROM silver.klines
            WHERE interval = %(interval)s
              AND close_time <> open_time + %(step)s::interval - interval '1 millisecond'
        """,  # Binance: koniec świecy = początek + interwał - 1 ms
    ),
    Check(
        name="klines_volume_range",  # dozwolone zakresy wolumenów
        target_table=TABLE, target_column=None,  # kilka kolumn
        rule_type="range", severity="error",  # ujemny wolumen jest niemożliwy
        checked_sql=ALL_ROWS,  # wszystkie świece
        bad_rows_sql="""
            SELECT symbol, open_time, volume, quote_volume, trade_count, taker_buy_base_volume
            FROM silver.klines
            WHERE interval = %(interval)s
              AND (volume < 0
                   OR quote_volume < 0
                   OR trade_count < 0
                   OR taker_buy_base_volume < 0
                   OR taker_buy_base_volume > volume)
        """,  # kupno takerów jest częścią całego wolumenu, więc nie może go przekraczać
    ),
    Check(
        name="klines_accepted_values",  # tylko znane symbole i interwały
        target_table=TABLE, target_column="symbol",  # testowana kolumna
        rule_type="accepted_values", severity="error",  # obcy symbol = błąd konfiguracji lub danych
        checked_sql="SELECT count(*) FROM silver.klines",  # cała tabela, bez filtra interwału
        bad_rows_sql="""
            SELECT symbol, interval, open_time
            FROM silver.klines
            WHERE NOT (symbol = ANY(%(symbols)s))
               OR NOT (interval = ANY(%(accepted_intervals)s))
        """,  # ANY = "równy któremukolwiek elementowi listy"
    ),
    Check(
        name="klines_price_jump",  # podejrzanie duży skok ceny
        target_table=TABLE, target_column="close",  # testowana kolumna
        rule_type="domain", severity="warn",  # może być prawdziwy (krach), więc tylko ostrzeżenie do ręcznej weryfikacji
        checked_sql=ALL_ROWS,  # wszystkie świece
        bad_rows_sql="""
            SELECT symbol, open_time, prev_close, close,
                   round(close / prev_close - 1, 4) AS change
            FROM (
                SELECT symbol, open_time, close,
                       lag(close) OVER (PARTITION BY symbol ORDER BY open_time) AS prev_close
                FROM silver.klines
                WHERE interval = %(interval)s
            ) AS t
            WHERE prev_close > 0
              AND abs(close / prev_close - 1) > 0.2
        """,  # zmiana zamknięcia o ponad 20 procent względem poprzedniej świecy
    ),
]



def run() -> RunCounters:  # wykonuje testy; przy niezaliczonym teście 'error' zgłasza DataQualityError
    cfg = load_app_config().binance  # konfiguracja
    params = {  # parametry zapytań testowych
        "symbols": cfg.symbols,  # symbole
        "interval": cfg.kline_interval,  # interwał
        "step": f"{INTERVAL_MS[cfg.kline_interval]} milliseconds",  # długość interwału dla PostgreSQL
        "accepted_intervals": list(INTERVAL_MS),  # dozwolone interwały
    }

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        results = run_checks(conn, run_id, CHECKS, params)  # wykonanie i zapis wyników
        counters.rows_fetched = sum(r.checked_rows for r in results)  # sprawdzone wiersze
        counters.rows_written = len(results)  # zapisane wyniki
        report(results)  # raport w logach
        raise_on_errors(results)  # wyjątek przy niezaliczonym teście blokującym

    return run_job(JOB_NAME, {"table": TABLE, "checks": len(CHECKS)}, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start