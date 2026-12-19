"""Odczyt i zapis watermarków w meta.watermarks - wspólne dla pobierania i transformacji."""

from datetime import datetime
from uuid import UUID

import psycopg


def get_watermark(
    conn: psycopg.Connection,
    source: str,
    dataset: str,
    symbol: str,
    interval: str = "none",
) -> datetime | None:
    row = conn.execute(
        """
        SELECT high_watermark FROM meta.watermarks
        WHERE source = %s AND dataset = %s AND symbol = %s AND interval = %s
        """,
        (source, dataset, symbol, interval),
    ).fetchone()
    return row[0] if row else None


def set_watermark(
    conn: psycopg.Connection,
    source: str,
    dataset: str,
    symbol: str,
    value: datetime,
    run_id: UUID,
    interval: str = "none",
) -> None:
    conn.execute(
        """
        INSERT INTO meta.watermarks (source, dataset, symbol, interval, high_watermark, last_run_id)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (source, dataset, symbol, interval)
        DO UPDATE SET high_watermark = EXCLUDED.high_watermark,
                      last_run_id    = EXCLUDED.last_run_id,
                      updated_at     = now()
        """,
        (source, dataset, symbol, interval, value, run_id),
    )
