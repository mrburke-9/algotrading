"""Zadanie gold: regułowa klasyfikacja reżimu rynku (trend x zmienność) dla świec 4h i 1d -> gold.market_regime."""

import logging  # komunikaty
from datetime import datetime, timezone  # domyślny watermark
from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)

from algotrading.core.app_config import load_app_config  # progi z [regime]
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.core.watermarks import get_watermark, set_watermark  # watermarki

log = logging.getLogger(__name__)  # logger modułu

JOB_NAME = "build_regime"  # nazwa zadania
WM = ("gold", "market_regime", "all")  # klucz watermarku: źródło, zbiór, symbol
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)  # pierwsze uruchomienie bierze wszystko

UPPER_SQL = """
SELECT max(computed_at) FROM gold.features
WHERE timeframe IN ('4h', '1d') AND computed_at > %(lower)s
"""  # najnowszy computed_at wśród zmienionych wierszy - stanie się nowym watermarkiem

CLASSIFY_SQL = """
WITH src AS (
    -- wiersze cech 4h/1d zmienione od ostatniego uruchomienia, z kompletem wejść klasyfikacji
    SELECT symbol, timeframe, bucket, dist_ema_200, ema_50_slope, vol_pctile
    FROM gold.features
    WHERE timeframe IN ('4h', '1d')
      AND computed_at >  %(lower)s
      AND computed_at <= %(upper)s
      AND dist_ema_200 IS NOT NULL
      AND ema_50_slope IS NOT NULL
      AND vol_pctile   IS NOT NULL
),
classified AS (
    SELECT
        *,
        CASE
            WHEN dist_ema_200 >  %(band)s AND ema_50_slope > 0 THEN 'up'     -- cena wyraźnie nad EMA 200 i średnia rośnie
            WHEN dist_ema_200 < -%(band)s AND ema_50_slope < 0 THEN 'down'   -- cena wyraźnie pod EMA 200 i średnia spada
            ELSE 'range'                                                      -- brak zgodnych sygnałów = rynek boczny
        END AS trend,
        CASE
            WHEN vol_pctile < %(vol_low)s  THEN 'low'     -- zmienność w dolnej części historycznego rozkładu
            WHEN vol_pctile > %(vol_high)s THEN 'high'    -- zmienność w górnej części
            ELSE 'normal'
        END AS volatility
    FROM src
)
INSERT INTO gold.market_regime
    (symbol, timeframe, bucket, trend, volatility, regime, dist_ema_200, ema_50_slope, vol_pctile, source_run_id)
SELECT symbol, timeframe, bucket, trend, volatility, trend || '/' || volatility,
       dist_ema_200, ema_50_slope, vol_pctile, %(run_id)s
FROM classified
ON CONFLICT (symbol, timeframe, bucket) DO UPDATE SET
    trend         = EXCLUDED.trend,
    volatility    = EXCLUDED.volatility,
    regime        = EXCLUDED.regime,
    dist_ema_200  = EXCLUDED.dist_ema_200,
    ema_50_slope  = EXCLUDED.ema_50_slope,
    vol_pctile    = EXCLUDED.vol_pctile,
    source_run_id = EXCLUDED.source_run_id,
    computed_at   = now()
"""  # strefa trend_band ogranicza przeskoki etykiety, gdy cena krąży wokół EMA 200


def run() -> RunCounters:  # klasyfikuje nowe i zmienione świece 4h/1d
    cfg = load_app_config().regime  # progi klasyfikacji

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        with conn.transaction():  # reżim + watermark razem
            lower = get_watermark(conn, *WM) or EPOCH  # od kiedy
            upper = conn.execute(UPPER_SQL, {"lower": lower}).fetchone()[0]  # do kiedy: najnowszy zmieniony wiersz cech
            if upper is None:  # nic się nie zmieniło
                log.info("Reżim: brak nowych cech 4h/1d")  # informacja
                return  # koniec
            params = {  # parametry zapytania
                "lower": lower, "upper": upper, "run_id": run_id,  # okno i lineage
                "band": cfg.trend_band, "vol_low": cfg.vol_low, "vol_high": cfg.vol_high,  # progi z konfiguracji
            }
            counters.rows_written = conn.execute(CLASSIFY_SQL, params).rowcount  # klasyfikacja i zapis
            set_watermark(conn, *WM, upper, run_id)  # watermark = najnowszy przetworzony computed_at
        log.info("Reżim: sklasyfikowano %d świec", counters.rows_written)  # podsumowanie

    return run_job(JOB_NAME, {"trend_band": cfg.trend_band, "vol_low": cfg.vol_low, "vol_high": cfg.vol_high}, work)  # progi w rejestrze uruchomień


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start