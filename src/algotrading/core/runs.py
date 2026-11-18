import subprocess  # uruchamianie polecenia git, żeby odczytać wersję kodu
from dataclasses import dataclass  # prosta klasa do przechowywania liczników
from typing import Any  # typ "dowolna wartość" dla parametrów uruchomienia
from uuid import UUID  # typ identyfikatora uruchomienia
import psycopg  # typ połączenia z bazą (do adnotacji)
from psycopg.types.json import Jsonb  # opakowanie słownika Pythona, żeby trafił do kolumny jsonb
from algotrading.core.config import PROJECT_ROOT  # katalog, w którym uruchamiamy git


@dataclass # automatycznie generuje konstruktor i inne metody
class RunCounters:  # liczniki zbierane w trakcie uruchomienia
    api_requests: int = 0  
    retries: int = 0  
    rows_fetched: int = 0  
    rows_written: int = 0  

def _git_commit() -> str | None:  
    try:  
        result = subprocess.run(  
            ["git", "rev-parse", "--short", "HEAD"],  # polecenie zwracające skrócony hash commita
            capture_output=True, 
            text=True,  # wynik jako tekst a nie bajty
            check=True,  
            cwd=PROJECT_ROOT, 
        )
        return result.stdout.strip() 
    except (OSError, subprocess.CalledProcessError):  
        return None  

def start_run(conn: psycopg.Connection, job_name: str, params: dict[str, Any]) -> UUID:  # tworzy wpis "running", zwraca run_id
    row = conn.execute(  # wstawia wiersz i od razu zwraca wygenerowany identyfikator
        "INSERT INTO meta.pipeline_runs (job_name, params, git_commit) VALUES (%s, %s, %s) RETURNING run_id", 
        (job_name, Jsonb(params), _git_commit()),  # parametry podstawiane bezpiecznie przez sterownik
    ).fetchone()  # pobiera jedyny zwrócony wiersz
    return row[0]  

def finish_run(  # zamyka wpis uruchomienia: status, czas końca, liczniki, ewentualny błąd
    conn: psycopg.Connection,  # połączenie z bazą
    run_id: UUID,  
    status: str,  # 'success', 'failed' albo 'aborted'
    counters: RunCounters,  # zebrane liczniki
    error_message: str | None = None,  
) -> None:
    conn.execute(  
        """
        UPDATE meta.pipeline_runs
        SET status = %s, finished_at = now(),
            api_requests = %s, retries = %s, rows_fetched = %s, rows_written = %s,
            error_message = %s
        WHERE run_id = %s
        """,  # now() = bieżący czas serwera bazy
        (
            status,  # nowy status
            counters.api_requests,  # liczba zapytań
            counters.retries,  # liczba ponowień
            counters.rows_fetched,  # pobrane rekordy
            counters.rows_written,  # zapisane wiersze
            error_message,  # opis błędu lub NULL
            run_id,  # warunek WHERE
        ),
    )