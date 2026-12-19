"""Silnik testów jakości: wykonuje testy, zapisuje wyniki do meta.dq_results, raportuje."""

import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)

SAMPLE_SIZE = 5

CHECK_TEMPLATE = """
WITH bad AS ({bad_rows_sql})
SELECT
    ({checked_sql})                                                    AS checked_rows,
    (SELECT count(*) FROM bad)                                         AS failed_rows,
    (SELECT coalesce(jsonb_agg(to_jsonb(s)), '[]'::jsonb)
       FROM (SELECT * FROM bad LIMIT {sample_size}) AS s)              AS sample
"""


@dataclass(frozen=True)
class Check:
    name: str
    target_table: str
    target_column: str | None
    rule_type: str
    severity: str
    checked_sql: str
    bad_rows_sql: str


@dataclass
class CheckResult:
    check: Check
    checked_rows: int
    failed_rows: int
    sample: list[dict[str, Any]]

    @property
    def passed(self) -> bool:
        return self.failed_rows == 0


class DataQualityError(Exception):
    """Niezaliczony test jakości blokujący dalsze etapy potoku."""


def run_checks(
    conn: psycopg.Connection,
    run_id: UUID,
    checks: list[Check],
    params: dict[str, Any],
) -> list[CheckResult]:
    results = []
    for check in checks:
        query = CHECK_TEMPLATE.format(
            bad_rows_sql=check.bad_rows_sql,
            checked_sql=check.checked_sql,
            sample_size=SAMPLE_SIZE,
        )
        checked, failed, sample = conn.execute(query, params).fetchone()
        result = CheckResult(check, checked, failed, sample)
        conn.execute(
            """
            INSERT INTO meta.dq_results
                (run_id, check_name, target_table, target_column, rule_type, severity,
                 passed, checked_rows, failed_rows, details)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                run_id, check.name, check.target_table, check.target_column,
                check.rule_type, check.severity,
                result.passed, checked, failed,
                Jsonb(sample) if failed else None,
            ),
        )
        results.append(result)
    return results


def report(results: list[CheckResult]) -> None:
    for r in results:
        if r.passed:
            status = "PASS"
        elif r.check.severity == "warn":
            status = "WARN"
        else:
            status = "FAIL"
        line = f"[{status}] {r.check.name}: {r.failed_rows}/{r.checked_rows} błędnych"
        if r.passed:
            log.info(line)
        else:
            log.warning("%s, przykłady: %s", line, r.sample)


def raise_on_errors(results: list[CheckResult]) -> None:
    failed = [r.check.name for r in results if not r.passed and r.check.severity == "error"]
    if failed:
        raise DataQualityError(f"Niezaliczone testy jakości: {', '.join(failed)}")
