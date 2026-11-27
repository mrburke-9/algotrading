"""Transformacja raw.binance_open_interest -> silver.open_interest."""

from algotrading.core.jobs import cli  # uruchamianie z terminala
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.transform.common import run_incremental_transform  # wspólny mechanizm

JOB_NAME = "transform_silver_open_interest"  # nazwa zadania

TRANSFORM_SQL = """
WITH batch AS (
    -- odpowiedzi z okna rozpakowane: jeden wiersz = jeden pomiar OI
    SELECT r.symbol, r.period, r.ingested_at, e.rec
    FROM raw.binance_open_interest AS r
    CROSS JOIN LATERAL jsonb_array_elements(r.payload) AS e(rec)
    WHERE r.ingested_at > %(lower)s
      AND r.ingested_at <= %(upper)s
),
parsed AS (
    -- pola JSON zamienione na kolumny z typami
    SELECT
        symbol,
        period,
        ingested_at,
        to_timestamp((rec->>'timestamp')::bigint / 1000.0) AS ts,                   -- moment pomiaru
        (rec->>'sumOpenInterest')::numeric                 AS open_interest,        -- otwarte pozycje w walucie bazowej
        (rec->>'sumOpenInterestValue')::numeric            AS open_interest_value   -- ich wartość w USDT
    FROM batch
),
latest AS (
    -- przy duplikatach najnowsza wersja pomiaru
    SELECT DISTINCT ON (symbol, period, ts) *
    FROM parsed
    ORDER BY symbol, period, ts, ingested_at DESC
)
INSERT INTO silver.open_interest (symbol, period, ts, open_interest, open_interest_value, source_run_id)
SELECT symbol, period, ts, open_interest, open_interest_value, %(run_id)s
FROM latest
ON CONFLICT (symbol, period, ts) DO UPDATE SET
    open_interest       = EXCLUDED.open_interest,
    open_interest_value = EXCLUDED.open_interest_value,
    source_run_id       = EXCLUDED.source_run_id,
    updated_at          = now()
"""  # jedno zapytanie: rozpakowanie, typowanie, deduplikacja, upsert


def run() -> RunCounters:  # wykonuje transformację
    return run_incremental_transform(JOB_NAME, "raw.binance_open_interest", "silver.open_interest", TRANSFORM_SQL)  # wspólny mechanizm


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start