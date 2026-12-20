# 2. Cztery perspektywy

## 2.1 Perspektywa biznesowa

**Odbiorcy i wspierane decyzje.** Odbiorcami są operator systemu (trader-analityk) i osoba oceniająca strategię (zob. [01_kontekst.md](01_kontekst.md)). System wspiera trzy decyzje i procesy: bieżący nadzór nad tym, czy dane i decyzje systemu są wiarygodne (interwencja przy błędach lub kill switchu), ocenę, czy strategia i warstwa agenta LLM są warte dalszego rozwoju, oraz sam proces paper tradingu – automatyczne decyzje co godzinę z pełnym zapisem danych wejściowych.

**Wartość dla odbiorcy.** System zastępuje ręczne śledzenie kilku źródeł danych jednym, stale aktualnym widokiem rynku i pozwala testować strategię na żywo bez ryzyka kapitału. Najważniejsza wartość to **zaufanie do danych**: każda decyzja jest zapisana z kompletem danych wejściowych, natomiast każdy cykl potoku przechodzi przez automatyczne testy jakości, które blokują decyzje przy nieaktualnych lub błędnych danych.

**Mierniki sukcesu.**

| Miernik | Gdzie widać |
|---|---|
| Świeżość danych (świece < 15 min, OI < 30 min, funding < 9 h, makro wg serii) | Dashboard, zakładka 4; `meta.dq_results` |
| Odsetek udanych uruchomień zadań | Dashboard, zakładka 4; `meta.pipeline_runs` |
| Wynik i obsunięcie kapitału kont paper tradingu na tle buy & hold | Dashboard, zakładka 2 |
| Różnica wyników konta z agentem i bez agenta | Dashboard, zakładka 3 |

**Koszty.** Projekt nie wymaga płatnych licencji: dane z darmowych API (Binance, FRED), oprogramowanie open source, model LLM uruchamiany lokalnie. Jedynym kosztem jest serwer. Obecnie pokrywają go kredyty planu AWS Free (200 USD, bez obciążania karty), a przybliżony koszt utrzymania po ich wyczerpaniu wynosi:

| Pozycja | Koszt (ceny on-demand, region eu-north-1) |
|---|---|
| Maszyna EC2 `m7i-flex.large` (2 vCPU, 8 GB RAM) | ok. 0,10 USD/h, czyli ok. 73 USD/mies. |
| Dysk 30 GB gp3 i publiczny adres IPv4 | ok. 6 USD/mies. |
| **Razem** | **ok. 2,65 USD/dzień, ok. 80 USD/mies.** |

Tańsze warianty: rezerwacja lub instancja spot (zwykle o 30–70% taniej), mniejsza maszyna bez agenta LLM (model zajmuje większość pamięci i czasu procesora), albo darmowa maszyna Oracle Cloud Always Free, gdy jest dostępna w regionie (decyzja D21). Czas pracy operatora ogranicza się do okresowego przeglądu dashboardu i ewentualnej aktualizacji reguły zapory.

## 2.2 Perspektywa dziedzinowa (rynek kryptowalut)

**Instrument.** Kontrakty perpetual USDT-M nie wygasają; ich cenę przy rynku spot utrzymuje **funding** – okresowa płatność (zwykle co 8 h) między stronami. Dodatni funding oznacza, że longi płacą shortom, czyli przewagę kupujących z dźwignią. Skrajne wartości fundingu (percentyl > 0,9 lub < 0,1) sygnalizują zatłoczone pozycjonowanie i ryzyko gwałtownego odwrócenia.

**Open interest (OI)** – wartość otwartych kontraktów. Wzrost OI razem z ceną oznacza napływ nowego kapitału w kierunku trendu; wzrost ceny przy spadającym OI – zamykanie shortów, często krótkotrwałe.

**Reżim rynku.** Strategie trendowe zarabiają w trendzie i tracą w konsolidacji (wiele małych strat i prowizji). System klasyfikuje reżim regułowo na świecach 4h i 1d:

- trend **up**, gdy cena jest ponad 2% nad EMA 200 i EMA 50 rośnie; **down** – symetrycznie; w pozostałych przypadkach **range**;
- zmienność **low / normal / high** według percentyla zmienności zrealizowanej (progi 0,33 / 0,67) na tle 90 dni.

**Kontekst makro.** Kryptowaluty reagują na płynność i apetyt na ryzyko na rynkach tradycyjnych: stopy Fed, rentowności obligacji USA i nachylenie krzywej, siłę dolara, VIX, Nasdaq, podaż pieniądza M2. Dane makro są publikowane z opóźnieniem i rewidowane, dlatego system przesuwa każdą serię o jej `publication_lag_days` i używa w dniu D tylko wartości opublikowanych przed D.

**Strategia bazowa** (`ema_trend_regime`): long, gdy EMA 20 > EMA 50 na 1h i reżim dzienny jest wzrostowy; short – symetrycznie. Stop-loss 2 × ATR, take-profit 4 × ATR, ryzyko 1% kapitału na transakcję. Przy takim stosunku zysku do ryzyka strategia jest opłacalna przed kosztami już przy trafności ok. 33%.

**Agent LLM** nie prognozuje cen. Ocenia, czy kontekst rynku wspiera konkretną propozycję strategii, i może ją zatwierdzić, zmniejszyć albo odrzucić – nigdy zwiększyć. Prompt (`src/algotrading/agents/prompts/decision_v1.md`) zawiera opis znanej słabości strategii (konsolidacja) i listę sygnałów za i przeciw transakcji.

## 2.3 Perspektywa techniczna

| Obszar | Rozwiązanie |
|---|---|
| Język, zależności | Python 3.12, uv (`pyproject.toml`, `uv.lock`) |
| Baza danych | PostgreSQL 17 + TimescaleDB 2.26 (hypertabele, kompresja, continuous aggregates) w Dockerze |
| Warstwy | `raw` (odpowiedzi API bez zmian); `silver` (typy, UTC, deduplikacja); `gold` (świece wyższych interwałów, cechy, reżim) + `meta` (uruchomienia, watermarki, wyniki testów) |
| Pobieranie | REST Binance Futures i FRED; ładowanie przyrostowe z watermarkami zapisywanymi w tej samej transakcji co dane; kontrola limitu wagi zapytań Binance, ponawianie z wykładniczym opóźnieniem |
| Orkiestracja | APScheduler: świece co 1 min, funding i OI co 5 min, makro co 1 h, pełny przegląd jakości raz na dobę |
| Jakość danych | Własny framework (`quality/framework.py`): 18 testów, 5 rodzajów reguł (completeness, freshness, range, accepted_values, domain), wyniki w `meta.dq_results`; test `error` przerywa łańcuch |
| Agent | Ollama (`qwen3:8b` lokalnie, `qwen3:4b` na serwerze z 8 GB RAM – decyzja D24), odpowiedź wymuszona schematem JSON, walidacja pydantic, każde wywołanie w `agents.calls` |
| Aplikacja | Streamlit + Plotly, konto bazy tylko do odczytu |
| Testy jednostkowe | pytest: risk manager (9 testów), schemat odpowiedzi agenta (6 testów) |
| Wdrożenie | AWS EC2 (plan AWS Free) + Docker Compose (profil `server`): baza, Ollama, scheduler, dashboard; porty tylko na 127.0.0.1, dostęp przez tunel SSH |

Szczegóły elementów technicznych: [03_architektura.md](03_architektura.md), [04_slownik_danych.md](04_slownik_danych.md).

### Co należałoby zmienić przy stukrotnie większym wolumenie danych

Obecnie system przetwarza 3 symbole ze świecami 1m (ok. 1,5 mln świec rocznie na symbol, kilka milionów wierszy w `silver.klines`). Stukrotny wolumen to np. ok. 300 symboli albo przejście ze świec minutowych na dane sekundowe / transakcyjne – setki milionów wierszy i setki GB danych.

| Obszar | Obecne rozwiązanie | Zmiana przy skali ×100 |
|---|---|---|
| Pobieranie | REST co minutę, osobne zapytanie na symbol | Limit wagi zapytań Binance zostałby przekroczony – przejście na strumienie WebSocket (wiele symboli w jednym połączeniu), a historię pobierać z plików zbiorczych Binance zamiast z API |
| Warstwa raw | Odpowiedzi JSONB w PostgreSQL, kompresja po 7 dniach | Surowe dane w magazynie obiektowym jako pliki Parquet partycjonowane po dacie i symbolu; w bazie tylko silver i gold |
| Baza | Jedna instancja TimescaleDB, kompresja tylko w raw | Kompresja także w silver, polityki retencji (świece 1m tylko z ostatnich miesięcy, starsze wyłącznie jako agregaty), większa maszyna, replika tylko do odczytu dla dashboardu |
| Transformacje i cechy | SQL na całym oknie, cechy w pandas sekwencyjnie po symbolach | Równoległe przetwarzanie symboli (pula procesów / kolejka zadań), cechy w Polars lub bezpośrednio w SQL |
| Testy jakości | Okno 2 dni co minutę + pełny przegląd dobowy | Testy przyrostowe na nowych partiach danych, pełny przegląd na próbce lub tygodniowo, wyniki agregowane per symbol |
| Orkiestracja | Jeden proces APScheduler | Orkiestrator z zależnościami i ponawianiem (Dagster / Prefect) i workery skalowane poziomo; alerty o błędach |
| Agent LLM | Lokalny model na CPU, kilka wywołań dziennie | Wywołania rosną proporcjonalnie do liczby sygnałów – serwer z GPU albo hostowane API, kolejka zapytań i limit czasu na decyzję |
| Dashboard | Zapytania wprost do tabel gold, cache 60 s | Wstępnie zagregowane widoki, dłuższy cache, osobna replika bazy |

Architektura warstwowa, ładowanie przyrostowe z watermarkami i rejestr uruchomień pozostają bez zmian – skalowanie dotyczy głównie sposobu pobierania, formatu przechowywania i równoległości przetwarzania.

## 2.4 Perspektywa prawno-etyczna

**Licencje danych.**

- **Binance** – publiczne dane rynkowe pobierane przez oficjalne API, zgodnie z limitami zapytań. System nie redystrybuuje danych; służą wyłącznie do analizy w ramach projektu.
- **FRED** – dostęp przez darmowy klucz API. Część serii należy do podmiotów trzecich i jest chroniona prawem autorskim: **NASDAQCOM** (Nasdaq) i **VIXCLS** (Cboe). Tych danych **nie wolno redystrybuować** – nie są publikowane w repozytorium ani udostępniane publicznie; dashboard pokazuje je tylko lokalnie, operatorowi.
- **Klucz FRED** jest sekretem: trzymany w `.env` (poza Gitem), nigdy nie zapisywany w warstwie raw ani w logach (`fred_client.py` dodaje go do zapytania wewnętrznie, a `raw.fred_observations.request_params` go nie zawiera).

**Licencje oprogramowania.** Wszystkie komponenty są darmowe do tego zastosowania: Python, PostgreSQL, Streamlit, pandas, Plotly, APScheduler (licencje open source); TimescaleDB w obrazie Community (funkcje kompresji i continuous aggregates na licencji Timescale License – dozwolone do własnego użytku, niedozwolone do oferowania bazy jako usługi); model Qwen3 na licencji Apache 2.0.

**Brak porady inwestycyjnej.** System prowadzi wyłącznie handel symulowany. Dashboard wyświetla zastrzeżenie, że wyniki nie są rekomendacją inwestycyjną. Wyniki backtestu i paper tradingu nie gwarantują przyszłych wyników.

**Dane osobowe.** System nie przetwarza danych osobowych – wyłącznie dane rynkowe i makroekonomiczne.

**Właściciele danych i odpowiedzialność za jakość.** Właścicielem danych rynkowych jest Binance; dane makro FRED pochodzą od instytucji źródłowych (m.in. Federal Reserve, Departament Skarbu USA, Nasdaq, Cboe), a FRED je udostępnia. Za poprawność danych u źródła odpowiadają ich wydawcy; za poprawność pobrania, transformacji i testów jakości w potoku odpowiada autor systemu (operator). Wykryte problemy są widoczne w `meta.dq_results` i w dashboardzie.

**Ryzyka błędnej interpretacji wyników.**
- Wynik backtestu nie jest prognozą – parametry wybrano na tym samym okresie, który testowano, a przyszłe warunki rynkowe mogą być inne.
- Wybór BTC, ETH i SOL jest dokonany z perspektywy czasu (instrumenty, które przetrwały i są dziś płynne) – wyniki mogą być zawyżone przez efekt selekcji.
- Paper trading upraszcza wykonanie zleceń (stały poślizg i prowizja, brak częściowych realizacji), więc wynik na żywo byłby gorszy.
- Uzasadnienia agenta LLM brzmią przekonująco, ale nie są dowodem przyczynowości – wkład agenta należy oceniać po wynikach porównania kont, nie po treści uzasadnień.
- Dane makro są rewidowane; backtest widzi wartości po rewizjach, których w danym dniu nie znano.

**Bezpieczeństwo.**

- dane poufne znajdują się tylko w `.env` (w `.gitignore` i `.dockerignore`),
- baza i dashboard nasłuchują tylko na 127.0.0.1; na serwerze publicznie dostępny jest tylko SSH,
- dashboard łączy się kontem `dashboard_ro` z prawem wyłącznie do odczytu (bez dostępu do warstwy raw); hasło tego konta jest ustawiane jako skrót SCRAM, nie trafia do repozytorium,
- kill switch (obsunięcie 10%) zatrzymuje konto do ręcznego odblokowania.

**Odpowiedzialne użycie AI.** Agent LLM może tylko zmniejszyć ryzyko (odrzucić lub zmniejszyć pozycję), nie może go zwiększyć ani ominąć risk managera. Błąd lub nieprawidłowa odpowiedź modelu oznacza bezpieczne odrzucenie. Każde wywołanie jest zapisane z wersją i skrótem promptu, wejściem i surową odpowiedzią, więc każdą decyzję agenta można odtworzyć i ocenić. Nie należy polegać jedynie na rekomendacji, należy skonfrontować ją ze swoją oceną. 
