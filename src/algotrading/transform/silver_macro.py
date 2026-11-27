"""Transformacja raw.fred_observations -> silver.macro_observations (+ synchronizacja opisu serii)."""

from algotrading.core.app_config import FredConfig, load_app_config  # konfiguracja
from algotrading.core.db import get_connection  # połączenie z bazą
from algotrading.core.jobs import cli  # uruchamianie z terminala
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.transform.common import run_incremental_transform  # wspólny mechanizm

JOB_NAME = "transform_silver_macro"  # nazwa zadania

SYNC_SERIES_SQL = """
INSERT INTO silver.macro_series
    (series_id, name, frequency, units, publication_lag_days, max_staleness_days)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (series_id) DO UPDATE SET
    name                 = EXCLUDED.name,
    frequency            = EXCLUDED.frequency,
    units                = EXCLUDED.units,
    publication_lag_days = EXCLUDED.publication_lag_days,
    max_staleness_days   = EXCLUDED.max_staleness_days,
    updated_at           = now()
"""  # opis serii z settings.toml -> tabela wymiaru (upsert)

TRANSFORM_SQL = """
WITH batch AS (
    -- odpowiedzi z okna rozpakowane: jeden wiersz = jedna obserwacja
    SELECT r.series_id, r.ingested_at, e.obs
    FROM raw.fred_observations AS r
    CROSS JOIN LATERAL jsonb_array_elements(r.payload->'observations') AS e(obs)
    WHERE r.ingested_at > %(lower)s
      AND r.ingested_at <= %(upper)s
),
parsed AS (
    SELECT
        series_id,
        ingested_at,
        (obs->>'date')::date                                            AS obs_date,       -- data obserwacji
        nullif(obs->>'value', '.')::numeric                             AS value,          -- FRED oznacza brak wartości kropką
        min(ingested_at) OVER (PARTITION BY series_id, obs->>'date')    AS first_seen_at   -- najwcześniejsze pobranie w tej partii
    FROM batch
),
latest AS (
    -- przy duplikatach najnowsza wersja (uwzględnia rewizje)
    SELECT DISTINCT ON (series_id, obs_date) *
    FROM parsed
    ORDER BY series_id, obs_date, ingested_at DESC
)
INSERT INTO silver.macro_observations (series_id, obs_date, value, first_seen_at, source_run_id)
SELECT series_id, obs_date, value, first_seen_at, %(run_id)s
FROM latest
WHERE value IS NOT NULL
ON CONFLICT (series_id, obs_date) DO UPDATE SET
    -- first_seen_at celowo NIE jest nadpisywany: zostaje moment pierwszego pobrania
    value         = EXCLUDED.value,
    source_run_id = EXCLUDED.source_run_id,
    updated_at    = now()
WHERE silver.macro_observations.value IS DISTINCT FROM EXCLUDED.value
"""  # aktualizacja tylko przy faktycznej zmianie wartości (rewizja) - dzięki temu updated_at znaczy "kiedy zrewidowano"


def sync_series_dimension(cfg: FredConfig) -> None:  # zapisuje opisy serii z konfiguracji do silver.macro_series
    with get_connection() as conn:  # połączenie; 'with' zatwierdzi transakcję na końcu
        for s in cfg.series:  # każda seria
            conn.execute(  # upsert opisu
                SYNC_SERIES_SQL,
                (s.id, s.name, s.frequency, s.units, s.publication_lag_days, s.max_staleness_days),  # wartości z settings.toml
            )


def run() -> RunCounters:  # synchronizuje wymiar, potem transformuje obserwacje
    sync_series_dimension(load_app_config().fred)  # najpierw opisy serii - obserwacje mają do nich klucz obcy
    return run_incremental_transform(  # wspólny mechanizm okna i watermarku
        JOB_NAME, "raw.fred_observations", "silver.macro_observations", TRANSFORM_SQL,
    )


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start