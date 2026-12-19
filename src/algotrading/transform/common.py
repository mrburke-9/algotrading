"""Wspólny mechanizm przyrostowej transformacji raw -> silver (okno po ingested_at + watermark)."""

import logging
from datetime import datetime, timezone
from uuid import UUID

import psycopg

from algotrading.core.jobs import run_job
from algotrading.core.runs import RunCounters
from algotrading.core.watermarks import get_watermark, set_watermark

log = logging.getLogger(__name__)

WM_SOURCE = "transform"
WM_SYMBOL = "all"
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
SAFETY_LAG = "1 minute"


def run_incremental_transform(
    job_name: str,
    raw_table: str,
    target_table: str,
    transform_sql: str,
) -> RunCounters:
    count_sql = f"SELECT count(*) FROM {raw_table} WHERE ingested_at > %(lower)s AND ingested_at <= %(upper)s"

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        with conn.transaction():
            lower = get_watermark(conn, WM_SOURCE, target_table, WM_SYMBOL) or EPOCH
            upper = conn.execute("SELECT now() - %s::interval", (SAFETY_LAG,)).fetchone()[0]
            if lower >= upper:
                log.info("%s: brak nowych danych", target_table)
                return
            window = {"lower": lower, "upper": upper, "run_id": run_id}
            counters.rows_fetched = conn.execute(count_sql, window).fetchone()[0]
            counters.rows_written = conn.execute(transform_sql, window).rowcount
            set_watermark(conn, WM_SOURCE, target_table, WM_SYMBOL, upper, run_id)
            log.info("%s -> %s: %d odpowiedzi -> %d wierszy", raw_table, target_table, counters.rows_fetched, counters.rows_written)

    return run_job(job_name, {"source": raw_table, "target": target_table}, work)
