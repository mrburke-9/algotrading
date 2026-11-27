"""Zadanie gold: cechy fundingu i open interest na siatce świec 1h -> gold.derivatives_features."""

import logging  # komunikaty
from uuid import UUID  # typ identyfikatora uruchomienia

import numpy as np  # operacje numeryczne
import pandas as pd  # szeregi czasowe
import psycopg  # typ połączenia (do adnotacji)

from algotrading.core.app_config import load_app_config  # konfiguracja
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.core.watermarks import get_watermark, set_watermark  # watermarki
from algotrading.features.build_features import TIMEFRAMES, load_candles, silver_frontier  # wspólne z cechami technicznymi

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "build_derivatives_features"  # nazwa zadania
WM_SOURCE = "gold"  # źródło watermarku
WM_DATASET = "derivatives_features"  # zbiór danych watermarku
TIMEFRAME = "1h"  # siatka czasowa = interwał decyzji
OI_TOLERANCE = pd.Timedelta(minutes=15)  # pomiar OI starszy niż 15 min względem końca świecy uznajemy za brak

COLUMNS = [  # kolejność kolumn - wspólna dla obliczeń i SQL
    "funding_rate", "funding_7d_avg", "funding_pctile_90d",
    "oi_value", "oi_change_1h", "oi_change_24h", "price_ret_24h",
]

UPSERT_SQL = (  # zapytanie składane z listy kolumn
    f"INSERT INTO gold.derivatives_features (symbol, bucket, {', '.join(COLUMNS)}, source_run_id) "
    f"VALUES ({', '.join(['%s'] * (len(COLUMNS) + 3))}) "  # symbol, bucket + cechy + run_id
    f"ON CONFLICT (symbol, bucket) DO UPDATE SET "
    f"{', '.join(f'{c} = EXCLUDED.{c}' for c in COLUMNS)}, "
    f"source_run_id = EXCLUDED.source_run_id, computed_at = now()"
)


def to_utc(values: object) -> pd.DatetimeIndex:  # ujednolica typ czasu (pandas wymaga identycznego typu przy złączeniach)
    return pd.DatetimeIndex(pd.to_datetime(values, utc=True)).astype("datetime64[ns, UTC]")  # nanosekundy, strefa UTC


def pct_rank_last(window: np.ndarray) -> float:  # percentyl ostatniej wartości w oknie
    return float((window <= window[-1]).mean())  # udział wartości nie większych od bieżącej


def load_funding(conn: psycopg.Connection, symbol: str) -> pd.DataFrame:  # historia fundingu z cechami kroczącymi
    rows = conn.execute(  # wszystkie naliczenia symbolu
        "SELECT funding_time, funding_rate FROM silver.funding_rates WHERE symbol = %s ORDER BY funding_time",
        (symbol,),
    ).fetchall()  # wszystkie wiersze
    if not rows:  # brak danych
        return pd.DataFrame(columns=["funding_rate", "funding_7d_avg", "funding_pctile_90d"])  # pusta ramka z kolumnami
    frame = pd.DataFrame(rows, columns=["time", "funding_rate"])  # tabela
    frame.index = to_utc(frame.pop("time"))  # czas jako indeks
    frame["funding_rate"] = frame["funding_rate"].astype(float)  # Decimal -> float
    frame["funding_7d_avg"] = frame["funding_rate"].rolling("7D").mean()  # średnia z okna 7 dni kalendarzowych
    frame["funding_pctile_90d"] = (  # percentyl z okna 90 dni; wynik dopiero od 30 naliczeń (ok. 10 dni)
        frame["funding_rate"].rolling("90D", min_periods=30).apply(pct_rank_last, raw=True)
    )
    return frame  # ramka indeksowana czasem naliczenia


def load_oi(conn: psycopg.Connection, symbol: str, period: str) -> pd.DataFrame:  # historia wartości OI
    rows = conn.execute(  # wszystkie pomiary symbolu w danym okresie
        "SELECT ts, open_interest_value FROM silver.open_interest WHERE symbol = %s AND period = %s ORDER BY ts",
        (symbol, period),
    ).fetchall()  # wszystkie wiersze
    if not rows:  # brak danych
        return pd.DataFrame(columns=["oi_value"])  # pusta ramka
    frame = pd.DataFrame(rows, columns=["ts", "oi_value"])  # tabela
    frame.index = to_utc(frame.pop("ts"))  # czas jako indeks
    return frame.astype(float)  # Decimal -> float


def asof_join(base: pd.DataFrame, right: pd.DataFrame, tolerance: pd.Timedelta | None = None) -> pd.DataFrame:  # złączenie "na chwilę"
    if right.empty:  # brak danych do dołączenia
        return base.assign(**{c: np.nan for c in right.columns})  # dodajemy puste kolumny
    return pd.merge_asof(  # do każdego wiersza bazy: ostatni wiersz prawej tabeli o czasie <= as_of
        base, right, left_on="as_of", right_index=True,  # klucz po lewej: kolumna as_of; po prawej: indeks czasu
        direction="backward", tolerance=tolerance,  # tylko przeszłość (bez look-ahead); opcjonalny limit "świeżości"
    )


def compute(candles: pd.DataFrame, funding: pd.DataFrame, oi: pd.DataFrame) -> pd.DataFrame:  # cechy na siatce 1h
    base = pd.DataFrame({"bucket": to_utc(candles.index), "close": candles["close"].to_numpy()})  # siatka świec
    base["as_of"] = base["bucket"] + TIMEFRAMES[TIMEFRAME].duration  # moment zamknięcia świecy
    base = asof_join(base, funding)  # funding znany na koniec świecy
    base = asof_join(base, oi, tolerance=OI_TOLERANCE)  # OI znany na koniec świecy (świeży)
    base = base.set_index("bucket")  # czas świecy jako indeks
    base["oi_change_1h"] = base["oi_value"] / base["oi_value"].shift(1) - 1  # zmiana OI względem poprzedniej godziny
    base["oi_change_24h"] = base["oi_value"] / base["oi_value"].shift(24) - 1  # zmiana OI w ciągu doby
    base["price_ret_24h"] = np.log(base["close"] / base["close"].shift(24))  # zwrot ceny w ciągu doby
    return base[COLUMNS]  # kolumny w ustalonej kolejności


def process(conn: psycopg.Connection, run_id: UUID, symbol: str, oi_period: str, counters: RunCounters) -> None:  # jeden symbol
    tf = TIMEFRAMES[TIMEFRAME]  # opis interwału 1h
    frontier = silver_frontier(conn, symbol)  # do kiedy mamy świece 1m
    if frontier is None:  # brak danych
        return  # nic do zrobienia
    watermark = get_watermark(conn, WM_SOURCE, WM_DATASET, symbol, TIMEFRAME)  # ostatnia policzona świeca
    if watermark and watermark + 2 * tf.duration > frontier:  # brak nowej pełnej świecy
        return  # pomijamy

    candles = load_candles(conn, tf, symbol, frontier)  # pełne świece 1h
    if candles.empty:  # brak świec
        return  # nic do zrobienia
    features = compute(candles, load_funding(conn, symbol), load_oi(conn, symbol, oi_period))  # cechy na całej historii
    counters.rows_fetched += len(candles)  # liczymy wczytane świece

    if watermark:  # cechy były już liczone
        features = features[features.index > watermark - 2 * tf.duration]  # tylko nowe świece + zapas
    clean = features.astype(object).where(features.notna(), None)  # NaN -> NULL
    records = [(symbol, bucket, *values, run_id) for bucket, values in zip(clean.index, clean.itertuples(index=False))]  # wiersze do zapisu

    with conn.transaction():  # cechy + watermark razem
        with conn.cursor() as cur:  # kursor
            cur.executemany(UPSERT_SQL, records)  # zapis wsadowy
        set_watermark(conn, WM_SOURCE, WM_DATASET, symbol, features.index.max().to_pydatetime(), run_id, TIMEFRAME)  # przesunięcie watermarku
    counters.rows_written += len(records)  # liczymy zapisane
    log.info("%s: cechy pochodnych dla %d świec 1h (do %s)", symbol, len(records), features.index.max())  # postęp


def run() -> RunCounters:  # liczy cechy dla wszystkich symboli
    cfg = load_app_config().binance  # konfiguracja

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        for symbol in cfg.symbols:  # każdy symbol
            process(conn, run_id, symbol, cfg.oi_period, counters)  # cechy symbolu

    return run_job(JOB_NAME, {"symbols": cfg.symbols, "timeframe": TIMEFRAME}, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start