"""Zadanie gold: dzienne cechy makro z uwzględnieniem opóźnienia publikacji -> gold.macro_features."""

import logging
from collections.abc import Callable
from uuid import UUID

import numpy as np
import pandas as pd
import psycopg

from algotrading.core.jobs import cli, run_job
from algotrading.core.runs import RunCounters

log = logging.getLogger(__name__)

JOB_NAME = "build_macro_features"

COLUMNS = [
    "fed_funds", "yield_2y", "yield_10y", "curve_10y_2y", "dxy", "dxy_chg_20d",
    "vix", "vix_pctile_1y", "nasdaq_ret_20d", "m2_yoy",
]

UPSERT_SQL = (
    f"INSERT INTO gold.macro_features (as_of_date, {', '.join(COLUMNS)}, source_run_id) "
    f"VALUES ({', '.join(['%s'] * (len(COLUMNS) + 2))}) "
    f"ON CONFLICT (as_of_date) DO UPDATE SET "
    f"{', '.join(f'{c} = EXCLUDED.{c}' for c in COLUMNS)}, "
    f"source_run_id = EXCLUDED.source_run_id, computed_at = now()"
)

FEATURES: dict[str, tuple[str, Callable[[pd.Series], pd.Series]]] = {
    "fed_funds": ("DFF", lambda s: s),
    "yield_2y": ("DGS2", lambda s: s),
    "yield_10y": ("DGS10", lambda s: s),
    "dxy": ("DTWEXBGS", lambda s: s),
    "dxy_chg_20d": ("DTWEXBGS", lambda s: s / s.shift(20) - 1),
    "vix": ("VIXCLS", lambda s: s),
    "vix_pctile_1y": ("VIXCLS", lambda s: s.rolling(252, min_periods=60).rank(pct=True)),
    "nasdaq_ret_20d": ("NASDAQCOM", lambda s: np.log(s / s.shift(20))),
    "m2_yoy": ("M2SL", lambda s: s / s.shift(12) - 1),
}


def load_observations(conn: psycopg.Connection) -> pd.DataFrame:
    rows = conn.execute(
        """
        SELECT o.series_id, o.obs_date, o.value, s.publication_lag_days
        FROM silver.macro_observations AS o
        JOIN silver.macro_series AS s USING (series_id)
        ORDER BY o.series_id, o.obs_date
        """
    ).fetchall()
    frame = pd.DataFrame(rows, columns=["series_id", "obs_date", "value", "lag_days"])
    frame["obs_date"] = pd.to_datetime(frame["obs_date"])
    frame["value"] = frame["value"].astype(float)
    return frame


def compute(obs: pd.DataFrame) -> pd.DataFrame:
    series = {sid: g.set_index("obs_date")["value"] for sid, g in obs.groupby("series_id")}
    lags = obs.groupby("series_id")["lag_days"].first().to_dict()

    published: dict[str, pd.Series] = {}
    for name, (sid, transform) in FEATURES.items():
        if sid not in series:
            log.warning("Brak serii %s - cecha %s będzie pusta", sid, name)
            continue
        values = transform(series[sid]).dropna()
        values.index = values.index + pd.Timedelta(days=int(lags[sid]))
        published[name] = values

    if not published:
        return pd.DataFrame(columns=COLUMNS)
    start = min(s.index.min() for s in published.values())
    end = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()
    calendar = pd.date_range(start, end, freq="D")

    frame = pd.DataFrame(
        {name: s.reindex(calendar, method="ffill") for name, s in published.items()},
        index=calendar,
    )
    frame = frame.reindex(columns=COLUMNS)
    frame["curve_10y_2y"] = frame["yield_10y"] - frame["yield_2y"]
    return frame


def run() -> RunCounters:
    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:
        obs = load_observations(conn)
        counters.rows_fetched = len(obs)
        frame = compute(obs)
        clean = frame.astype(object).where(frame.notna(), None)
        records = [(day.date(), *values, run_id) for day, values in zip(clean.index, clean.itertuples(index=False))]
        with conn.transaction():
            with conn.cursor() as cur:
                cur.executemany(UPSERT_SQL, records)
        counters.rows_written = len(records)
        log.info("Cechy makro: %d dni (do %s)", len(records), frame.index.max().date() if len(frame) else "-")

    return run_job(JOB_NAME, {"features": COLUMNS}, work)


def main() -> None:
    cli(run)


if __name__ == "__main__":
    main()
