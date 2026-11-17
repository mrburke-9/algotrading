"""Tworzenie połączeń z bazą PostgreSQL/TimescaleDB."""

import psycopg  # sterownik PostgreSQL w wersji 3
from psycopg.conninfo import make_conninfo  # składa poprawny napis połączenia i escapuje znaki specjalne w haśle

from algotrading.core.config import settings  # wczytana i zwalidowana konfiguracja


def get_connection(autocommit: bool = False) -> psycopg.Connection:  # zwraca nowe, otwarte połączenie z bazą
    conninfo = make_conninfo(  # buduje napis w stylu "host=... port=... dbname=..."
        host=settings.db_host,  # adres serwera bazy
        port=settings.db_port,  # port serwera
        dbname=settings.postgres_db,  # nazwa bazy danych
        user=settings.postgres_user,  # nazwa użytkownika
        password=settings.postgres_password.get_secret_value(),  # jawna wartość hasła wyciągana tylko w tym jednym miejscu
        application_name="algotrading",  # nazwa widoczna w bazie (pg_stat_activity) - łatwiej zdiagnozować, kto się łączy
    )
    return psycopg.connect(conninfo, autocommit=autocommit)  # otwiera połączenie; autocommit=True = każde polecenie od razu zatwierdzone