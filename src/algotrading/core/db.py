"""Tworzenie połączeń z bazą PostgreSQL/TimescaleDB."""

import psycopg  # sterownik PostgreSQL w wersji 3
from psycopg.conninfo import make_conninfo  # składa poprawny napis połączenia i escapuje znaki specjalne w haśle

from algotrading.core.config import settings  # wczytana i zwalidowana konfiguracja

DASHBOARD_ROLE = "dashboard_ro"  # rola tylko do odczytu - nazwa musi zgadzać się z migracją 011


def get_connection(autocommit: bool = False, readonly: bool = False) -> psycopg.Connection:  # nowe, otwarte połączenie
    if readonly:  # połączenie dla dashboardu
        if settings.dashboard_db_password is None:  # brak hasła w .env
            raise RuntimeError("Brak DASHBOARD_DB_PASSWORD w .env - dashboard łączy się wyłącznie kontem tylko do odczytu")  # celowo bez cichego przejścia na konto z zapisem
        user = DASHBOARD_ROLE  # konto tylko do odczytu
        password = settings.dashboard_db_password.get_secret_value()  # jego hasło
        app_name = "algotrading-dashboard"  # nazwa widoczna w pg_stat_activity
    else:  # połączenie dla potoku (zapis)
        user = settings.postgres_user  # główne konto
        password = settings.postgres_password.get_secret_value()  # jego hasło
        app_name = "algotrading"  # nazwa widoczna w pg_stat_activity
    conninfo = make_conninfo(  # buduje napis w stylu "host=... port=... dbname=..."
        host=settings.db_host,  # adres serwera bazy
        port=settings.db_port,  # port serwera
        dbname=settings.postgres_db,  # nazwa bazy danych
        user=user,  # wybrane konto
        password=password,  # hasło wybranego konta
        application_name=app_name,  # łatwiej rozpoznać, kto się łączy
    )
    return psycopg.connect(conninfo, autocommit=autocommit)  # otwiera połączenie; autocommit=True = każde polecenie od razu zatwierdzone