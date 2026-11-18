"""Wspólny szkielet zadań potoku: rejestr uruchomienia, obsługa błędów, uruchamianie z terminala."""

import logging  # komunikaty
import sys  # kod wyjścia przy uruchomieniu z terminala
from collections.abc import Callable  # typ "funkcja"
from typing import Any  # parametry uruchomienia
from uuid import UUID  # typ identyfikatora uruchomienia

import psycopg  # typ połączenia (do adnotacji)

from algotrading.core.db import get_connection  # połączenie z bazą
from algotrading.core.log_setup import setup_logging  # konfiguracja logów
from algotrading.core.runs import RunCounters, finish_run, start_run  # rejestr uruchomień

log = logging.getLogger(__name__)  # logger modułu

Work = Callable[[psycopg.Connection, UUID, RunCounters], None]  # typ funkcji wykonującej właściwą pracę zadania


def run_job(job_name: str, params: dict[str, Any], work: Work) -> RunCounters:  # wykonuje zadanie z pełną rejestracją
    counters = RunCounters()  # zerowe liczniki
    with get_connection(autocommit=True) as conn:  # autocommit: wpis uruchomienia zapisany od razu
        run_id = start_run(conn, job_name, params)  # status 'running'
        try:  # właściwa praca
            work(conn, run_id, counters)  # funkcja przekazana przez moduł zadania
        except KeyboardInterrupt:  # Ctrl+C
            finish_run(conn, run_id, "aborted", counters, "Przerwane przez użytkownika")  # zapis przerwania
            raise  # przekazujemy dalej - wywołujący zdecyduje, co zrobić
        except Exception as exc:  # dowolny błąd
            finish_run(conn, run_id, "failed", counters, f"{type(exc).__name__}: {exc}")  # zapis błędu (typ + treść)
            raise  # przekazujemy dalej - scheduler przerwie łańcuch, terminal pokaże błąd
        finish_run(conn, run_id, "success", counters)  # sukces
    return counters  # liczniki dla wywołującego (np. do logów schedulera)


def cli(run: Callable[[], object]) -> None:  # uruchamia zadanie z terminala: logi + czytelny kod wyjścia
    setup_logging()  # konfiguracja logów
    try:  # wykonanie
        counters = run()  # funkcja run() modułu
        log.info("Zakończono: %s", counters)  # podsumowanie
    except KeyboardInterrupt:  # Ctrl+C
        log.warning("Przerwano przez użytkownika")  # komunikat
        sys.exit(130)  # standardowy kod po Ctrl+C
    except Exception:  # dowolny błąd
        log.exception("Zadanie zakończone błędem")  # pełny ślad
        sys.exit(1)  # kod błędu