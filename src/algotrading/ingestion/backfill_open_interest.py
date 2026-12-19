"""Backfill historii open interest (liczby otwartych pozycji) z Binance Futures do raw.binance_open_interest."""

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from algotrading.core.app_config import load_app_config
from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters
from algotrading.core.watermarks import get_watermark, set_watermark
from algotrading.ingestion.backfill_klines import INTERVAL_MS, from_ms, to_ms
from algotrading.ingestion.binance_client import BinanceClient

log = logging.getLogger(__name__)

JOB_NAME = "backfill_open_interest"
SOURCE = "binance_futures"
DATASET = "open_interest"
ENDPOINT = "/futures/data/openInterestHist"
MAX_HISTORY = timedelta(days=29)


def backfill_symbol(
    conn: psycopg.Connection,
    client: BinanceClient,
    run_id: UUID,
    symbol: str,
    period: str,
    default_start: datetime,
    limit: int,
    counters: RunCounters,
) -> None:
    step_ms = INTERVAL_MS[period]
    earliest = datetime.now(timezone.utc) - MAX_HISTORY
    start = max(get_watermark(conn, SOURCE, DATASET, symbol, period) or default_start, earliest)
    start_ms = to_ms(start)

    while True:
        now_ms = to_ms(datetime.now(timezone.utc))
        if start_ms >= now_ms:
            break
        end_ms = min(start_ms + step_ms * limit - 1, now_ms)
        params = {"symbol": symbol, "period": period, "startTime": start_ms, "endTime": end_ms, "limit": limit}
        records = client.get(ENDPOINT, params)
        counters.rows_fetched += len(records)

        if records:
            new_watermark_ms = max(r["timestamp"] for r in records) + step_ms
            with conn.transaction():
                conn.execute(
                    """
                    INSERT INTO raw.binance_open_interest
                        (run_id, endpoint, symbol, period, request_params, record_count, payload)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (run_id, ENDPOINT, symbol, period, Jsonb(params), len(records), Jsonb(records)),
                )
                set_watermark(conn, SOURCE, DATASET, symbol, from_ms(new_watermark_ms), run_id, period)
            counters.rows_written += 1
            log.info("%s: +%d pomiarów OI, watermark -> %s", symbol, len(records), from_ms(new_watermark_ms).isoformat())
            start_ms = new_watermark_ms
        else:
            start_ms = end_ms + 1

        if end_ms >= now_ms:
            break


def run() -> RunCounters:
    cfg = load_app_config().binance
    if cfg.oi_period not in INTERVAL_MS:
        raise ValueError(f"Nieobsługiwany okres OI: {cfg.oi_period}")

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        with BinanceClient(cfg.base_url, cfg.weight_limit_per_minute, cfg.weight_safety_ratio) as client:
            try:
                for symbol in cfg.symbols:
                    backfill_symbol(
                        conn, client, run_id, symbol, cfg.oi_period,
                        cfg.backfill_start, cfg.oi_limit, counters,
                    )
            finally:
                counters.api_requests = client.requests
                counters.retries = client.retries

    params = {"symbols": cfg.symbols, "period": cfg.oi_period, "default_start": cfg.backfill_start.isoformat()}
    return run_job(JOB_NAME, params, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
