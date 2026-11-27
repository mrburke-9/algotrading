"""Testy jakości tabel silver.funding_rates i silver.open_interest."""

import logging  # komunikaty
from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)

from algotrading.core.app_config import load_app_config  # konfiguracja
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.ingestion.backfill_klines import INTERVAL_MS  # długości okresów
from algotrading.quality.framework import Check, raise_on_errors, report, run_checks  # silnik testów

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "dq_silver_derivatives"  # nazwa zadania
FUNDING = "silver.funding_rates"  # testowana tabela fundingu
OI = "silver.open_interest"  # testowana tabela OI

CHECKS = [  # lista testów
    Check(
        name="funding_freshness",  # czy funding jest aktualny
        target_table=FUNDING, target_column="funding_time",  # testowana kolumna
        rule_type="freshness", severity="error",  # naliczenie co 8 h (czasem 4 h) - brak przez 9 h oznacza problem
        checked_sql="SELECT cardinality(%(symbols)s::text[])",  # każdy symbol z konfiguracji
        bad_rows_sql="""
            SELECT s.symbol, max(f.funding_time) AS last_funding_time
            FROM unnest(%(symbols)s::text[]) AS s(symbol)
            LEFT JOIN silver.funding_rates AS f ON f.symbol = s.symbol
            GROUP BY s.symbol
            HAVING max(f.funding_time) IS NULL
                OR max(f.funding_time) < now() - interval '9 hours'
        """,  # symbol bez danych albo z ostatnim naliczeniem starszym niż 9 godzin
    ),
    Check(
        name="funding_value_range",  # dozwolone wartości stawki i ceny
        target_table=FUNDING, target_column=None,  # kilka kolumn
        rule_type="range", severity="error",  # Binance ogranicza stawkę; ponad 5 procent za okres to błąd danych
        checked_sql="SELECT count(*) FROM silver.funding_rates",  # wszystkie naliczenia
        bad_rows_sql="""
            SELECT symbol, funding_time, funding_rate, mark_price
            FROM silver.funding_rates
            WHERE abs(funding_rate) > 0.05
               OR mark_price <= 0
        """,  # mark_price NULL nie łamie reguły (porównanie z NULL nie jest prawdą)
    ),
    Check(
        name="oi_freshness",  # czy OI jest aktualny
        target_table=OI, target_column="ts",  # testowana kolumna
        rule_type="freshness", severity="error",  # pomiar co 5 min, łańcuch co 5 min - 30 min to duży zapas
        checked_sql="SELECT cardinality(%(symbols)s::text[])",  # każdy symbol
        bad_rows_sql="""
            SELECT s.symbol, max(o.ts) AS last_ts
            FROM unnest(%(symbols)s::text[]) AS s(symbol)
            LEFT JOIN silver.open_interest AS o
                   ON o.symbol = s.symbol AND o.period = %(oi_period)s
            GROUP BY s.symbol
            HAVING max(o.ts) IS NULL
                OR max(o.ts) < now() - interval '30 minutes'
        """,  # symbol bez danych albo z ostatnim pomiarem starszym niż 30 minut
    ),
    Check(
        name="oi_no_gaps",  # brak dziur w szeregu OI
        target_table=OI, target_column="ts",  # testowana kolumna
        rule_type="completeness", severity="warn",  # dziury bywają po stronie Binance - raportujemy, nie blokujemy
        checked_sql="SELECT count(*) FROM silver.open_interest WHERE period = %(oi_period)s",  # wszystkie pomiary
        bad_rows_sql="""
            SELECT symbol, prev_ts AS gap_after, ts AS gap_until, ts - prev_ts AS gap_length
            FROM (
                SELECT symbol, ts, lag(ts) OVER (PARTITION BY symbol ORDER BY ts) AS prev_ts
                FROM silver.open_interest
                WHERE period = %(oi_period)s
            ) AS t
            WHERE ts - prev_ts > %(oi_step)s::interval
        """,  # odstęp między kolejnymi pomiarami większy niż okres = dziura
    ),
    Check(
        name="oi_value_range",  # wartości nieujemne
        target_table=OI, target_column=None,  # kilka kolumn
        rule_type="range", severity="error",  # ujemna liczba otwartych pozycji jest niemożliwa
        checked_sql="SELECT count(*) FROM silver.open_interest",  # wszystkie pomiary
        bad_rows_sql="""
            SELECT symbol, period, ts, open_interest, open_interest_value
            FROM silver.open_interest
            WHERE open_interest < 0
               OR open_interest_value < 0
        """,  # wiersze z ujemnymi wartościami
    ),
    Check(
        name="oi_accepted_values",  # tylko znane symbole i okresy
        target_table=OI, target_column="symbol",  # testowana kolumna
        rule_type="accepted_values", severity="error",  # obcy symbol lub okres = błąd konfiguracji lub danych
        checked_sql="SELECT count(*) FROM silver.open_interest",  # wszystkie pomiary
        bad_rows_sql="""
            SELECT symbol, period, ts
            FROM silver.open_interest
            WHERE NOT (symbol = ANY(%(symbols)s))
               OR NOT (period = ANY(%(accepted_periods)s))
        """,  # symbol spoza konfiguracji albo nieobsługiwany okres
    ),
    Check(
        name="oi_price_consistency",  # spójność OI ze świecami (dwa różne endpointy)
        target_table=OI, target_column="open_interest_value",  # testowana kolumna
        rule_type="domain", severity="warn",  # rozbieżność wymaga sprawdzenia, ale nie musi oznaczać błędu
        checked_sql="""
            SELECT count(*)
            FROM silver.open_interest AS o
            JOIN silver.klines AS k
              ON k.symbol = o.symbol
             AND k.interval = %(kline_interval)s
             AND k.open_time = o.ts - %(kline_step)s::interval
            WHERE o.period = %(oi_period)s AND o.open_interest > 0
        """,  # sprawdzamy tylko pomiary, dla których istnieje świeca z tego samego momentu
        bad_rows_sql="""
            SELECT o.symbol, o.ts,
                   round(o.open_interest_value / o.open_interest, 2)               AS implied_price,
                   k.close                                                         AS kline_close,
                   round(o.open_interest_value / o.open_interest / k.close - 1, 4) AS deviation
            FROM silver.open_interest AS o
            JOIN silver.klines AS k
              ON k.symbol = o.symbol
             AND k.interval = %(kline_interval)s
             AND k.open_time = o.ts - %(kline_step)s::interval
            WHERE o.period = %(oi_period)s
              AND o.open_interest > 0
              AND abs(o.open_interest_value / o.open_interest / k.close - 1) > 0.02
        """,  # cena wynikająca z OI różni się od zamknięcia świecy o ponad 2 procent
    ),
]


def run() -> RunCounters:  # wykonuje testy; przy niezaliczonym teście 'error' zgłasza DataQualityError
    cfg = load_app_config().binance  # konfiguracja
    params = {  # parametry zapytań testowych
        "symbols": cfg.symbols,  # symbole
        "oi_period": cfg.oi_period,  # okres OI
        "oi_step": f"{INTERVAL_MS[cfg.oi_period]} milliseconds",  # długość okresu OI dla PostgreSQL
        "accepted_periods": list(INTERVAL_MS),  # obsługiwane okresy
        "kline_interval": cfg.kline_interval,  # interwał świec do testu spójności
        "kline_step": f"{INTERVAL_MS[cfg.kline_interval]} milliseconds",  # długość świecy (świeca kończąca się w momencie pomiaru OI)
    }

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        results = run_checks(conn, run_id, CHECKS, params)  # wykonanie i zapis wyników
        counters.rows_fetched = sum(r.checked_rows for r in results)  # sprawdzone wiersze
        counters.rows_written = len(results)  # zapisane wyniki
        report(results)  # raport w logach
        raise_on_errors(results)  # wyjątek przy niezaliczonym teście blokującym

    return run_job(JOB_NAME, {"tables": [FUNDING, OI], "checks": len(CHECKS)}, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start