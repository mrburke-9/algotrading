# Postęp prac

Przebieg budowy systemu według etapów. Szczegóły zmian: `git log`.

> Zgodnie z ustaleniem z prowadzącym termin projektu przedłużono do końca semestru, a postęp jest opisany według etapów prac zamiast czterech tygodni (bez tagów `tydzien-1…4`).

## Etap 1 – fundamenty i pobieranie danych (17–18.11.2026)
- Środowisko: Python 3.12 + uv, TimescaleDB w Dockerze, konfiguracja z `.env` (pydantic-settings) i `config/settings.toml`.
- Runner migracji SQL z sumami kontrolnymi; schematy `raw`, `silver`, `gold`, `meta`; tabele `meta.pipeline_runs`, `meta.watermarks`, `meta.dq_results`.
- Klient REST Binance Futures z kontrolą limitu wagi zapytań i ponawianiem; backfill świec 1m od 2024-01-01 z watermarkami.
- Transformacja raw → silver dla świec; 7 testów jakości `silver.klines`.
- Wspólny szkielet zadań (`run_job`, `cli`) i scheduler APScheduler uruchamiający łańcuch co minutę.

## Etap 2 – kolejne źródła i warstwa gold (27.11.2026)
- Funding i open interest z Binance (raw → silver, 7 testów jakości).
- Dane makro z FRED: 7 serii, opóźnienie publikacji, śledzenie rewizji (4 testy jakości).
- Gold: świece 15m/1h/4h/1d (continuous aggregates), cechy techniczne (własna implementacja wskaźników), cechy pochodnych, cechy makro, reżim rynku 4h/1d.

## Etap 3 – strategia, ryzyko, paper trading (29.11.2026)
- Backtest z prowizjami, poślizgiem i fundingiem; strategia bazowa EMA 20/50 + filtr reżimu; metryki i benchmark buy & hold.
- Wniosek: strategia traci głównie na kosztach i w konsolidacji, ale ma mniejsze obsunięcie niż buy & hold.
- Risk manager jako czysta funkcja (9 testów jednostkowych).
- Paper trading na żywo w łańcuchu świec: stop-loss / take-profit na świecach 1m, funding, kill switch.

## Etap 4 – agent LLM, dashboard, wdrożenie (1–2.12.2026)
- Agent LLM (Ollama, qwen3:8b): schemat odpowiedzi (6 testów), kontekst bez look-ahead, wersjonowany prompt, dziennik wywołań `agents.calls`.
- Paper trading dla dwóch kont: `baseline` (bez agenta) i `agent`.
- Dashboard Streamlit: 4 zakładki = 4 pytania z karty projektu.
- Docker: obraz aplikacji, usługi scheduler / dashboard / ollama w profilu `server`, łagodne zatrzymanie (SIGTERM).
- Testy jakości świec co minutę w oknie 2 dni + pełny przegląd dobowy; naprawa łańcucha makro.
- Rola bazy `dashboard_ro` tylko do odczytu; poprawiony `.env.example`.
- Dokumentacja w `docs/` (kontekst, perspektywy, architektura z diagramami, słownik danych, rejestr decyzji, ograniczenia), README, PROGRESS.

## Etap 5 – wdrożenie na serwer (8.12.2026)
- Zmiana platformy: Oracle Cloud Always Free (maszyny A1 przez wiele dni niedostępne) → AWS EC2 `m7i-flex.large` w planie AWS Free (decyzja D21).
- Serwer: Ubuntu 24.04, Docker, 4 GB swapu, zapora tylko SSH z adresu operatora, kod przez deploy key tylko do odczytu, hasła wygenerowane losowo na serwerze.
- Przypięta wersja Ollamy (0.40.15); na serwerze model `qwen3:4b` przez zmienną `AGENT_MODEL` (D24).
- Naprawa: przywrócone zadanie łańcucha makro w schedulerze (zniknęło przy dodawaniu pełnego przeglądu DQ).
- Pierwsze uruchomienie: ~4,6 mln świec 1m od 2024-01-01, wszystkie łańcuchy i testy jakości działają; pierwsza decyzja paper tradingu (short SOLUSDT) zatwierdzona przez agenta.
- Backtest na serwerze (od 2024-08-01): portfel −10,4%, maks. obsunięcie −17,9% wobec −67% do −81% dla buy & hold.

## Etap 6 – wyniki (8–19.12.2026)
- 11 dni pracy ciągłej na serwerze: 100% udanych pobrań i transformacji; testy jakości blokowały łańcuch tylko przy pierwszym starcie.
- Paper trading: po 9 transakcji na konto; `baseline` −1,47%, `agent` −0,35%. Różnica wynika z jednej transakcji (ETH 14.12).
- Agent: 27 wywołań (9 approve, 17 reject, 1 przekroczenie limitu czasu), średnio 230 s na odpowiedź; błędy w porównaniach liczbowych opisane w ograniczeniach.
- Zmiana reguły zapory po zmianie domowego adresu IP operatora.
- Dokument z wynikami i zapytaniami SQL: `docs/07_wyniki.md`.

## Możliwe dalsze kroki
- Warianty strategii z podziałem in-sample / out-of-sample.
- Automatyczne kopie zapasowe bazy i alerty o błędach.
- Dodatkowe źródła danych specyficzne dla krypto (np. likwidacje, przepływy na giełdy).
