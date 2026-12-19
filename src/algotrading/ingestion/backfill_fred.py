"""Pobieranie obserwacji makro z FRED do raw.fred_observations (z oknem wstecz na rewizje)."""

import logging
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from algotrading.core.app_config import FredSeries, load_app_config
from algotrading.core.config import settings
from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters
from algotrading.core.watermarks import get_watermark, set_watermark
from algotrading.ingestion.fred_client import FredClient

log = logging.getLogger(__name__)

JOB_NAME = "backfill_fred"
SOURCE = "fred"
DATASET = "macro"
ENDPOINT = "/series/observations"


def backfill_series(
    conn: psycopg.Connection,
    client: FredClient,
    run_id: UUID,
    series: FredSeries,
    default_start: date,
    lookback_days: int,
    counters: RunCounters,
) -> None:
    watermark = get_watermark(conn, SOURCE, DATASET, series.id)
    if watermark:
        start = max(watermark.date() - timedelta(days=lookback_days), default_start)
    else:
        start = default_start

    params = {"series_id": series.id, "observation_start": start.isoformat()}
    data = client.get(ENDPOINT, params)
    observations = data.get("observations", [])
    counters.rows_fetched += len(observations)
    if not observations:
        log.info("%s: brak obserwacji od %s", series.id, start)
        return

    last_date = max(date.fromisoformat(o["date"]) for o in observations)
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO raw.fred_observations (run_id, endpoint, series_id, request_params, record_count, payload)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (run_id, ENDPOINT, series.id, Jsonb(params), len(observations), Jsonb(data)),
        )
        set_watermark(
            conn, SOURCE, DATASET, series.id,
            datetime.combine(last_date, time.min, tzinfo=timezone.utc), run_id,
        )
    counters.rows_written += 1
    log.info("%s: %d obserwacji od %s, ostatnia %s", series.id, len(observations), start, last_date)


def run() -> RunCounters:
    cfg = load_app_config().fred
    if settings.fred_api_key is None:
        raise ValueError("Brak FRED_API_KEY w pliku .env")
    api_key = settings.fred_api_key.get_secret_value()

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        with FredClient(cfg.base_url, api_key) as client:
            try:
                for series in cfg.series:
                    backfill_series(conn, client, run_id, series, cfg.start, cfg.lookback_days, counters)
            finally:
                counters.api_requests = client.requests
                counters.retries = client.retries

    params = {"series": [s.id for s in cfg.series], "start": cfg.start.isoformat()}
    return run_job(JOB_NAME, params, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
