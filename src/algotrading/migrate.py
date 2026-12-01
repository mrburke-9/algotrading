"""Runner migracji: wykonuje pliki migrations/NNN_nazwa.sql, których baza jeszcze nie ma."""

import hashlib  # liczenie sumy kontrolnej treści pliku
import logging  # komunikaty o przebiegu działania
import re  # wyrażenia regularne do sprawdzania nazw plików
import sys  # ustawienie kodu wyjścia programu
from psycopg import sql
from algotrading.core.config import PROJECT_ROOT, settings  # katalog główny projektu i konfiguracja z .env
from algotrading.core.db import DASHBOARD_ROLE, get_connection  # nazwa roli dashboardu i funkcja tworząca połączenie

MIGRATIONS_DIR = PROJECT_ROOT / "migrations"  # folder z plikami .sql
FILENAME_PATTERN = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")  # wymagany format nazwy: 3 cyfry, podkreślnik, nazwa małymi literami, .sql

log = logging.getLogger("migrate")  # logger z nazwą tego modułu, widoczną w komunikatach

BOOTSTRAP_SQL = """
-- schemat meta musi istnieć, zanim powstanie w nim tabela historii migracji
CREATE SCHEMA IF NOT EXISTS meta;
-- historia wykonanych migracji: jeden wiersz = jeden wykonany plik
CREATE TABLE IF NOT EXISTS meta.schema_migrations (
    version     integer     PRIMARY KEY,             -- numer z nazwy pliku
    name        text        NOT NULL,                -- pełna nazwa pliku
    checksum    text        NOT NULL,                -- suma kontrolna treści w chwili wykonania
    applied_at  timestamptz NOT NULL DEFAULT now()   -- kiedy wykonano
);
"""  # wykonywane przy każdym uruchomieniu; IF NOT EXISTS sprawia, że jest bezpieczne


def file_checksum(sql: str) -> str:  # liczy sumę kontrolną SHA-256 treści migracji
    normalized = sql.replace("\r\n", "\n")  # ujednolica końce linii (Windows CRLF, Linux LF), żeby suma była identyczna na każdym komputerze
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()  # tekst -> bajty -> skrót -> zapis szesnastkowy


def discover_migrations() -> list[tuple[int, str, str]]:  # zwraca listę (numer, nazwa pliku, treść SQL) posortowaną po numerze
    migrations = []  # tu zbieramy znalezione migracje
    seen_versions = set()  # numery już widziane - do wykrywania duplikatów
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):  # wszystkie pliki .sql w folderze (.gitkeep jest pomijany)
        match = FILENAME_PATTERN.match(path.name)  # sprawdza, czy nazwa pliku pasuje do wzorca
        if match is None:  # nazwa niezgodna z konwencją
            raise ValueError(f"Nieprawidłowa nazwa migracji: {path.name}")  # przerywamy, zamiast po cichu pominąć plik
        version = int(match.group(1))  # trzy cyfry z początku nazwy zamienione na liczbę
        if version in seen_versions:  # drugi plik z tym samym numerem
            raise ValueError(f"Zduplikowany numer migracji: {version:03d}")  # kolejność wykonania byłaby niejednoznaczna
        seen_versions.add(version)  # zapamiętujemy numer
        sql = path.read_text(encoding="utf-8")  # czyta treść; jawne UTF-8 z powodu polskich znaków w komentarzach
        migrations.append((version, path.name, sql))  # dodaje migrację do listy
    return sorted(migrations)  # sortuje po numerze (pierwszy element każdej krotki)


def migrate() -> int:  # wykonuje oczekujące migracje i zwraca ich liczbę
    migrations = discover_migrations()  # lista migracji z dysku
    with get_connection(autocommit=True) as conn:  # połączenie zamykane automatycznie na końcu bloku; transakcje otwieramy jawnie niżej
        conn.execute(BOOTSTRAP_SQL)  # upewnia się, że tabela historii istnieje
        rows = conn.execute("SELECT version, checksum FROM meta.schema_migrations").fetchall()  # pobiera już wykonane migracje
        applied = dict(rows)  # zamienia na słownik {numer: suma kontrolna}

        pending = []  # migracje czekające na wykonanie
        for version, name, sql in migrations:  # przegląd każdej migracji z dysku
            checksum = file_checksum(sql)  # suma kontrolna bieżącej treści pliku
            if version in applied:  # ta migracja była już wykonana
                if applied[version] != checksum:  # ale plik zmienił się od tamtej pory
                    raise RuntimeError(  # zatrzymujemy się - wykonanych migracji nie wolno edytować
                        f"Migracja {name} zmieniła się po wykonaniu. Utwórz nowy plik zamiast edytować stary."
                    )
                continue  # wykonana i niezmieniona - pomijamy
            pending.append((version, name, sql, checksum))  # niewykonana - dodajemy do kolejki

        if not pending:  # nic do zrobienia
            log.info("Baza aktualna, brak migracji do wykonania")  # informacja dla użytkownika
            return 0  # zero wykonanych migracji

        for version, name, sql, checksum in pending:  # wykonujemy po kolei, od najniższego numeru
            log.info("Wykonuję %s", name)  # komunikat przed startem
            with conn.transaction():  # BEGIN ... COMMIT; przy wyjątku automatyczny ROLLBACK
                conn.execute(sql)  # wykonuje cały plik (wiele poleceń naraz jest dozwolone, gdy nie ma parametrów)
                conn.execute(  # zapis do historii w tej samej transakcji: albo migracja i wpis, albo nic
                    "INSERT INTO meta.schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",  # %s to miejsca na parametry
                    (version, name, checksum),  # wartości podstawiane bezpiecznie przez sterownik (bez ryzyka SQL injection)
                )
            log.info("OK: %s", name)  # komunikat po zatwierdzeniu transakcji
        return len(pending)  # liczba wykonanych migracji
    
def sync_dashboard_password() -> None:  # ustawia hasło roli dashboard_ro na wartość z .env
    if settings.dashboard_db_password is None:  # brak hasła w .env
        log.warning("Brak DASHBOARD_DB_PASSWORD - pomijam ustawienie hasła roli %s", DASHBOARD_ROLE)  # ostrzeżenie zamiast błędu
        return  # koniec
    password = settings.dashboard_db_password.get_secret_value()  # jawna wartość tylko lokalnie, w pamięci
    with get_connection(autocommit=True) as conn:  # główne konto - ma prawo zmieniać role
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (DASHBOARD_ROLE,)).fetchone()  # czy rola istnieje
        if exists is None:  # migracja 011 jeszcze nie wykonana
            log.warning("Rola %s nie istnieje - pomijam ustawienie hasła", DASHBOARD_ROLE)  # ostrzeżenie
            return  # koniec
        hashed = conn.pgconn.encrypt_password(  # skrót SCRAM liczony po stronie klienta - jawne hasło nie trafia do bazy ani jej logów
            password.encode(), DASHBOARD_ROLE.encode(), b"scram-sha-256"  # hasło, nazwa roli, algorytm
        ).decode()  # bajty -> tekst
        conn.execute(  # zapis skrótu jako hasła roli
            sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(sql.Identifier(DASHBOARD_ROLE), sql.Literal(hashed))  # bezpieczne wstawienie nazwy i wartości
        )
    log.info("Ustawiono hasło roli %s", DASHBOARD_ROLE)  # potwierdzenie (bez wartości hasła)

def main() -> None:  # punkt wejścia przy uruchomieniu z terminala
    logging.basicConfig(  # podstawowa konfiguracja logowania na konsolę
        level=logging.INFO,  # pokazuj komunikaty od poziomu INFO w górę
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",  # format: czas, poziom, nazwa loggera, treść
    )
    try:  # przechwytujemy każdy błąd, żeby zakończyć się czytelnie
        count = migrate()  # właściwa praca
        sync_dashboard_password()  # po migracjach: hasło roli dashboardu z .env
    except Exception:  # dowolny błąd: SQL, połączenie, nazwa pliku...
        log.exception("Migracja nie powiodła się")  # wypisuje komunikat razem z pełnym śladem błędu
        sys.exit(1)  # niezerowy kod wyjścia = błąd widoczny dla skryptów i przyszłego orkiestratora
    log.info("Zakończono, wykonano migracji: %d", count)  # podsumowanie


if __name__ == "__main__":  # warunek prawdziwy tylko przy uruchomieniu pliku bezpośrednio, nie przy imporcie
    main()  # start programu