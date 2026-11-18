"""Silnik testów jakości: wykonuje testy, zapisuje wyniki do meta.dq_results, raportuje."""

import logging  # raport w logach
from dataclasses import dataclass  # proste klasy na definicje i wyniki testów
from typing import Any  # parametry zapytań mogą mieć różne typy
from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)
from psycopg.types.json import Jsonb  # zapis próbki błędnych wierszy do kolumny jsonb

log = logging.getLogger(__name__)  # logger modułu

SAMPLE_SIZE = 5  # ile przykładowych błędnych wierszy zapisać w wyniku testu

# Szablon składający każdy test w jedno zapytanie:
# bad = wiersze łamiące regułę; wynik = (liczba sprawdzonych, liczba błędnych, próbka jako JSON)
CHECK_TEMPLATE = """
WITH bad AS ({bad_rows_sql})
SELECT
    ({checked_sql})                                                    AS checked_rows,
    (SELECT count(*) FROM bad)                                         AS failed_rows,
    (SELECT coalesce(jsonb_agg(to_jsonb(s)), '[]'::jsonb)
       FROM (SELECT * FROM bad LIMIT {sample_size}) AS s)              AS sample
"""


@dataclass(frozen=True)  # frozen = definicji testu nie da się przypadkiem zmienić w trakcie działania
class Check:  # definicja jednego testu
    name: str  # unikalna nazwa testu
    target_table: str  # testowana tabela
    target_column: str | None  # testowana kolumna albo None dla testów całotabelowych
    rule_type: str  # rodzaj reguły - musi pasować do CHECK w meta.dq_results
    severity: str  # 'error' blokuje potok, 'warn' tylko raportuje
    checked_sql: str  # zapytanie zwracające liczbę sprawdzonych wierszy
    bad_rows_sql: str  # zapytanie zwracające wiersze łamiące regułę


@dataclass  # wynik wykonania jednego testu
class CheckResult:
    check: Check  # który test
    checked_rows: int  # ile wierszy sprawdzono
    failed_rows: int  # ile wierszy złamało regułę
    sample: list[dict[str, Any]]  # przykładowe błędne wiersze

    @property  # wartość wyliczana, używana jak zwykłe pole
    def passed(self) -> bool:  # test zaliczony = zero błędnych wierszy
        return self.failed_rows == 0  # ta sama reguła co CHECK w tabeli meta.dq_results


class DataQualityError(Exception):  # zgłaszany, gdy nie przejdzie test o istotności 'error'
    """Niezaliczony test jakości blokujący dalsze etapy potoku."""


def run_checks(  # wykonuje listę testów i zapisuje wyniki w bazie
    conn: psycopg.Connection,  # połączenie z bazą
    run_id: UUID,  # bieżące uruchomienie
    checks: list[Check],  # testy do wykonania
    params: dict[str, Any],  # parametry wspólne dla zapytań (np. lista symboli)
) -> list[CheckResult]:
    results = []  # zebrane wyniki
    for check in checks:  # po kolei każdy test
        query = CHECK_TEMPLATE.format(  # wstawia zapytania testu do szablonu
            bad_rows_sql=check.bad_rows_sql,  # wiersze łamiące regułę
            checked_sql=check.checked_sql,  # liczba sprawdzonych
            sample_size=SAMPLE_SIZE,  # rozmiar próbki
        )
        checked, failed, sample = conn.execute(query, params).fetchone()  # wykonanie testu - jeden wiersz z trzema wartościami
        result = CheckResult(check, checked, failed, sample)  # opakowanie wyniku
        conn.execute(  # zapis wyniku do meta.dq_results
            """
            INSERT INTO meta.dq_results
                (run_id, check_name, target_table, target_column, rule_type, severity,
                 passed, checked_rows, failed_rows, details)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                run_id, check.name, check.target_table, check.target_column,  # identyfikacja testu
                check.rule_type, check.severity,  # rodzaj i istotność
                result.passed, checked, failed,  # wynik
                Jsonb(sample) if failed else None,  # próbka tylko przy błędach
            ),
        )
        results.append(result)  # dodanie do listy wyników
    return results  # wszystkie wyniki


def report(results: list[CheckResult]) -> None:  # wypisuje czytelny raport w logach
    for r in results:  # każdy wynik osobno
        if r.passed:  # test zaliczony
            status = "PASS"  # etykieta
        elif r.check.severity == "warn":  # niezaliczony, ale tylko ostrzeżenie
            status = "WARN"  # etykieta
        else:  # niezaliczony test blokujący
            status = "FAIL"  # etykieta
        line = f"[{status}] {r.check.name}: {r.failed_rows}/{r.checked_rows} błędnych"  # jedna linia raportu
        if r.passed:  # sukces
            log.info(line)  # zwykła informacja
        else:  # problem
            log.warning("%s, przykłady: %s", line, r.sample)  # ostrzeżenie z przykładami błędnych wierszy


def raise_on_errors(results: list[CheckResult]) -> None:  # przerywa potok, jeśli nie przeszedł test typu 'error'
    failed = [r.check.name for r in results if not r.passed and r.check.severity == "error"]  # nazwy blokujących porażek
    if failed:  # jest co najmniej jedna
        raise DataQualityError(f"Niezaliczone testy jakości: {', '.join(failed)}")  # wyjątek z listą nazw