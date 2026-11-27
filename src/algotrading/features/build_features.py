"""Zadanie gold: odświeża świece wyższych interwałów i liczy cechy techniczne do gold.features."""

import logging  # komunikaty
from dataclasses import dataclass  # opis interwału
from datetime import datetime, timedelta  # czas i długości interwałów
from uuid import UUID  # typ identyfikatora uruchomienia

import numpy as np  # operacje numeryczne
import pandas as pd  # szeregi czasowe
import psycopg  # typ połączenia (do adnotacji)

from algotrading.core.app_config import load_app_config  # symbole
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.core.watermarks import get_watermark, set_watermark  # watermarki
from algotrading.features.indicators import atr, ema, log_return, realized_vol, rolling_percentile, rsi  # wskaźniki

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "build_features"  # nazwa zadania
WM_SOURCE = "gold"  # źródło watermarku
WM_DATASET = "features"  # zbiór danych watermarku
RV_WINDOW = 24  # okno zmienności zrealizowanej (w świecach)
PCTILE_DAYS = 90  # okno percentyla zmienności (w dniach)


@dataclass(frozen=True)  # niezmienny opis interwału
class Timeframe:
    view: str  # continuous aggregate ze świecami
    duration: timedelta  # długość jednej świecy
    bars_per_day: int  # liczba świec na dobę (do przeliczania okien w dniach na świece)


TIMEFRAMES = {  # obsługiwane interwały
    "15m": Timeframe("gold.candles_15m", timedelta(minutes=15), 96),  # 96 świec na dobę
    "1h": Timeframe("gold.candles_1h", timedelta(hours=1), 24),  # 24 świece na dobę
    "4h": Timeframe("gold.candles_4h", timedelta(hours=4), 6),  # 6 świec na dobę
    "1d": Timeframe("gold.candles_1d", timedelta(days=1), 1),  # 1 świeca na dobę
}

FEATURE_COLUMNS = [  # kolejność kolumn - wspólna dla obliczeń i zapytania SQL
    "close", "ema_20", "ema_50", "ema_200", "ema_50_slope", "dist_ema_200", "rsi_14",
    "ret_1", "ret_4", "ret_24", "atr_14", "atr_pct", "realized_vol", "vol_pctile", "taker_buy_ratio",
]

UPSERT_SQL = (  # zapytanie składane z listy kolumn - jedna lista, brak ryzyka rozjechania kolejności
    f"INSERT INTO gold.features (symbol, timeframe, bucket, {', '.join(FEATURE_COLUMNS)}, source_run_id) "
    f"VALUES ({', '.join(['%s'] * (len(FEATURE_COLUMNS) + 4))}) "  # symbol, timeframe, bucket + cechy + run_id
    f"ON CONFLICT (symbol, timeframe, bucket) DO UPDATE SET "
    f"{', '.join(f'{c} = EXCLUDED.{c}' for c in FEATURE_COLUMNS)}, "  # nadpisanie wszystkich cech
    f"source_run_id = EXCLUDED.source_run_id, computed_at = now()"
)


def silver_frontier(conn: psycopg.Connection, symbol: str) -> datetime | None:  # moment, do którego mamy komplet świec 1m
    row = conn.execute(  # koniec ostatniej świecy minutowej
        "SELECT max(open_time) + interval '1 minute' FROM silver.klines WHERE symbol = %s AND interval = '1m'",
        (symbol,),
    ).fetchone()  # jeden wiersz
    return row[0]  # None, gdy brak danych


def refresh_window_start(conn: psycopg.Connection, timeframe: str, tf: Timeframe, symbols: list[str]) -> datetime | None:  # od kiedy odświeżyć widok
    row = conn.execute(  # najstarszy watermark cech tego interwału i liczba symboli z watermarkiem
        """
        SELECT min(high_watermark), count(*) FROM meta.watermarks
        WHERE source = %s AND dataset = %s AND interval = %s AND symbol = ANY(%s)
        """,
        (WM_SOURCE, WM_DATASET, timeframe, symbols),
    ).fetchone()  # jeden wiersz
    oldest, count = row  # rozpakowanie
    if count < len(symbols):  # któryś symbol nie ma jeszcze cech
        return None  # None = odświeżenie całej historii
    return oldest - 3 * tf.duration  # kilka przedziałów zapasu (TimescaleDB wymaga okna dłuższego niż jeden przedział)


def load_candles(conn: psycopg.Connection, tf: Timeframe, symbol: str, frontier: datetime) -> pd.DataFrame:  # pełne świece z widoku
    rows = conn.execute(  # tylko przedziały w całości przed granicą danych
        f"""
        SELECT bucket, open, high, low, close, volume, taker_buy_base_volume
        FROM {tf.view}
        WHERE symbol = %s AND bucket + %s <= %s
        ORDER BY bucket
        """,  # nazwa widoku to stała z kodu, nie dane od użytkownika
        (symbol, tf.duration, frontier),  # timedelta zamienia się w interval PostgreSQL
    ).fetchall()  # wszystkie wiersze
    columns = ["bucket", "open", "high", "low", "close", "volume", "taker_buy_base_volume"]  # nazwy kolumn
    frame = pd.DataFrame(rows, columns=columns).set_index("bucket")  # tabela z czasem jako indeksem
    return frame.astype(float)  # numeric (Decimal) -> float; do wskaźników dokładność float w zupełności wystarcza


def compute_features(candles: pd.DataFrame, bars_per_day: int) -> pd.DataFrame:  # wszystkie cechy dla serii świec
    close, high, low = candles["close"], candles["high"], candles["low"]  # skróty do kolumn
    out = pd.DataFrame(index=candles.index)  # wynik z tym samym indeksem czasu
    out["close"] = close  # cena zamknięcia
    out["ema_20"] = ema(close, 20)  # EMA 20
    out["ema_50"] = ema(close, 50)  # EMA 50
    out["ema_200"] = ema(close, 200)  # EMA 200
    out["ema_50_slope"] = out["ema_50"] / out["ema_50"].shift(5) - 1  # względna zmiana EMA 50 w 5 świec
    out["dist_ema_200"] = close / out["ema_200"] - 1  # odległość ceny od EMA 200
    out["rsi_14"] = rsi(close, 14)  # RSI 14
    out["ret_1"] = log_return(close, 1)  # zwrot z 1 świecy
    out["ret_4"] = log_return(close, 4)  # zwrot z 4 świec
    out["ret_24"] = log_return(close, 24)  # zwrot z 24 świec
    out["atr_14"] = atr(high, low, close, 14)  # ATR 14
    out["atr_pct"] = out["atr_14"] / close  # ATR jako ułamek ceny
    out["realized_vol"] = realized_vol(close, RV_WINDOW)  # zmienność zrealizowana
    out["vol_pctile"] = rolling_percentile(out["realized_vol"], PCTILE_DAYS * bars_per_day)  # percentyl zmienności z 90 dni
    out["taker_buy_ratio"] = candles["taker_buy_base_volume"] / candles["volume"].replace(0, np.nan)  # udział kupna takerów; zero wolumenu -> brak wartości
    return out[FEATURE_COLUMNS]  # kolumny w ustalonej kolejności


def process(  # liczy i zapisuje cechy jednego symbolu w jednym interwale
    conn: psycopg.Connection, run_id: UUID, symbol: str, timeframe: str, tf: Timeframe, counters: RunCounters,
) -> None:
    frontier = silver_frontier(conn, symbol)  # do kiedy mamy świece 1m
    if frontier is None:  # brak danych
        return  # nic do zrobienia
    watermark = get_watermark(conn, WM_SOURCE, WM_DATASET, symbol, timeframe)  # początek ostatniej świecy z policzonymi cechami
    if watermark and watermark + 2 * tf.duration > frontier:  # następna świeca jeszcze niepełna
        return  # pomijamy - cechy się nie zmieniły

    candles = load_candles(conn, tf, symbol, frontier)  # pełna historia świec
    if candles.empty:  # brak pełnych świec
        return  # nic do zrobienia
    counters.rows_fetched += len(candles)  # liczymy wczytane świece
    features = compute_features(candles, tf.bars_per_day)  # cechy na całej historii (wyniki deterministyczne)

    if watermark:  # cechy były już liczone
        features = features[features.index > watermark - 2 * tf.duration]  # zapisujemy tylko nowe świece + 2 ostatnie z zapasem
    clean = features.astype(object).where(features.notna(), None)  # NaN (okres rozgrzewki) -> None, czyli NULL w bazie
    records = [  # wiersze do zapisu
        (symbol, timeframe, bucket, *values, run_id)  # klucz + cechy + lineage
        for bucket, values in zip(clean.index, clean.itertuples(index=False))  # para: czas świecy i jej cechy
    ]

    with conn.transaction():  # cechy + watermark razem
        with conn.cursor() as cur:  # kursor do zapisu wielu wierszy
            cur.executemany(UPSERT_SQL, records)  # zapis wsadowy
        set_watermark(conn, WM_SOURCE, WM_DATASET, symbol, features.index.max().to_pydatetime(), run_id, timeframe)  # ostatnia policzona świeca
    counters.rows_written += len(records)  # liczymy zapisane
    log.info("%s %s: zapisano cechy %d świec (do %s)", symbol, timeframe, len(records), features.index.max())  # postęp


def run() -> RunCounters:  # odświeża widoki i liczy cechy dla wszystkich symboli i interwałów
    symbols = load_app_config().binance.symbols  # symbole z konfiguracji

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        for timeframe, tf in TIMEFRAMES.items():  # każdy interwał
            start = refresh_window_start(conn, timeframe, tf, symbols)  # od kiedy odświeżyć widok
            conn.execute(  # odświeżenie continuous aggregate (musi być poza transakcją - połączenie ma autocommit)
                "CALL refresh_continuous_aggregate(%s::regclass, %s::timestamptz, NULL)",  # NULL jako koniec = do najnowszych danych
                (tf.view, start),  # widok i początek okna (None = cała historia)
            )
            for symbol in symbols:  # każdy symbol
                process(conn, run_id, symbol, timeframe, tf, counters)  # cechy

    return run_job(JOB_NAME, {"symbols": symbols, "timeframes": list(TIMEFRAMES)}, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start