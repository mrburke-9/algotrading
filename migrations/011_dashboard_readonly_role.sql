-- 011: rola tylko do odczytu dla dashboardu
-- Hasło NIE jest w tym pliku - ustawia je migrate.py ze zmiennej DASHBOARD_DB_PASSWORD (.env)

-- tworzy rolę z prawem logowania, jeśli jeszcze nie istnieje (role są wspólne dla całego serwera)
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dashboard_ro') THEN
        CREATE ROLE dashboard_ro LOGIN;
    END IF;
END
$$;

-- każda transakcja tej roli domyślnie tylko do odczytu - druga linia obrony obok uprawnień
ALTER ROLE dashboard_ro SET default_transaction_read_only = on;

-- maksymalnie 5 jednoczesnych połączeń - dashboard nie zablokuje bazy dla schedulera
ALTER ROLE dashboard_ro CONNECTION LIMIT 5;

-- prawo "wejścia" do schematów czytanych przez dashboard (raw celowo pominięty)
GRANT USAGE ON SCHEMA silver, gold, meta, paper, agents, backtest TO dashboard_ro;

-- odczyt wszystkich istniejących tabel i widoków w tych schematach
GRANT SELECT ON ALL TABLES IN SCHEMA silver, gold, meta, paper, agents, backtest TO dashboard_ro;

-- odczyt tabel tworzonych w przyszłości (kolejne migracje) - bez tego nowe tabele byłyby niewidoczne
ALTER DEFAULT PRIVILEGES IN SCHEMA silver, gold, meta, paper, agents, backtest
    GRANT SELECT ON TABLES TO dashboard_ro;