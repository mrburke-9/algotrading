"""Wspólny mechanizm przyrostowej transformacji raw -> silver (okno po ingested_at + watermark)."""

import logging  # komunikaty
from datetime import datetime, timezone  # domyślny początek okna
from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)

from algotrading.core.jobs import run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.core.watermarks import get_watermark, set_watermark  # watermarki

log = logging.getLogger(__name__)  # logger modułu

WM_SOURCE = "transform"  # "źródło" watermarku dla etapów przetwarzania
WM_SYMBOL = "all"  # jedna transformacja obejmuje wszystkie symbole
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)  # pierwsze uruchomienie bierze cały raw
SAFETY_LAG = "1 minute"  # pomijamy zapisy z ostatniej minuty (mogą należeć do trwających transakcji)


def run_incremental_transform(  # wykonuje transformację w oknie (watermark, teraz - margines]
    job_name: str,  # nazwa zadania w meta.pipeline_runs
    raw_table: str,  # tabela źródłowa w raw, np. 'raw.binance_funding'
    target_table: str,  # tabela docelowa w silver - jednocześnie klucz watermarku
    transform_sql: str,  # zapytanie z parametrami %(lower)s, %(upper)s, %(run_id)s
) -> RunCounters:
    count_sql = f"SELECT count(*) FROM {raw_table} WHERE ingested_at > %(lower)s AND ingested_at <= %(upper)s"  # odpowiedzi w oknie; nazwa tabeli to stała z kodu, nie dane od użytkownika

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        with conn.transaction():  # silver + watermark razem
            lower = get_watermark(conn, WM_SOURCE, target_table, WM_SYMBOL) or EPOCH  # od kiedy
            upper = conn.execute("SELECT now() - %s::interval", (SAFETY_LAG,)).fetchone()[0]  # do kiedy
            if lower >= upper:  # puste okno
                log.info("%s: brak nowych danych", target_table)  # informacja
                return  # koniec
            window = {"lower": lower, "upper": upper, "run_id": run_id}  # parametry zapytań
            counters.rows_fetched = conn.execute(count_sql, window).fetchone()[0]  # odpowiedzi raw w oknie
            counters.rows_written = conn.execute(transform_sql, window).rowcount  # wiersze wstawione/zaktualizowane
            set_watermark(conn, WM_SOURCE, target_table, WM_SYMBOL, upper, run_id)  # przesunięcie watermarku
            log.info("%s -> %s: %d odpowiedzi -> %d wierszy", raw_table, target_table, counters.rows_fetched, counters.rows_written)  # podsumowanie

    return run_job(job_name, {"source": raw_table, "target": target_table}, work)  # wykonanie z rejestracją