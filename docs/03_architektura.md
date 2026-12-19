# 3. Architektura

## Diagram przepływu danych

![Diagram przepływu danych](img/przeplyw_danych.png)

*Źródło diagramu (Mermaid): [img/przeplyw_danych.mmd](img/przeplyw_danych.mmd)*

## Warstwy danych

| Warstwa | Zasada | Przykład |
|---|---|---|
| **raw** | Jeden wiersz = jedna odpowiedź API, zapisana bez zmian (JSONB). Pozwala odtworzyć silver bez ponownego pobierania. | `raw.binance_klines.payload` |
| **silver** | Dane rozpakowane do kolumn, właściwe typy (`numeric` dla cen), UTC, deduplikacja po kluczu naturalnym (upsert). Reguły dziedzinowe sprawdzane testami jakości, nie ograniczeniami CHECK – błędne dane są wykrywane i raportowane, a nie odrzucane bez śladu. | `silver.klines (symbol, interval, open_time)` |
| **gold** | Dane gotowe do decyzji: świece wyższych interwałów, cechy techniczne, cechy pochodnych i makro, reżim rynku. | `gold.features`, `gold.market_regime` |
| **meta** | Dane o działaniu potoku: każde uruchomienie, watermarki strumieni, wyniki testów jakości, historia migracji. | `meta.pipeline_runs` |

Schematy `paper`, `agents` i `backtest` przechowują wyniki działania systemu (decyzje, wywołania agenta, symulacje), a nie dane wejściowe.

## Orkiestracja

Scheduler (`src/algotrading/scheduler.py`, APScheduler) uruchamia cztery łańcuchy. Błąd kroku przerywa tylko bieżący cykl danego łańcucha; następny cykl zaczyna od watermarku, więc nadrabia zaległości.

| Łańcuch | Harmonogram (UTC) | Kroki |
|---|---|---|
| `klines` | co minutę, 10. s | backfill_klines → transform_silver_klines → dq_silver_klines (okno 2 dni) → build_features → build_regime → paper_trader |
| `derivatives` | co 5 min, 30. s | backfill_funding → backfill_open_interest → transform_silver_funding → transform_silver_open_interest → dq_silver_derivatives → build_derivatives_features |
| `macro` | co godzinę, 7. min | backfill_fred → transform_silver_macro → dq_silver_macro → build_macro_features |
| `dq_full` | raz na dobę, 3:17 | dq_silver_klines_full (testy świec na całej historii) |

Każde zadanie działa w szkielecie `run_job` (`core/jobs.py`): wpis w `meta.pipeline_runs` ze statusem `running`, wykonanie, zapis `success` / `failed` / `aborted` z licznikami i treścią błędu oraz commitem Gita.

## Ochrona przed błędem wyprzedzającego spojrzenia

| Miejsce | Zabezpieczenie |
|---|---|
| Świece | Pobierane są tylko świece zamknięte (`close_time < teraz`). Cechy świecy wolno użyć dopiero po `bucket + długość interwału`. |
| Reżim w backteście | Łączony z sygnałami po czasie dostępności (`available_at = bucket + interwał`), `merge_asof` wstecz. |
| Pochodne | Funding i OI dołączane do świec 1h przez as-of join wstecz (OI z tolerancją 15 min). |
| Makro | Seria przesunięta o `publication_lag_days`; agent i strategia używają w dniu D tylko `as_of_date < D`. `first_seen_at` zapisuje, kiedy system pierwszy raz zobaczył wartość. |
| Backtest | Wejście po cenie otwarcia następnej świecy, poślizg 2 bp, prowizja takera 0,05%, funding; przy jednoczesnym trafieniu stopu i take-profitu w jednej świecy przyjmowany jest stop (wariant konserwatywny). |

## Decyzja handlowa 

1. Po zamknięciu świecy 1h strategia wyznacza pożądaną pozycję (1 / 0 / -1).
2. Risk manager (`risk/risk_manager.py`, czysta funkcja) sprawdza wszystkie limity i zbiera powody odrzucenia: kill switch, wiek danych, dzienny limit straty, liczba pozycji, zgodność z reżimem, blokada ponownego wejścia, brak ATR. Wielkość pozycji: `min(kapitał × 1% / odległość stopu, wolny kapitał / cena)`, minimum 10 USDT.
3. Na koncie `agent` zatwierdzona propozycja trafia do agenta LLM z kontekstem: 12 ostatnich świec 1h, reżim 4h i 1d, pochodne, makro, ostatnie transakcje. Wielkość pozycji jest mnożona przez `size_factor` (0–1).
4. Pozycja jest zapisywana w `paper.positions`, decyzja z pełnym kontekstem w `paper.decisions`. Stop-loss i take-profit sprawdzane są co minutę na świecach 1m; funding rozliczany na bieżąco.

## Wdrożenie

![Diagram wdrożenia](img/wdrozenie.png)

*Źródło diagramu (Mermaid): [img/wdrozenie.mmd](img/wdrozenie.mmd)*

Usługi `ollama`, `scheduler` i `dashboard` należą do profilu `server` i uruchamiają się z `--profile server`. Lokalnie (Windows) działa tylko kontener bazy, a scheduler i dashboard uruchamiane są przez `uv run`.

Serwer: AWS EC2 `m7i-flex.large` (2 vCPU, 8 GB RAM, dysk 30 GB gp3, 4 GB swapu), Ubuntu 24.04, region eu-north-1 (Sztokholm), plan AWS Free. Grupa zabezpieczeń przepuszcza wyłącznie SSH (port 22) z adresu operatora; baza i dashboard nasłuchują tylko na `127.0.0.1`. Kod trafia na serwer przez `git pull` z kluczem wdrożeniowym tylko do odczytu, a sekrety (`.env`, hasła wygenerowane losowo na serwerze) nie opuszczają maszyny.
