-- 009_paper_trading.sql
-- Paper trading: konta wirtualne, pozycje, decyzje (z uzasadnieniem) i krzywa kapitału.

CREATE SCHEMA IF NOT EXISTS paper;  -- schemat handlu symulowanego na żywo

CREATE TABLE paper.accounts (
    account_id       text             PRIMARY KEY,                       -- nazwa konta, np. 'baseline' (później 'agent')
    strategy         text             NOT NULL,                          -- strategia sterująca kontem
    initial_capital  double precision NOT NULL CHECK (initial_capital > 0), -- kapitał startowy
    cash             double precision NOT NULL,                          -- gotówka: wynik zrealizowany po prowizjach i fundingu
    peak_equity      double precision NOT NULL,                          -- najwyższa wartość kapitału (do obsunięcia)
    halted           boolean          NOT NULL DEFAULT false,            -- kill switch: konto zatrzymane
    halt_reason      text,                                               -- dlaczego zatrzymane
    created_at       timestamptz      NOT NULL DEFAULT now(),            -- utworzenie
    updated_at       timestamptz      NOT NULL DEFAULT now(),            -- ostatnia zmiana
    CONSTRAINT accounts_halt_chk CHECK (NOT halted OR halt_reason IS NOT NULL)  -- zatrzymanie zawsze z powodem
);

CREATE TABLE paper.positions (
    position_id    bigint           GENERATED ALWAYS AS IDENTITY PRIMARY KEY,  -- identyfikator
    account_id     text             NOT NULL REFERENCES paper.accounts (account_id),  -- konto
    symbol         text             NOT NULL,                                  -- symbol
    side           smallint         NOT NULL CHECK (side IN (-1, 1)),          -- 1 long, -1 short
    qty            double precision NOT NULL CHECK (qty > 0),                  -- wielkość w walucie bazowej
    entry_time     timestamptz      NOT NULL,                                  -- moment wejścia
    entry_price    double precision NOT NULL,                                  -- cena wejścia z poślizgiem
    stop_price     double precision NOT NULL,                                  -- stop-loss (obowiązkowy)
    take_price     double precision NOT NULL,                                  -- take-profit
    checked_until  timestamptz      NOT NULL,                                  -- świece 1m sprawdzone pod kątem stop/TP do tego momentu
    funding_until  timestamptz      NOT NULL,                                  -- funding rozliczony do tego momentu
    status         text             NOT NULL DEFAULT 'open',                   -- open / closed
    exit_time      timestamptz,                                                -- moment wyjścia
    exit_price     double precision,                                           -- cena wyjścia z poślizgiem
    exit_reason    text,                                                       -- powód wyjścia
    fees           double precision NOT NULL DEFAULT 0,                        -- prowizje
    funding        double precision NOT NULL DEFAULT 0,                        -- funding otrzymany (+) / zapłacony (-)
    net_pnl        double precision,                                           -- wynik netto po zamknięciu
    CONSTRAINT positions_status_chk CHECK (status IN ('open', 'closed')),
    CONSTRAINT positions_reason_chk CHECK (exit_reason IN ('signal', 'stop', 'take', 'manual')),
    CONSTRAINT positions_closed_chk CHECK ((status = 'closed') = (exit_time IS NOT NULL))  -- zamknięta = ma czas wyjścia
);

CREATE UNIQUE INDEX positions_one_open_idx
    ON paper.positions (account_id, symbol) WHERE status = 'open';  -- baza gwarantuje: maks. jedna otwarta pozycja na symbol

CREATE TABLE paper.decisions (
    decision_id   bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,   -- identyfikator
    account_id    text        NOT NULL REFERENCES paper.accounts (account_id),  -- konto
    symbol        text        NOT NULL,                                   -- symbol
    bar           timestamptz NOT NULL,                                   -- świeca 1h, na której zamknięciu zapadła decyzja
    decided_at    timestamptz NOT NULL DEFAULT now(),                     -- faktyczny moment decyzji
    current_side  smallint    NOT NULL,                                   -- pozycja przed decyzją
    desired_side  smallint    NOT NULL,                                   -- pozycja pożądana przez strategię
    action        text        NOT NULL,                                   -- co faktycznie zrobiono
    approved      boolean,                                                -- werdykt risk managera (NULL = nie było propozycji otwarcia)
    reasons       text[]      NOT NULL DEFAULT '{}',                      -- uzasadnienie odrzucenia / modyfikacji
    context       jsonb       NOT NULL,                                   -- dane wejściowe decyzji (odtwarzalność)
    CONSTRAINT decisions_action_chk CHECK (action IN ('hold', 'open', 'close', 'flip', 'rejected')),
    CONSTRAINT decisions_unique_bar UNIQUE (account_id, symbol, bar)       -- jedna decyzja na świecę
);

CREATE TABLE paper.equity (
    account_id      text             NOT NULL REFERENCES paper.accounts (account_id),  -- konto
    ts              timestamptz      NOT NULL,   -- minuta pomiaru
    equity          double precision NOT NULL,   -- kapitał z wynikiem niezrealizowanym
    cash            double precision NOT NULL,   -- gotówka
    unrealized      double precision NOT NULL,   -- wynik niezrealizowany
    open_positions  integer          NOT NULL,   -- liczba otwartych pozycji
    PRIMARY KEY (account_id, ts)
);