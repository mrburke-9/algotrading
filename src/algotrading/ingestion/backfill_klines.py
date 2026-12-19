"""Backfill świec z Binance Futures do raw.binance_klines, przyrostowo według watermarków."""

import logging
from datetime import datetime, timezone
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from algotrading.core.app_config import load_app_config
from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters
from algotrading.core.watermarks import get_watermark, set_watermark
from algotrading.ingestion.binance_client import BinanceClient

log = logging.getLogger(__name__)

JOB_NAME = "backfill_klines"
SOURCE = "binance_futures"
DATASET = "klines"
ENDPOINT = "/fapi/v1/klines"

INTERVAL_MS = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}

OPEN_TIME = 0
CLOSE_TIME = 6


def to_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def from_ms(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def backfill_symbol(
    conn: psycopg.Connection,
    client: BinanceClient,
    run_id: UUID,
    symbol: str,
    interval: str,
    default_start: datetime,
    limit: int,
    counters: RunCounters,
) -> None:
    step_ms = INTERVAL_MS[interval]
    start = get_watermark(conn, SOURCE, DATASET, symbol, interval) or default_start
    start_ms = to_ms(start)

    while True:
        params = {"symbol": symbol, "interval": interval, "startTime": start_ms, "limit": limit}
        candles = client.get(ENDPOINT, params)
        counters.rows_fetched += len(candles)

        now_ms = to_ms(datetime.now(timezone.utc))
        closed = [c for c in candles if c[CLOSE_TIME] < now_ms]
        if not closed:
            break

        new_watermark_ms = closed[-1][OPEN_TIME] + step_ms

        with conn.transaction():
            conn.execute(
                """
                INSERT INTO raw.binance_klines
                    (run_id, endpoint, symbol, interval, request_params, record_count, payload)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (run_id, ENDPOINT, symbol, interval, Jsonb(params), len(candles), Jsonb(candles)),
            )
            set_watermark(conn, SOURCE, DATASET, symbol, from_ms(new_watermark_ms), run_id, interval)
        counters.rows_written += 1

        log.info("%s: +%d świec, watermark -> %s", symbol, len(closed), from_ms(new_watermark_ms).isoformat())
        start_ms = new_watermark_ms

        if len(candles) < limit:
            break


def run() -> RunCounters:
    cfg = load_app_config().binance
    if cfg.kline_interval not in INTERVAL_MS:
        raise ValueError(f"Nieobsługiwany interwał: {cfg.kline_interval}")

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        with BinanceClient(cfg.base_url, cfg.weight_limit_per_minute, cfg.weight_safety_ratio) as client:
            try:
                for symbol in cfg.symbols:
                    backfill_symbol(
                        conn, client, run_id, symbol, cfg.kline_interval,
                        cfg.backfill_start, cfg.request_limit, counters,
                    )
            finally:
                counters.api_requests = client.requests
                counters.retries = client.retries

    params = {
        "symbols": cfg.symbols,
        "interval": cfg.kline_interval,
        "default_start": cfg.backfill_start.isoformat(),
    }
    return run_job(JOB_NAME, params, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
