"""Zadanie gold: dzienne cechy makro z uwzględnieniem opóźnienia publikacji -> gold.macro_features."""

import logging  # komunikaty
from collections.abc import Callable  # typ "funkcja"
from uuid import UUID  # typ identyfikatora uruchomienia

import numpy as np  # operacje numeryczne
import pandas as pd  # szeregi czasowe
import psycopg  # typ połączenia (do adnotacji)

from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "build_macro_features"  # nazwa zadania

COLUMNS = [  # kolejność kolumn - wspólna dla obliczeń i SQL
    "fed_funds", "yield_2y", "yield_10y", "curve_10y_2y", "dxy", "dxy_chg_20d",
    "vix", "vix_pctile_1y", "nasdaq_ret_20d", "m2_yoy",
]

UPSERT_SQL = (  # zapytanie składane z listy kolumn
    f"INSERT INTO gold.macro_features (as_of_date, {', '.join(COLUMNS)}, source_run_id) "
    f"VALUES ({', '.join(['%s'] * (len(COLUMNS) + 2))}) "  # data + cechy + run_id
    f"ON CONFLICT (as_of_date) DO UPDATE SET "
    f"{', '.join(f'{c} = EXCLUDED.{c}' for c in COLUMNS)}, "
    f"source_run_id = EXCLUDED.source_run_id, computed_at = now()"
)

# Cecha -> (seria FRED, przekształcenie liczone na sekwencji obserwacji tej serii)
FEATURES: dict[str, tuple[str, Callable[[pd.Series], pd.Series]]] = {
    "fed_funds": ("DFF", lambda s: s),  # poziom stopy
    "yield_2y": ("DGS2", lambda s: s),  # poziom rentowności 2Y
    "yield_10y": ("DGS10", lambda s: s),  # poziom rentowności 10Y
    "dxy": ("DTWEXBGS", lambda s: s),  # poziom indeksu dolara
    "dxy_chg_20d": ("DTWEXBGS", lambda s: s / s.shift(20) - 1),  # zmiana z 20 obserwacji
    "vix": ("VIXCLS", lambda s: s),  # poziom VIX
    "vix_pctile_1y": ("VIXCLS", lambda s: s.rolling(252, min_periods=60).rank(pct=True)),  # percentyl z ok. roku sesji
    "nasdaq_ret_20d": ("NASDAQCOM", lambda s: np.log(s / s.shift(20))),  # zwrot z 20 sesji
    "m2_yoy": ("M2SL", lambda s: s / s.shift(12) - 1),  # zmiana rok do roku (12 obserwacji miesięcznych)
}


def load_observations(conn: psycopg.Connection) -> pd.DataFrame:  # obserwacje z opóźnieniem publikacji każdej serii
    rows = conn.execute(  # obserwacje połączone z opisem serii
        """
        SELECT o.series_id, o.obs_date, o.value, s.publication_lag_days
        FROM silver.macro_observations AS o
        JOIN silver.macro_series AS s USING (series_id)
        ORDER BY o.series_id, o.obs_date
        """
    ).fetchall()  # wszystkie wiersze
    frame = pd.DataFrame(rows, columns=["series_id", "obs_date", "value", "lag_days"])  # tabela
    frame["obs_date"] = pd.to_datetime(frame["obs_date"])  # data -> typ czasu pandas
    frame["value"] = frame["value"].astype(float)  # Decimal -> float
    return frame  # wszystkie obserwacje


def compute(obs: pd.DataFrame) -> pd.DataFrame:  # tabela dzienna: wartości znane w danym dniu
    series = {sid: g.set_index("obs_date")["value"] for sid, g in obs.groupby("series_id")}  # seria FRED -> szereg wartości
    lags = obs.groupby("series_id")["lag_days"].first().to_dict()  # seria FRED -> opóźnienie publikacji

    published: dict[str, pd.Series] = {}  # cecha -> szereg indeksowany DNIEM PUBLIKACJI
    for name, (sid, transform) in FEATURES.items():  # każda cecha
        if sid not in series:  # brak serii w danych
            log.warning("Brak serii %s - cecha %s będzie pusta", sid, name)  # ostrzeżenie
            continue  # pomijamy
        values = transform(series[sid]).dropna()  # przekształcenie na sekwencji obserwacji
        values.index = values.index + pd.Timedelta(days=int(lags[sid]))  # przesunięcie: data obserwacji -> data publikacji
        published[name] = values  # zapamiętujemy

    if not published:  # brak jakichkolwiek danych
        return pd.DataFrame(columns=COLUMNS)  # pusta tabela
    start = min(s.index.min() for s in published.values())  # najwcześniejszy dzień z jakąkolwiek wartością
    end = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()  # dzisiaj (UTC), bez strefy - jak daty obserwacji
    calendar = pd.date_range(start, end, freq="D")  # każdy dzień kalendarzowy, także weekendy (krypto handluje 24/7)

    frame = pd.DataFrame(  # dla każdego dnia ostatnia OPUBLIKOWANA wartość każdej cechy
        {name: s.reindex(calendar, method="ffill") for name, s in published.items()},  # ffill = przeniesienie ostatniej znanej wartości
        index=calendar,
    )
    frame = frame.reindex(columns=COLUMNS)  # brakujące cechy jako puste kolumny, ustalona kolejność
    frame["curve_10y_2y"] = frame["yield_10y"] - frame["yield_2y"]  # nachylenie krzywej z wartości znanych tego samego dnia
    return frame  # tabela dzienna


def run() -> RunCounters:  # przelicza całą tabelę cech makro
    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        obs = load_observations(conn)  # obserwacje
        counters.rows_fetched = len(obs)  # liczymy wczytane
        frame = compute(obs)  # cechy dzienne
        clean = frame.astype(object).where(frame.notna(), None)  # NaN -> NULL
        records = [(day.date(), *values, run_id) for day, values in zip(clean.index, clean.itertuples(index=False))]  # wiersze
        with conn.transaction():  # zapis atomowy
            with conn.cursor() as cur:  # kursor
                cur.executemany(UPSERT_SQL, records)  # zapis wsadowy
        counters.rows_written = len(records)  # liczymy zapisane
        log.info("Cechy makro: %d dni (do %s)", len(records), frame.index.max().date() if len(frame) else "-")  # podsumowanie

    return run_job(JOB_NAME, {"features": COLUMNS}, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start