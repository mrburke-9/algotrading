"""Testy jakości silver.macro_observations."""

from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)

from algotrading.core.app_config import load_app_config  # konfiguracja
from algotrading.core.jobs import cli, run_job  # szkielet zadania
from algotrading.core.runs import RunCounters  # liczniki
from algotrading.quality.framework import Check, raise_on_errors, report, run_checks  # silnik testów

JOB_NAME = "dq_silver_macro"  # nazwa zadania
TABLE = "silver.macro_observations"  # testowana tabela

CHECKS = [  # lista testów
    Check(
        name="macro_freshness",  # aktualność każdej serii według jej własnego progu
        target_table=TABLE, target_column="obs_date",  # testowana kolumna
        rule_type="freshness", severity="error",  # nieaktualne makro = agent działa na przestarzałym tle
        checked_sql="SELECT cardinality(%(series_ids)s::text[])",  # każda seria z konfiguracji
        bad_rows_sql="""
            SELECT s.series_id, max(o.obs_date) AS last_obs_date, ms.max_staleness_days
            FROM unnest(%(series_ids)s::text[]) AS s(series_id)
            LEFT JOIN silver.macro_series AS ms ON ms.series_id = s.series_id
            LEFT JOIN silver.macro_observations AS o ON o.series_id = s.series_id
            GROUP BY s.series_id, ms.max_staleness_days
            HAVING max(o.obs_date) IS NULL
                OR ms.max_staleness_days IS NULL
                OR max(o.obs_date) < current_date - ms.max_staleness_days
        """,  # seria bez danych, bez opisu albo z ostatnią obserwacją starszą niż jej próg
    ),
    Check(
        name="macro_value_range",  # wiarygodne zakresy wartości
        target_table=TABLE, target_column="value",  # testowana kolumna
        rule_type="range", severity="error",  # stopa 80 procent albo ujemny indeks to błąd danych
        checked_sql="SELECT count(*) FROM silver.macro_observations",  # wszystkie obserwacje
        bad_rows_sql="""
            SELECT o.series_id, o.obs_date, o.value, ms.units
            FROM silver.macro_observations AS o
            JOIN silver.macro_series AS ms ON ms.series_id = o.series_id
            WHERE (ms.units = 'percent' AND (o.value < -10 OR o.value > 50))
               OR (ms.units <> 'percent' AND o.value <= 0)
        """,  # stopy w rozsądnym przedziale, indeksy i agregaty pieniężne dodatnie
    ),
    Check(
        name="macro_jump",  # podejrzanie duża zmiana między kolejnymi obserwacjami
        target_table=TABLE, target_column="value",  # testowana kolumna
        rule_type="domain", severity="warn",  # może być prawdziwa (krach, decyzja Fed) - do ręcznej weryfikacji
        checked_sql="SELECT count(*) FROM silver.macro_observations",  # wszystkie obserwacje
        bad_rows_sql="""
            SELECT series_id, obs_date, prev_value, value, units
            FROM (
                SELECT o.series_id, o.obs_date, o.value, ms.units,
                       lag(o.value) OVER (PARTITION BY o.series_id ORDER BY o.obs_date) AS prev_value
                FROM silver.macro_observations AS o
                JOIN silver.macro_series AS ms ON ms.series_id = o.series_id
            ) AS t
            WHERE prev_value IS NOT NULL
              AND ((units = 'percent' AND abs(value - prev_value) > 1.5)
                   OR (units <> 'percent' AND prev_value > 0 AND abs(value / prev_value - 1) > 0.2))
        """,  # stopy: zmiana o ponad 1,5 pkt proc.; pozostałe: o ponad 20 procent
    ),
    Check(
        name="macro_accepted_values",  # tylko serie z konfiguracji
        target_table=TABLE, target_column="series_id",  # testowana kolumna
        rule_type="accepted_values", severity="error",  # seria usunięta z konfiguracji nie powinna dalej zasilać systemu
        checked_sql="SELECT count(*) FROM silver.macro_observations",  # wszystkie obserwacje
        bad_rows_sql="""
            SELECT DISTINCT series_id
            FROM silver.macro_observations
            WHERE NOT (series_id = ANY(%(series_ids)s))
        """,  # identyfikatory spoza listy w settings.toml
    ),
]


def run() -> RunCounters:  # wykonuje testy
    cfg = load_app_config().fred  # konfiguracja
    params = {"series_ids": [s.id for s in cfg.series]}  # lista serii z konfiguracji

    def work(conn: psycopg.Connection, run_id: UUID, counters: RunCounters) -> None:  # właściwa praca
        results = run_checks(conn, run_id, CHECKS, params)  # wykonanie i zapis
        counters.rows_fetched = sum(r.checked_rows for r in results)  # sprawdzone wiersze
        counters.rows_written = len(results)  # zapisane wyniki
        report(results)  # raport
        raise_on_errors(results)  # wyjątek przy niezaliczonym teście blokującym

    return run_job(JOB_NAME, {"table": TABLE, "checks": len(CHECKS)}, work)  # wykonanie z rejestracją


def main() -> None:  # uruchomienie z terminala
    cli(run)  # logi + kod wyjścia


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start