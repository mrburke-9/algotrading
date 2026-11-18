"""Odczyt i zapis watermarków w meta.watermarks - wspólne dla pobierania i transformacji."""

from datetime import datetime  # typ znacznika czasu
from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)


def get_watermark(  # zwraca watermark strumienia albo None, jeśli strumień jest nowy
    conn: psycopg.Connection,  # połączenie z bazą
    source: str,  # źródło, np. 'binance_futures' albo 'transform'
    dataset: str,  # zbiór danych, np. 'klines' albo 'silver.klines'
    symbol: str,  # symbol albo 'all', gdy strumień obejmuje wszystkie symbole
    interval: str = "none",  # interwał albo 'none'
) -> datetime | None:
    row = conn.execute(  # zapytanie o bieżącą wartość
        """
        SELECT high_watermark FROM meta.watermarks
        WHERE source = %s AND dataset = %s AND symbol = %s AND interval = %s
        """,
        (source, dataset, symbol, interval),  # identyfikator strumienia
    ).fetchone()  # jeden wiersz albo None
    return row[0] if row else None  # wartość albo None


def set_watermark(  # wstawia albo aktualizuje watermark (upsert)
    conn: psycopg.Connection,  # połączenie - wywołuj wewnątrz tej samej transakcji co zapis danych!
    source: str,  # źródło
    dataset: str,  # zbiór danych
    symbol: str,  # symbol albo 'all'
    value: datetime,  # nowa wartość watermarku
    run_id: UUID,  # uruchomienie, które go przesuwa
    interval: str = "none",  # interwał albo 'none'
) -> None:
    conn.execute(  # upsert: wstaw nowy wiersz albo zaktualizuj istniejący
        """
        INSERT INTO meta.watermarks (source, dataset, symbol, interval, high_watermark, last_run_id)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (source, dataset, symbol, interval)
        DO UPDATE SET high_watermark = EXCLUDED.high_watermark,
                      last_run_id    = EXCLUDED.last_run_id,
                      updated_at     = now()
        """,
        (source, dataset, symbol, interval, value, run_id),  # wartości podstawiane przez sterownik
    )