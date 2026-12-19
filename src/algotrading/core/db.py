"""Tworzenie połączeń z bazą PostgreSQL/TimescaleDB."""

import psycopg
from psycopg.conninfo import make_conninfo

from algotrading.core.config import settings

DASHBOARD_ROLE = "dashboard_ro"


def get_connection(autocommit: bool = False, readonly: bool = False) -> psycopg.Connection:
    if readonly:
        if settings.dashboard_db_password is None:
            raise RuntimeError("Brak DASHBOARD_DB_PASSWORD w .env - dashboard łączy się wyłącznie kontem tylko do odczytu")
        user = DASHBOARD_ROLE
        password = settings.dashboard_db_password.get_secret_value()
        app_name = "algotrading-dashboard"
    else:
        user = settings.postgres_user
        password = settings.postgres_password.get_secret_value()
        app_name = "algotrading"
    conninfo = make_conninfo(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.postgres_db,
        user=user,
        password=password,
        application_name=app_name,
    )
    return psycopg.connect(conninfo, autocommit=autocommit)
