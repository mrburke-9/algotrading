CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE SCHEMA IF NOT EXISTS raw;     -- dane dokładnie tak, jak przyszły ze źródła (append-only)
CREATE SCHEMA IF NOT EXISTS silver;  -- dane typowane, zdeduplikowane, w UTC
CREATE SCHEMA IF NOT EXISTS gold;    -- cechy, reżimy, sygnały, pozycje, wyniki
CREATE SCHEMA IF NOT EXISTS meta;    -- dane o działaniu potoku (przebiegi, watermarki, jakość)

COMMENT ON SCHEMA raw    IS 'Warstwa surowa: odpowiedzi API/wiadomości WS bez modyfikacji';
COMMENT ON SCHEMA silver IS 'Warstwa oczyszczona: typy, UTC, deduplikacja po kluczu naturalnym';
COMMENT ON SCHEMA gold   IS 'Warstwa użytkowa: tabele zasilające strategię, agentów i dashboard';
COMMENT ON SCHEMA meta   IS 'Metadane potoku: log uruchomień, watermarki, wyniki testów jakości';