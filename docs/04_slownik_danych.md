# 4. Słownik danych

Źródło prawdy o strukturze to pliki w `migrations/` (wykonywane przez `python -m algotrading.migrate`). Wszystkie znaczniki czasu są typu `timestamptz` i przechowywane w UTC. Kolumny `source_run_id` / `run_id` wskazują uruchomienie w `meta.pipeline_runs`, które zapisało wiersz (lineage).

Konwencja kolumny **Klucz**: PK – klucz główny, FK – klucz obcy.

## Pochodzenie danych (źródło każdej tabeli)

| Tabela | Źródło danych | Zasila ją |
|---|---|---|
| `raw.binance_klines` | Binance Futures API, `/fapi/v1/klines` | `ingestion/backfill_klines.py` |
| `raw.binance_funding` | Binance Futures API, `/fapi/v1/fundingRate` | `ingestion/backfill_funding.py` |
| `raw.binance_open_interest` | Binance Futures API, `/futures/data/openInterestHist` | `ingestion/backfill_open_interest.py` |
| `raw.fred_observations` | FRED API, `/fred/series/observations` | `ingestion/backfill_fred.py` |
| `silver.klines` | `raw.binance_klines` | `transform/silver_klines.py` |
| `silver.funding_rates` | `raw.binance_funding` | `transform/silver_funding.py` |
| `silver.open_interest` | `raw.binance_open_interest` | `transform/silver_open_interest.py` |
| `silver.macro_series` | `config/settings.toml` (sekcja `[[fred.series]]`) | `transform/silver_macro.py` |
| `silver.macro_observations` | `raw.fred_observations` | `transform/silver_macro.py` |
| `gold.candles_15m/1h/4h/1d` | `silver.klines` (continuous aggregates) | odświeżane w `features/build_features.py` |
| `gold.features` | `gold.candles_15m/1h/4h/1d` | `features/build_features.py` |
| `gold.derivatives_features` | `silver.funding_rates`, `silver.open_interest`, `gold.candles_1h` | `features/build_derivatives_features.py` |
| `gold.macro_features` | `silver.macro_observations`, `silver.macro_series` | `features/build_macro_features.py` |
| `gold.market_regime` | `gold.features` (4h, 1d) | `features/build_regime.py` |
| `paper.accounts` | `config/settings.toml` (sekcja `[[paper.accounts]]`) | `paper/trader.py` |
| `paper.positions`, `paper.decisions`, `paper.equity` | `gold.*`, `silver.klines`, `silver.funding_rates`, decyzje risk managera i agenta | `paper/trader.py` |
| `agents.calls` | kontekst z `gold.*` i `paper.*`, odpowiedź modelu z Ollamy | `agents/decision_agent.py` |
| `backtest.runs`, `backtest.trades`, `backtest.equity` | `gold.features`, `gold.market_regime`, `silver.funding_rates` | `backtest/run_backtest.py` |
| `meta.pipeline_runs` | każde uruchomienie zadania | `core/runs.py`, `core/jobs.py` |
| `meta.watermarks` | postęp zadań przyrostowych | `core/watermarks.py` |
| `meta.dq_results` | wyniki testów jakości | `quality/framework.py` |
| `meta.schema_migrations` | wykonane pliki `migrations/*.sql` | `migrate.py` |

---

## Schemat `meta` – działanie potoku

### `meta.pipeline_runs` – jedno uruchomienie zadania

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| run_id | uuid | PK | Identyfikator uruchomienia |
| job_name | text | | Nazwa zadania, np. `backfill_klines`, `dq_silver_klines_full` |
| status | text | | `running` / `success` / `failed` / `aborted` |
| started_at, finished_at | timestamptz | | Początek i koniec (koniec NULL, dopóki trwa) |
| params | jsonb | | Parametry uruchomienia (symbole, tryb, progi) |
| git_commit | text | | Wersja kodu, która wykonała zadanie |
| api_requests, retries | integer | | Liczba zapytań do API i ponowień |
| rows_fetched, rows_written | bigint | | Liczba pobranych i zapisanych wierszy |
| error_message | text | | Treść błędu (wymagana przy `failed`) |

### `meta.watermarks` – stan ładowania przyrostowego

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| source, dataset, symbol, interval | text | PK | Strumień, np. `binance_futures / klines / BTCUSDT / 1m`; `interval = 'none'`, gdy strumień nie ma interwału |
| high_watermark | timestamptz | | Dane kompletne do tego momentu (granica wyłączna) – następne pobranie startuje stąd |
| updated_at | timestamptz | | Ostatnia zmiana |
| last_run_id | uuid | FK | Uruchomienie, które przesunęło watermark |

### `meta.dq_results` – wynik jednego testu jakości

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| id | bigint | PK | Identyfikator |
| run_id | uuid | FK | Uruchomienie testów |
| check_name | text | | Nazwa testu (unikalna w uruchomieniu) |
| target_table, target_column | text | | Testowana tabela i kolumna (NULL dla testów wielokolumnowych) |
| rule_type | text | | `uniqueness`, `completeness`, `range`, `accepted_values`, `referential_integrity`, `freshness`, `domain` |
| severity | text | | `error` – przerywa łańcuch, `warn` – tylko raport |
| passed | boolean | | `true` ⇔ `failed_rows = 0` |
| checked_rows, failed_rows | bigint | | Liczba sprawdzonych i błędnych wierszy |
| details | jsonb | | Próbka (do 5) błędnych wierszy |
| checked_at | timestamptz | | Moment wykonania |

### `meta.schema_migrations` – historia migracji

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| version | integer | PK | Numer z nazwy pliku |
| name | text | | Nazwa pliku |
| checksum | text | | SHA-256 treści – zmiana wykonanej migracji blokuje runner |
| applied_at | timestamptz | | Kiedy wykonano |

---

## Schemat `raw` – odpowiedzi API bez zmian

Wspólna struktura tabel Binance: `id` (bigint) + `ingested_at` (timestamptz) jako PK, `run_id` (FK), `endpoint`, `symbol`, `request_params` (jsonb – parametry zapytania), `record_count` (liczba rekordów w odpowiedzi), `payload` (jsonb – cała odpowiedź). Tabele są hypertabelami po `ingested_at`, kompresowanymi po 7 dniach.

| Tabela | Dodatkowe kolumny | Źródło |
|---|---|---|
| `raw.binance_klines` | interval | `/fapi/v1/klines` |
| `raw.binance_funding` | – | `/fapi/v1/fundingRate` |
| `raw.binance_open_interest` | period | `/futures/data/openInterestHist` |
| `raw.fred_observations` | series_id (zamiast symbol); PK tylko `id`; zwykła tabela | `/fred/series/observations` – `request_params` bez klucza API |

---

## Schemat `silver` – dane oczyszczone

### `silver.klines` – świece OHLCV (hypertabela po `open_time`)

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| symbol | text | PK | `BTCUSDT`, `ETHUSDT`, `SOLUSDT` |
| interval | text | PK | Interwał świecy (`1m`) |
| open_time | timestamptz | PK | Początek świecy – jej identyfikator |
| close_time | timestamptz | | Koniec świecy = open_time + interwał − 1 ms |
| open, high, low, close | numeric(20,8) | | Ceny w USDT |
| volume | numeric(28,8) | | Wolumen w walucie bazowej |
| quote_volume | numeric(28,8) | | Wolumen w USDT |
| trade_count | integer | | Liczba transakcji |
| taker_buy_base_volume, taker_buy_quote_volume | numeric(28,8) | | Wolumen kupna inicjowanego agresywnie (taker) |
| source_run_id | uuid | FK | Lineage |
| updated_at | timestamptz | | Ostatni zapis |

### `silver.funding_rates` – naliczenia fundingu

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| symbol | text | PK | Symbol kontraktu |
| funding_time | timestamptz | PK | Moment naliczenia |
| funding_rate | numeric(12,8) | | Stawka za okres (0.0001 = 0,01%); dodatnia – longi płacą shortom |
| mark_price | numeric(20,8) | | Cena mark w chwili naliczenia (może być NULL) |
| source_run_id, updated_at | | FK | Lineage, ostatni zapis |

### `silver.open_interest` – open interest (hypertabela po `ts`)

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| symbol | text | PK | Symbol kontraktu |
| period | text | PK | Okres agregacji (`5m`) |
| ts | timestamptz | PK | Moment pomiaru |
| open_interest | numeric(28,8) | | Otwarte pozycje w walucie bazowej |
| open_interest_value | numeric(28,8) | | Wartość otwartych pozycji w USDT |
| source_run_id, updated_at | | FK | Lineage, ostatni zapis |

### `silver.macro_series` – wymiar serii makro (synchronizowany z `config/settings.toml`)

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| series_id | text | PK | Identyfikator FRED |
| name, units | text | | Nazwa i jednostka |
| frequency | text | | `daily` / `weekly` / `monthly` |
| publication_lag_days | integer | | Po ilu dniach od daty obserwacji wartość jest znana |
| max_staleness_days | integer | | Po ilu dniach bez nowej obserwacji seria jest nieaktualna |

Serie: DFF (stopa Fed), DGS2 i DGS10 (rentowności 2Y i 10Y), DTWEXBGS (szeroki indeks dolara), NASDAQCOM (Nasdaq Composite), VIXCLS (VIX), M2SL (podaż pieniądza M2).

### `silver.macro_observations` – obserwacje makro

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| series_id | text | PK, FK | Seria |
| obs_date | date | PK | Data, której dotyczy obserwacja (nie data publikacji) |
| value | numeric | | Wartość (braki FRED „.” pomijane) |
| first_seen_at | timestamptz | | Kiedy system pierwszy raz zobaczył wartość |
| source_run_id, updated_at | | FK | Lineage, ostatnia zmiana (rewizja) |

---

## Schemat `gold` – dane do decyzji

### `gold.candles_15m`, `gold.candles_1h`, `gold.candles_4h`, `gold.candles_1d` – continuous aggregates

Agregacja świec 1m z `silver.klines`: `symbol`, `bucket` (początek przedziału), `open` (pierwsze otwarcie), `high` (maksimum), `low` (minimum), `close` (ostatnie zamknięcie), sumy `volume`, `quote_volume`, `trade_count`, `taker_buy_base_volume`, `taker_buy_quote_volume` oraz `candle_count` – liczba świec 1m w przedziale (kontrola kompletności). Odświeżane jawnie w zadaniu `build_features`.

### `gold.features` – cechy techniczne (hypertabela po `bucket`)

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| symbol | text | PK | Symbol |
| timeframe | text | PK | `15m`, `1h`, `4h`, `1d` |
| bucket | timestamptz | PK | Początek świecy; cechy dostępne po bucket + interwał |
| close | double | | Cena zamknięcia |
| ema_20, ema_50, ema_200 | double | | Średnie wykładnicze |
| ema_50_slope | double | | Zmiana EMA 50 w ciągu 5 świec |
| dist_ema_200 | double | | Odległość ceny od EMA 200 (0.05 = 5% powyżej) |
| rsi_14 | double | | RSI Wildera, 0–100 |
| ret_1, ret_4, ret_24 | double | | Logarytmiczne zwroty z 1, 4 i 24 świec |
| atr_14 | double | | Average True Range (Wilder), w jednostkach ceny |
| atr_pct | double | | ATR jako ułamek ceny |
| realized_vol | double | | Odchylenie standardowe zwrotów z 24 świec |
| vol_pctile | double | | Percentyl realized_vol na tle 90 dni (0–1) |
| taker_buy_ratio | double | | Udział kupna takerów w wolumenie (> 0,5 – przewaga kupujących) |
| source_run_id, computed_at | | FK | Lineage, moment obliczenia |

### `gold.derivatives_features` – cechy pochodnych na siatce 1h

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| symbol, bucket | | PK | Symbol, początek świecy 1h (wartości na jej koniec) |
| funding_rate | double | | Ostatnie znane naliczenie |
| funding_7d_avg | double | | Średnia z 7 dni |
| funding_pctile_90d | double | | Percentyl fundingu na tle 90 dni (0–1) |
| oi_value | double | | Wartość OI w USDT |
| oi_change_1h, oi_change_24h | double | | Względna zmiana OI |
| price_ret_24h | double | | Logarytmiczny zwrot ceny z 24 h |

### `gold.macro_features` – cechy makro (jeden wiersz = jeden dzień)

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| as_of_date | date | PK | Dzień, w którym wartości były już opublikowane; do decyzji w dniu D używane są wiersze z `as_of_date < D` |
| fed_funds | double | | Efektywna stopa Fed (%) |
| yield_2y, yield_10y | double | | Rentowności obligacji USA (%) |
| curve_10y_2y | double | | Nachylenie krzywej 10Y − 2Y (ujemne = odwrócona) |
| dxy, dxy_chg_20d | double | | Indeks dolara i jego zmiana z 20 obserwacji |
| vix, vix_pctile_1y | double | | VIX i jego percentyl na tle 252 sesji |
| nasdaq_ret_20d | double | | Logarytmiczny zwrot Nasdaqa z 20 sesji |
| m2_yoy | double | | Roczna dynamika M2 |

### `gold.market_regime` – reżim rynku

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| symbol, timeframe, bucket | | PK | Symbol, `4h` / `1d`, początek świecy |
| trend | text | | `up` / `down` / `range` |
| volatility | text | | `low` / `normal` / `high` |
| regime | text | | Etykieta łączona, np. `up/normal` |
| dist_ema_200, ema_50_slope, vol_pctile | double | | Wejścia klasyfikacji – zapisane, by decyzję dało się odtworzyć |

---

## Schemat `paper` – handel symulowany

### `paper.accounts`

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| account_id | text | PK | `baseline` (bez agenta), `agent` (z agentem) |
| strategy | text | | Strategia sterująca kontem |
| initial_capital | double | | Kapitał startowy (USDT) |
| cash | double | | Gotówka po zrealizowanych wynikach, prowizjach i fundingu |
| peak_equity | double | | Najwyższy kapitał (do obsunięcia) |
| halted, halt_reason | boolean, text | | Kill switch i jego powód |

### `paper.positions`

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| position_id | bigint | PK | Identyfikator |
| account_id | text | FK | Konto (maks. jedna otwarta pozycja na symbol – indeks unikalny) |
| symbol, side | text, smallint | | Symbol; 1 long, −1 short |
| qty | double | | Wielkość w walucie bazowej |
| entry_time, entry_price | | | Wejście (cena z poślizgiem) |
| stop_price, take_price | double | | Stop-loss i take-profit |
| checked_until, funding_until | timestamptz | | Do kiedy sprawdzono stop/TP na świecach 1m i rozliczono funding |
| status | text | | `open` / `closed` |
| exit_time, exit_price, exit_reason | | | Wyjście; powód: `signal`, `stop`, `take`, `manual` |
| fees, funding, net_pnl | double | | Prowizje, funding (+ otrzymany), wynik netto |

### `paper.decisions` – jedna decyzja na konto, symbol i świecę 1h

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| decision_id | bigint | PK | Identyfikator |
| account_id, symbol, bar | | UNIQUE | Konto, symbol, świeca decyzji |
| decided_at | timestamptz | | Faktyczny moment decyzji |
| current_side, desired_side | smallint | | Pozycja przed decyzją i pożądana przez strategię |
| action | text | | `hold`, `open`, `close`, `flip`, `rejected` |
| approved | boolean | | Werdykt risk managera (NULL – brak propozycji otwarcia) |
| reasons | text[] | | Powody odrzucenia lub modyfikacji |
| context | jsonb | | Dane wejściowe decyzji |
| agent_call_id | bigint | FK | Wywołanie agenta (NULL – bez agenta) |

### `paper.equity` – krzywa kapitału (co minutę)

`account_id`, `ts` (PK), `equity`, `cash`, `unrealized` (wynik niezrealizowany), `open_positions`.

---

## Schemat `agents`

### `agents.calls` – dziennik wywołań agenta LLM

| Kolumna | Typ | Klucz | Opis |
|---|---|---|---|
| call_id | bigint | PK | Identyfikator |
| called_at | timestamptz | | Moment wywołania |
| account_id | text | FK | Konto |
| symbol, bar | | | Symbol i świeca 1h decyzji |
| proposed_side | smallint | | Kierunek proponowany przez strategię |
| model | text | | Model, np. `qwen3:8b` |
| prompt_version, prompt_hash | text | | Wersja (plik) i skrót treści promptu |
| context | jsonb | | Pełne wejście agenta |
| raw_output | text | | Surowa odpowiedź modelu |
| decision | jsonb | | Sparsowana decyzja: `decision`, `size_factor`, `confidence`, `reasoning`, `key_factors` |
| error | text | | Opis błędu – dokładnie jedno z `decision` / `error` jest wypełnione |
| latency_ms, prompt_tokens, completion_tokens | integer | | Czas i zużycie tokenów |

---

## Schemat `backtest`

| Tabela | Klucz | Zawartość |
|---|---|---|
| `backtest.runs` | backtest_id | Strategia, `params` (jsonb – pełne parametry), symbol lub `PORTFOLIO`, okres, `metrics` (jsonb – zwrot, Sharpe, obsunięcie, statystyki transakcji, benchmark buy & hold) |
| `backtest.trades` | backtest_id, trade_no | Strona, wejście/wyjście (czas, cena), qty, powód wyjścia (`signal`/`stop`/`take`/`end`), gross_pnl, fees, funding, net_pnl |
| `backtest.equity` | backtest_id, ts | Kapitał na zamknięcie każdej świecy 1h i pozycja |

---

## Testy jakości danych

| Test | Tabela | Rodzaj | Istotność | Reguła |
|---|---|---|---|---|
| klines_no_gaps | silver.klines | completeness | warn | Brak przerw dłuższych niż interwał |
| klines_freshness | silver.klines | freshness | error | Ostatnia świeca każdego symbolu < 15 min |
| klines_ohlc_consistency | silver.klines | domain | error | high ≥ max(open, close), low ≤ min(open, close), low > 0 |
| klines_close_time_consistency | silver.klines | domain | error | close_time = open_time + interwał − 1 ms |
| klines_volume_range | silver.klines | range | error | Wolumeny ≥ 0, kupno takerów ≤ wolumen |
| klines_accepted_values | silver.klines | accepted_values | error | Tylko symbole i interwały z konfiguracji |
| klines_price_jump | silver.klines | domain | warn | Zmiana zamknięcia między świecami ≤ 20% |
| funding_freshness | silver.funding_rates | freshness | error | Ostatnie naliczenie < 9 h |
| funding_value_range | silver.funding_rates | range | error | abs(stawka) ≤ 5% za okres, cena mark > 0 |
| oi_freshness | silver.open_interest | freshness | error | Ostatni pomiar < 30 min |
| oi_no_gaps | silver.open_interest | completeness | warn | Brak przerw w szeregu 5m |
| oi_value_range | silver.open_interest | range | error | Wartości nieujemne |
| oi_accepted_values | silver.open_interest | accepted_values | error | Tylko znane symbole i okresy |
| oi_price_consistency | silver.open_interest | domain | warn | Cena implikowana z OI (wartość / liczba) różni się od zamknięcia świecy o ≤ 2% |
| macro_freshness | silver.macro_observations | freshness | error | Wiek serii ≤ jej `max_staleness_days` |
| macro_value_range | silver.macro_observations | range | error | Stopy procentowe w przedziale −10…50%, pozostałe serie > 0 |
| macro_jump | silver.macro_observations | domain | warn | Zmiana stopy ≤ 1,5 pkt proc., pozostałych serii ≤ 20% |
| macro_accepted_values | silver.macro_observations | accepted_values | error | Tylko serie z konfiguracji |

Testy świec co minutę obejmują ostatnie 2 dni; raz na dobę (`dq_silver_klines_full`) wykonywane są na całej historii.
