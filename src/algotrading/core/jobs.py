"""Wspólny szkielet zadań potoku: rejestr uruchomienia, obsługa błędów, uruchamianie z terminala."""

import logging
import sys
from collections.abc import Callable
from typing import Any
from uuid import UUID

import psycopg

from algotrading.core.db import get_connection
from algotrading.core.log_setup import setup_logging
from algotrading.core.runs import RunCounters, finish_run, start_run

log = logging.getLogger(__name__)

Work = Callable[[psycopg.Connection, UUID, RunCounters], None]


def run_job(job_name: str, params: dict[str, Any], work: Work) -> RunCounters:
    counters = RunCounters()
    with get_connection(autocommit=True) as conn:
        run_id = start_run(conn, job_name, params)
        try:
            work(conn, run_id, counters)
        except KeyboardInterrupt:
            finish_run(conn, run_id, "aborted", counters, "Przerwane przez użytkownika")
            raise
        except Exception as exc:
            finish_run(conn, run_id, "failed", counters, f"{type(exc).__name__}: {exc}")
            raise
        finish_run(conn, run_id, "success", counters)
    return counters


def cli(run: Callable[[], object]) -> None:
    setup_logging()
    try:
        counters = run()
        log.info("Zakończono: %s", counters)
    except KeyboardInterrupt:
        log.warning("Przerwano przez użytkownika")
        sys.exit(130)
    except Exception:
        log.exception("Zadanie zakończone błędem")
        sys.exit(1)
