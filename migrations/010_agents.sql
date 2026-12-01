-- 010_agents.sql
-- Dziennik wywołań agenta LLM i powiązanie z decyzjami paper tradingu.

CREATE SCHEMA IF NOT EXISTS agents;  -- schemat agentów

CREATE TABLE agents.calls (
    call_id            bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,         -- identyfikator wywołania
    called_at          timestamptz NOT NULL DEFAULT now(),                            -- moment wywołania
    account_id         text        NOT NULL REFERENCES paper.accounts (account_id),   -- konto, dla którego decydowano
    symbol             text        NOT NULL,                                          -- symbol
    bar                timestamptz NOT NULL,                                          -- świeca 1h decyzji
    proposed_side      smallint    NOT NULL CHECK (proposed_side IN (-1, 1)),          -- kierunek proponowany przez strategię
    model              text        NOT NULL,                                          -- model LLM
    prompt_version     text        NOT NULL,                                          -- wersja promptu (nazwa pliku)
    prompt_hash        text        NOT NULL,                                          -- skrót treści promptu (wykrywa zmiany bez zmiany nazwy)
    context            jsonb       NOT NULL,                                          -- pełne wejście agenta
    raw_output         text,                                                          -- surowa odpowiedź modelu
    decision           jsonb,                                                         -- sparsowana decyzja (gdy poprawna)
    error              text,                                                          -- opis błędu (gdy niepoprawna)
    latency_ms         integer,                                                       -- czas odpowiedzi
    prompt_tokens      integer,                                                       -- tokeny wejścia
    completion_tokens  integer,                                                       -- tokeny wyjścia
    CONSTRAINT calls_outcome_chk CHECK ((decision IS NULL) <> (error IS NULL))         -- dokładnie jedno: decyzja albo błąd
);

ALTER TABLE paper.decisions
    ADD COLUMN agent_call_id bigint REFERENCES agents.calls (call_id);  -- które wywołanie agenta wpłynęło na decyzję (NULL = bez agenta)