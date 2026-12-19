import subprocess
from dataclasses import dataclass
from typing import Any
from uuid import UUID
import psycopg
from psycopg.types.json import Jsonb
from algotrading.core.config import PROJECT_ROOT


@dataclass
class RunCounters:
    api_requests: int = 0
    retries: int = 0
    rows_fetched: int = 0
    rows_written: int = 0

def _git_commit() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            cwd=PROJECT_ROOT,
        )
        return result.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None

def start_run(conn: psycopg.Connection, job_name: str, params: dict[str, Any]) -> UUID:
    row = conn.execute(
        "INSERT INTO meta.pipeline_runs (job_name, params, git_commit) VALUES (%s, %s, %s) RETURNING run_id",
        (job_name, Jsonb(params), _git_commit()),
    ).fetchone()
    return row[0]

def finish_run(
    conn: psycopg.Connection,
    run_id: UUID,
    status: str,
    counters: RunCounters,
    error_message: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE meta.pipeline_runs
        SET status = %s, finished_at = now(),
            api_requests = %s, retries = %s, rows_fetched = %s, rows_written = %s,
            error_message = %s
        WHERE run_id = %s
        """,
        (
            status,
            counters.api_requests,
            counters.retries,
            counters.rows_fetched,
            counters.rows_written,
            error_message,
            run_id,
        ),
    )
