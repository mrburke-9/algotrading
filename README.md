# Algotrading – potok danych dla systemu handlu kryptowalutami

Projekt zaliczeniowy z przedmiotu **Inżynieria danych**. System automatycznie pobiera dane rynkowe (Binance Futures) i makroekonomiczne (FRED), przechowuje je warstwowo w TimescaleDB (raw → silver → gold), weryfikuje ich jakość i na tej podstawie prowadzi **paper trading** BTC, ETH i SOL na dwóch kontach: strategii regułowej oraz tej samej strategii filtrowanej przez lokalnego agenta LLM. Wyniki prezentuje dashboard w Streamlit.

> System prowadzi wyłącznie handel symulowany. Nie składa zleceń na giełdzie i nie stanowi rekomendacji inwestycyjnej.

![Diagram przepływu danych](docs/img/przeplyw_danych.png)

## Dokumentacja

| Dokument | Zawartość |
|---|---|
| [docs/01_kontekst.md](docs/01_kontekst.md) | Problem, odbiorcy, pytania, zakres |
| [docs/02_perspektywy.md](docs/02_perspektywy.md) | Perspektywa biznesowa, dziedzinowa, techniczna, prawno-etyczna |
| [docs/03_architektura.md](docs/03_architektura.md) | Diagramy architektury, warstwy, orkiestracja |
| [docs/04_slownik_danych.md](docs/04_slownik_danych.md) | Tabele, kolumny, testy jakości |
| [docs/05_rejestr_decyzji.md](docs/05_rejestr_decyzji.md) | Rejestr decyzji projektowych |
| [docs/06_ograniczenia.md](docs/06_ograniczenia.md) | Ograniczenia |
| [docs/07_wyniki.md](docs/07_wyniki.md) | Wyniki działania: niezawodność potoku, backtest, paper trading, wkład agenta |
| [PROGRESS.md](PROGRESS.md) | Przebieg prac |

## Wymagania

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows / macOS) lub Docker Engine z wtyczką compose (Linux)
- [uv](https://docs.astral.sh/uv/) – instaluje Pythona 3.12 i zależności z `uv.lock`
- [Ollama](https://ollama.com/) z modelem `qwen3:8b` – tylko dla konta z agentem (lokalnie; na serwerze działa w kontenerze z modelem `qwen3:4b`)
- Darmowy klucz API FRED: https://fred.stlouisfed.org/docs/api/api_key.html

Projekt nie wymaga żadnych płatnych licencji ani usług.

## Uruchomienie lokalne

```bash
git clone https://github.com/mrburke-9/algotrading.git
cd algotrading

# 1. Konfiguracja: skopiuj wzór i wpisz własne hasła oraz klucz FRED
cp .env.example .env            # Windows PowerShell: Copy-Item .env.example .env

# 2. Baza danych (TimescaleDB w Dockerze)
docker compose -f docker/docker-compose.yml up -d db

# 3. Zależności Pythona
uv sync

# 4. Schematy i tabele (+ hasło roli dashboard_ro z .env)
uv run python -m algotrading.migrate

# 5. Model dla agenta (opcjonalnie)
ollama pull qwen3:8b

# 6. Potok danych i paper trading (zostaw w osobnym terminalu)
uv run python -m algotrading.scheduler

# 7. Dashboard: http://localhost:8501
uv run streamlit run src/algotrading/app/dashboard.py
```

Pierwsze uruchomienie schedulera pobiera historię świec 1m od daty `backfill_start` z `config/settings.toml`, co trwa kilkadziesiąt minut. Kolejne cykle są przyrostowe.

### Inne polecenia

```bash
uv run pytest                                                 # testy jednostkowe (risk manager, schemat agenta)
uv run python -m algotrading.backtest.run_backtest            # backtest strategii bazowej -> schemat backtest
uv run python -m algotrading.quality.silver_klines --full     # testy jakości świec na całej historii
uv run python -m algotrading.agents.dry_run BTCUSDT long      # próbne wywołanie agenta bez otwierania pozycji
```

Każdy krok potoku można też uruchomić osobno: `uv run python -m algotrading.<moduł>`, np. `algotrading.ingestion.backfill_klines`.

## Wdrożenie na serwer (Docker Compose)

System działa na AWS EC2 (`m7i-flex.large`: 2 vCPU, 8 GB RAM, Ubuntu 24.04) w planie AWS Free. Na serwerze z Linuksem i Dockerem wszystkie usługi działają w kontenerach (profil `server`):

```bash
git clone git@github.com:mrburke-9/algotrading.git && cd algotrading    # klucz wdrożeniowy tylko do odczytu
cp .env.example .env && nano .env                                       # nowe, losowe hasła (np. openssl rand -hex 24); AGENT_MODEL=qwen3:4b
docker compose -f docker/docker-compose.yml --profile server up -d db ollama
docker compose -f docker/docker-compose.yml --profile server exec ollama ollama pull qwen3:4b
docker compose -f docker/docker-compose.yml --profile server up -d --build
docker compose -f docker/docker-compose.yml --profile server logs -f scheduler   # podgląd potoku
docker compose -f docker/docker-compose.yml --profile server exec scheduler python -m algotrading.backtest.run_backtest   # backtest (ręcznie)
```

Baza (5432) i dashboard (8501) nasłuchują tylko na `127.0.0.1`, a zapora przepuszcza wyłącznie SSH z adresu operatora. Dashboard otwiera się przez tunel SSH z własnego komputera:

```bash
ssh -i <klucz> -N -L 8502:127.0.0.1:8501 ubuntu@<adres-serwera>
# następnie w przeglądarce: http://localhost:8502 (8502, bo 8501 zajmuje lokalny dashboard)
```

Aktualizacja: commit i push lokalnie, a na serwerze `git pull` i `up -d --build`. Przed końcem planu AWS Free: kopia bazy (`pg_dump`).

## Konfiguracja

| Plik | Zawartość | W repozytorium |
|---|---|---|
| `.env` | Sekrety: hasła do bazy, hasło roli `dashboard_ro`, klucz FRED | **nie** (`.gitignore`) |
| `.env.example` | Wzór `.env` z przykładowymi wartościami | tak |
| `config/settings.toml` | Symbole, interwały, serie FRED, progi reżimu, parametry backtestu, limity ryzyka, agent, konta paper tradingu | tak |

Konfiguracja jest walidowana przy starcie (pydantic) – błędna wartość zatrzymuje program z czytelnym komunikatem.

## Struktura repozytorium

```
config/settings.toml          konfiguracja bez sekretów
docker/                       Dockerfile i docker-compose.yml
docs/                         dokumentacja (diagramy w docs/img)
migrations/                   migracje SQL (001–011)
src/algotrading/
  core/                       konfiguracja, połączenia, rejestr uruchomień, watermarki
  ingestion/                  pobieranie: Binance (świece, funding, OI), FRED
  transform/                  raw -> silver
  quality/                    framework testów jakości i testy dla tabel silver
  features/                   warstwa gold: wskaźniki, cechy, reżim
  backtest/                   silnik backtestu, strategie, metryki
  risk/                       risk manager
  agents/                     agent LLM: kontekst, klient Ollamy, prompt, schemat odpowiedzi
  paper/                      paper trading
  app/                        dashboard Streamlit
  migrate.py, scheduler.py    runner migracji, harmonogram
tests/                        testy jednostkowe (pytest)
```

## Jakość danych

18 automatycznych testów (5 rodzajów reguł: completeness, freshness, range, accepted_values, domain) uruchamianych w każdym cyklu potoku. Pełna lista: [docs/04_slownik_danych.md](docs/04_slownik_danych.md#testy-jakości-danych).

Niezaliczony test jest widoczny dla osoby uruchamiającej potok na trzy sposoby:
1. **w terminalu / logach** – linia `[FAIL] nazwa_testu: X/Y błędnych` z przykładami błędnych wierszy;
2. **zatrzymanie łańcucha** – test o istotności `error` zgłasza `DataQualityError`, kolejne kroki (cechy, decyzje) nie wykonują się, a uruchomienie ma status `failed` w `meta.pipeline_runs`;
3. **w dashboardzie** – zakładka „4. Jakość danych” pokazuje ostatni wynik każdego testu, świeżość strumieni i ostatnie błędy.

## Wykorzystanie AI

**Przy tworzeniu projektu** korzystałem z asystenta AI **Claude (Anthropic)**:
- **projektowanie** – omawianie architektury (warstwy, watermarki, testy jakości, ochrona przed look-ahead bias), wybór narzędzi i parametrów; decyzje podejmowałem sam (zob. rejestr decyzji);
- **kod infrastruktury** – migracje SQL, konfiguracja Dockera, moduły pobierania, transformacji, testów jakości, cech, backtestu i dashboardu powstawały z pomocą asystenta; każdy fragment przeglądałem, wprowadzałem do projektu, uruchamiałem i poprawiałem błędy;
- **moduły agenta** – logikę agenta pisałem samodzielnie i porównywałem z wersją referencyjną asystenta;
- **diagnostyka** – analiza komunikatów błędów (konfiguracja, Docker, Git, wdrożenie na serwer);
- **dokumentacja** – szkic dokumentów w `docs/` i tego pliku na podstawie kodu repozytorium; treść zweryfikowałem i uzupełniłem.

**W działaniu systemu** model językowy **Qwen3** uruchamiany przez Ollamę – lokalnie w wersji **8B**, a na serwerze (8 GB RAM) w lżejszej wersji **4B**, wybieranej zmienną `AGENT_MODEL` z `.env` – pełni rolę filtra propozycji strategii na koncie `agent`. Może jedynie zatwierdzić, zmniejszyć lub odrzucić transakcję, a każde jego wywołanie jest zapisywane w `agents.calls` (zob. [docs/02_perspektywy.md](docs/02_perspektywy.md#24-perspektywa-prawno-etyczna)).

## Dane i licencje

Dane rynkowe pochodzą z publicznego API Binance, dane makro z FRED (Federal Reserve Bank of St. Louis). Serie NASDAQCOM i VIXCLS są chronione prawem autorskim ich właścicieli i nie są redystrybuowane – repozytorium nie zawiera żadnych danych, a jedynie kod, który je pobiera.
