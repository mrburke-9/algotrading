-- 008_backtest.sql
-- Wyniki backtestów: osobny schemat, bo to wyniki badań, a nie warstwa potoku danych.

CREATE SCHEMA IF NOT EXISTS backtest;  -- schemat na wyniki symulacji

CREATE TABLE backtest.runs (
    backtest_id   uuid        PRIMARY KEY DEFAULT gen_random_uuid(),          -- identyfikator wyniku
    run_id        uuid        NOT NULL REFERENCES meta.pipeline_runs (run_id), -- uruchomienie, które go wyprodukowało
    strategy      text        NOT NULL,                                       -- nazwa strategii
    params        jsonb       NOT NULL,                                       -- pełne parametry (powtarzalność)
    symbol        text        NOT NULL,                                       -- symbol albo 'PORTFOLIO' dla całości
    period_start  timestamptz NOT NULL,                                       -- początek okresu testu
    period_end    timestamptz NOT NULL,                                       -- koniec okresu testu
    metrics       jsonb       NOT NULL,                                       -- wyniki: zwrot, Sharpe, drawdown... + benchmark
    created_at    timestamptz NOT NULL DEFAULT now()                          -- kiedy policzono
);

CREATE TABLE backtest.trades (
    backtest_id  uuid             NOT NULL REFERENCES backtest.runs (backtest_id) ON DELETE CASCADE,  -- do którego wyniku należy
    trade_no     integer          NOT NULL,   -- numer kolejny transakcji
    side         text             NOT NULL,   -- long / short
    entry_time   timestamptz      NOT NULL,   -- moment wejścia (otwarcie świecy)
    entry_price  double precision NOT NULL,   -- cena wejścia z poślizgiem
    exit_time    timestamptz      NOT NULL,   -- świeca, w której nastąpiło wyjście
    exit_price   double precision NOT NULL,   -- cena wyjścia z poślizgiem
    qty          double precision NOT NULL,   -- wielkość pozycji w walucie bazowej
    exit_reason  text             NOT NULL,   -- powód wyjścia
    gross_pnl    double precision NOT NULL,   -- wynik z samego ruchu ceny
    fees         double precision NOT NULL,   -- prowizje (wejście + wyjście)
    funding      double precision NOT NULL,   -- funding otrzymany (+) lub zapłacony (-)
    net_pnl      double precision NOT NULL,   -- wynik netto = gross - fees + funding
    PRIMARY KEY (backtest_id, trade_no),
    CONSTRAINT trades_side_chk   CHECK (side IN ('long', 'short')),
    CONSTRAINT trades_reason_chk CHECK (exit_reason IN ('signal', 'stop', 'take', 'end'))
);

CREATE TABLE backtest.equity (
    backtest_id  uuid             NOT NULL REFERENCES backtest.runs (backtest_id) ON DELETE CASCADE,  -- do którego wyniku należy
    ts           timestamptz      NOT NULL,   -- początek świecy 1h
    equity       double precision NOT NULL,   -- wartość kapitału na zamknięcie świecy (z niezrealizowanym wynikiem)
    position     smallint         NOT NULL,   -- pozycja: 1 long, -1 short, 0 brak
    PRIMARY KEY (backtest_id, ts)
);