"""Runner migracji: wykonuje pliki migrations/NNN_nazwa.sql, których baza jeszcze nie ma."""

import hashlib
import logging
import re
import sys
from psycopg import sql
from algotrading.core.config import PROJECT_ROOT, settings
from algotrading.core.db import DASHBOARD_ROLE, get_connection

MIGRATIONS_DIR = PROJECT_ROOT / "migrations"
FILENAME_PATTERN = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")

log = logging.getLogger("migrate")

BOOTSTRAP_SQL = """
CREATE SCHEMA IF NOT EXISTS meta;
CREATE TABLE IF NOT EXISTS meta.schema_migrations (
    version     integer     PRIMARY KEY,
    name        text        NOT NULL,
    checksum    text        NOT NULL,
    applied_at  timestamptz NOT NULL DEFAULT now()
);
"""


def file_checksum(sql: str) -> str:
    normalized = sql.replace("\r\n", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def discover_migrations() -> list[tuple[int, str, str]]:
    migrations = []
    seen_versions = set()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        match = FILENAME_PATTERN.match(path.name)
        if match is None:
            raise ValueError(f"Nieprawidłowa nazwa migracji: {path.name}")
        version = int(match.group(1))
        if version in seen_versions:
            raise ValueError(f"Zduplikowany numer migracji: {version:03d}")
        seen_versions.add(version)
        sql = path.read_text(encoding="utf-8")
        migrations.append((version, path.name, sql))
    return sorted(migrations)


def migrate() -> int:
    migrations = discover_migrations()
    with get_connection(autocommit=True) as conn:
        conn.execute(BOOTSTRAP_SQL)
        rows = conn.execute("SELECT version, checksum FROM meta.schema_migrations").fetchall()
        applied = dict(rows)

        pending = []
        for version, name, sql in migrations:
            checksum = file_checksum(sql)
            if version in applied:
                if applied[version] != checksum:
                    raise RuntimeError(
                        f"Migracja {name} zmieniła się po wykonaniu. Utwórz nowy plik zamiast edytować stary."
                    )
                continue
            pending.append((version, name, sql, checksum))

        if not pending:
            log.info("Baza aktualna, brak migracji do wykonania")
            return 0

        for version, name, sql, checksum in pending:
            log.info("Wykonuję %s", name)
            with conn.transaction():
                conn.execute(sql)
                conn.execute(
                    "INSERT INTO meta.schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                    (version, name, checksum),
                )
            log.info("OK: %s", name)
        return len(pending)

def sync_dashboard_password() -> None:
    if settings.dashboard_db_password is None:
        log.warning("Brak DASHBOARD_DB_PASSWORD - pomijam ustawienie hasła roli %s", DASHBOARD_ROLE)
        return
    password = settings.dashboard_db_password.get_secret_value()
    with get_connection(autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (DASHBOARD_ROLE,)).fetchone()
        if exists is None:
            log.warning("Rola %s nie istnieje - pomijam ustawienie hasła", DASHBOARD_ROLE)
            return
        hashed = conn.pgconn.encrypt_password(
            password.encode(), DASHBOARD_ROLE.encode(), b"scram-sha-256"
        ).decode()
        conn.execute(
            sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(sql.Identifier(DASHBOARD_ROLE), sql.Literal(hashed))
        )
    log.info("Ustawiono hasło roli %s", DASHBOARD_ROLE)

def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        count = migrate()
        sync_dashboard_password()
    except Exception:
        log.exception("Migracja nie powiodła się")
        sys.exit(1)
    log.info("Zakończono, wykonano migracji: %d", count)


if __name__ == "__main__":
    main()
