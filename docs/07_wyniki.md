# 7. Wyniki działania systemu

Okres obserwacji: **8.12.2026 12:00 UTC – 19.12.2026 12:24 UTC** (ok. 11 dni pracy ciągłej na serwerze AWS EC2, patrz [03_architektura.md](03_architektura.md)). Wszystkie liczby pochodzą z bazy produkcyjnej; zapytania SQL, które je odtwarzają, są na końcu dokumentu.

Wyniki odpowiadają na cztery pytania z karty projektu: czy dane są dostarczane niezawodnie i w dobrej jakości (7.1), jak strategia radzi sobie historycznie (7.2) i na żywo (7.3) oraz jaki jest wkład agenta LLM (7.4).

## 7.1 Niezawodność potoku i jakość danych

| Łańcuch | Harmonogram | Uruchomienia | Udane | Nieudane |
|---|---|---|---|---|
| Świece 1m (`backfill_klines` → … → `paper_trader`) | co minutę | 15 762 | 15 760 | 2 |
| Funding i open interest | co 5 min | 3 177 | 3 176 | 1 |
| Makro (FRED) | co godzinę | 266 | 265 | 1 |
| Pełny przegląd jakości świec | raz na dobę | 11 | 11 | 0 |

- **Pobieranie, transformacje, cechy i paper trading: 100% udanych uruchomień.** Nie wystąpił ani jeden błąd API, sieci czy bazy.
- **Wszystkie 4 nieudane uruchomienia to testy jakości, które zablokowały łańcuch** – i wszystkie wystąpiły w pierwszych 25 minutach po pierwszym starcie (8.12, 11:44–12:06 UTC), gdy baza była pusta lub nadrabiała historię. Był to test świeżości (`klines_freshness`, `funding_freshness`, `oi_freshness`, `macro_freshness`), który słusznie zatrzymał budowę cech na nieaktualnych danych. **Po zakończeniu rozruchu przez 11 dni nie było żadnego nieudanego uruchomienia.**
- Pierwsze uruchomienie pobrało ok. **4,6 mln świec 1m** (BTC, ETH, SOL od 2024-01-01) w ok. 3 minuty; wszystkie 7 testów jakości świec przeszło na pełnej historii.
- Test ostrzegawczy `macro_jump` zgłosił 24 skoki indeksu VIX (np. sierpień 2024) – to rzeczywiste skoki zmienności rynku, a nie błędy danych, dlatego test ma poziom `warn`, a nie `error`.
- **Koszt wolnego agenta:** od startu minęło ok. 15 860 minut, a łańcuch świec uruchomił się 15 762 razy – ok. 100 cykli zostało pominiętych, bo poprzedni cykl jeszcze trwał (głównie podczas kilkuminutowych odpowiedzi agenta). Dane nie przepadły – kolejny cykl nadrabiał świece od watermarku.

## 7.2 Backtest strategii bazowej

Strategia `ema_trend_regime`, okres 2024-08-01 – 2026-12-08, prowizja 0,05%, poślizg 2 bp, funding, ryzyko 1% kapitału na transakcję, bez dźwigni.

| Symbol | Zwrot strategii | Zwrot buy & hold | Maks. obsunięcie strategii | Maks. obsunięcie B&H | Transakcje | Trafność |
|---|---|---|---|---|---|---|
| BTCUSDT | −12,0% | −26,0% | −23,2% | −67,2% | 162 | 32% |
| ETHUSDT | −16,6% | −54,9% | −27,6% | −74,0% | 169 | 31% |
| SOLUSDT | −2,5% | −64,9% | −17,3% | −81,2% | 171 | 34% |
| **Portfel** | **−10,4%** (CAGR −4,5%) | – | **−17,9%** | – | 502 | – |

- **Strategia nie jest opłacalna po kosztach**: Sharpe portfela −0,57.
- **Wyraźnie ogranicza za to straty w okresie spadków**: obsunięcia 3–5 razy mniejsze niż przy samym trzymaniu, bo filtr reżimu nie dopuszcza długich pozycji w trendzie spadkowym.
- **Przyczyna wyniku jest mierzalna:** przy stosunku zysku do ryzyka 2:1 próg opłacalności przed kosztami to ~33% trafności. Strategia osiąga 31–34%, więc koszty ponad 500 transakcji przechylają wynik na minus.
- Cały okres testu to rynek spadkowy – wynik opisuje zachowanie strategii w bessie, nie w każdych warunkach rynkowych.

## 7.3 Paper trading na żywo

Dwa konta z kapitałem 10 000 USDT, te same sygnały strategii i ten sam risk manager; konto `agent` dodatkowo przepuszcza każdą propozycję wejścia przez agenta LLM.

| Konto | Kapitał końcowy | Zmiana | Obsunięcie od szczytu | Transakcje | Zyskowne | Stop / take / sygnał | Wynik netto | Prowizje | Funding |
|---|---|---|---|---|---|---|---|---|---|
| `baseline` | 9 852,98 | **−1,47%** | 3,31% | 9 | 2 (22%) | 5 / 2 / 2 | −147,02 | 37,45 | +1,61 |
| `agent` | 9 964,92 | **−0,35%** | 3,13% | 9 | 3 (33%) | 5 / 3 / 1 | −35,08 | 39,58 | +1,38 |

- Wszystkie 18 transakcji to **short** – w całym okresie reżim dzienny wszystkich trzech par był spadkowy, więc strategia nie proponowała pozycji długich.
- Stop-lossy ograniczały stratę do ok. 1% kapitału (−104 do −107 USDT), take-profity dawały ok. 2% (+140 do +192 USDT) – zgodnie z konfiguracją 2×ATR / 4×ATR.
- Prowizje (37–40 USDT na konto) są tego samego rzędu co cały wynik – ten sam mechanizm, który przesądza o wyniku backtestu.
- Kill switch nie zadziałał na żadnym koncie; dzienny limit straty nie został przekroczony.

## 7.4 Wkład agenta LLM

### Decyzje i działanie techniczne

| Miara | Wartość |
|---|---|
| Wywołania agenta | 27 |
| Zatwierdzenia (`approve`) | 9 |
| Zmniejszenia (`reduce`) | 0 |
| Odrzucenia (`reject`) | 17 |
| Błędy (bezpieczne odrzucenie) | 1 – przekroczenie limitu czasu (14.12, 16:01 UTC, ETHUSDT) |
| Średni czas odpowiedzi | 230 s |
| Maksymalny czas odpowiedzi | 295 s (limit: 300 s) |
| Średnia deklarowana pewność | 0,93 |

- **Agent działa jak filtr zero-jedynkowy**: odrzuca prawie 2 na 3 propozycje i ani razu nie zmniejszył pozycji.
- **Pewność jest źle skalibrowana**: średnio 0,93, także przy odrzuceniach opartych na błędnych porównaniach liczb (patrz [06_ograniczenia.md](06_ograniczenia.md) – np. „6.49 < 1.5%”).
- **Czas odpowiedzi zbliżył się do limitu**: najdłuższa udana odpowiedź trwała 295 s, a jedno wywołanie przekroczyło limit i zgodnie z projektem zakończyło się bezpiecznym odrzuceniem.

### Skąd różnica między kontami

Różnica wyników (+111,94 USDT na korzyść konta `agent`) rozkłada się na pojedyncze transakcje:

| Transakcja | `baseline` | `agent` | Różnica | Przebieg |
|---|---|---|---|---|
| ETH short 8.12 | −105,46 | −105,85 | −0,39 | agent wszedł godzinę później; oba konta na stopie |
| ETH short 11.12 | −11,84 | −105,90 | **−94,06** | agent po 6 odrzuceniach wszedł 6 h później i niżej; trafił w stop, a `baseline` zdążył wyjść na sygnale z małą stratą |
| ETH short 14.12 | −71,33 | +139,71 | **+211,04** | agent odrzucił wejście o 13:00, a o 16:01 przekroczył limit czasu (bezpieczne odrzucenie); `baseline` wszedł o 13:00 i po 2 h trafił w stop. Agent wszedł o 21:00 i zamknął pozycję na take-profit |
| BTC short 14.12 | +191,93 | +189,69 | −2,24 | agent wszedł 3 h później |
| BTC i SOL short 18.12 | −212,22 | −214,62 | −2,40 | identyczne wejścia, minimalnie inny koszt |
| pozostałe 3 transakcje | – | – | 0 | identyczne |
| **Razem** | **−147,02** | **−35,08** | **+111,94** | |

**Wnioski:**

1. **Cała przewaga agenta pochodzi z jednej transakcji** (ETH 14.12, +211 USDT). W pozostałych przypadkach odrzucenia i opóźnione wejścia agenta łącznie kosztowały ok. 99 USDT.
2. **Ta jedna transakcja nie jest w pełni zasługą oceny modelu**: o 13:00 agent odrzucił wejście świadomie, ale kolejne odrzucenie (16:01) wynikało z przekroczenia limitu czasu, czyli z awarii technicznej obsłużonej bezpiecznie.
3. **Odrzucenie zmienia też działanie risk managera**: `baseline` po stopie o 15:17 nie wszedł ponownie o 21:00 (blokada ponownego wejścia), a konto `agent`, które nie miało wcześniej pozycji, mogło wejść.
4. **Próba jest za mała na wniosek statystyczny**: 9 transakcji na konto, z wynikiem zależnym od pojedynczego zdarzenia. Na tej próbie konto z agentem wypadło lepiej, ale nie można stwierdzić, że agent poprawia strategię. Przewaga konta zmieniała zresztą znak w trakcie obserwacji (11.12: `baseline` +0,90% wobec `agent` +0,45%; 15.12: `agent` +1,80% wobec `baseline` +0,65%).

## 7.5 Podsumowanie

| Pytanie z karty projektu | Odpowiedź |
|---|---|
| Czy dane są dostarczane niezawodnie i w dobrej jakości? | **Tak.** 11 dni pracy ciągłej, 100% udanych pobrań i transformacji, testy jakości blokowały łańcuch wyłącznie w czasie rozruchu, zgodnie z projektem. |
| Jak strategia radzi sobie w backteście? | Nie zarabia po kosztach (−10,4%), ale ogranicza obsunięcia 3–5 razy względem buy & hold w okresie spadków. |
| Jak strategia radzi sobie na żywo? | Zachowuje się zgodnie z backtestem: trafność 22–33% wokół progu opłacalności, koszty tego samego rzędu co wynik. |
| Czy agent LLM poprawia decyzje? | **Brak rozstrzygnięcia.** Konto z agentem wypadło lepiej (−0,35% wobec −1,47%), ale wynika to z jednej transakcji, częściowo spowodowanej przekroczeniem limitu czasu. Agent popełnia błędy w porównaniach liczbowych i deklaruje zawyżoną pewność. |

Kierunki zmian wynikające z tych obserwacji opisuje [06_ograniczenia.md](06_ograniczenia.md) (m.in. przeniesienie progów liczbowych z promptu do kodu – wariant v2 agenta).

## Zapytania odtwarzające wyniki

Uruchamiane na serwerze: `docker compose --profile server exec -T db psql -U algotrading -d algotrading -c "<zapytanie>"` (z katalogu `docker/`).

```sql
-- 7.1 Niezawodność zadań
SELECT job_name, count(*) AS uruchomienia,
       count(*) FILTER (WHERE status = 'success') AS ok,
       count(*) FILTER (WHERE status = 'failed')  AS bledy
FROM meta.pipeline_runs GROUP BY job_name ORDER BY job_name;

-- 7.1 Szczegóły nieudanych uruchomień
SELECT job_name, started_at, error_message
FROM meta.pipeline_runs WHERE status = 'failed' ORDER BY started_at;

-- 7.3 Kapitał kont
SELECT DISTINCT ON (e.account_id) e.account_id, e.equity,
       (e.equity / a.initial_capital - 1) * 100 AS zmiana_proc,
       (1 - e.equity / a.peak_equity) * 100     AS obsuniecie_proc
FROM paper.equity e JOIN paper.accounts a USING (account_id)
ORDER BY e.account_id, e.ts DESC;

-- 7.3 Statystyki transakcji
SELECT account_id, count(*) AS transakcje,
       count(*) FILTER (WHERE net_pnl > 0) AS zyskowne,
       sum(net_pnl) AS wynik_netto, sum(fees) AS prowizje, sum(funding) AS funding
FROM paper.positions WHERE status = 'closed' GROUP BY account_id;

-- 7.4 Pełna lista transakcji obu kont
SELECT account_id, symbol, side, entry_time, entry_price, exit_time, exit_price, exit_reason, net_pnl
FROM paper.positions ORDER BY symbol, entry_time, account_id;

-- 7.4 Decyzje agenta
SELECT count(*) AS wywolania,
       count(*) FILTER (WHERE error IS NOT NULL) AS bledy,
       count(*) FILTER (WHERE decision->>'decision' = 'approve') AS approve,
       count(*) FILTER (WHERE decision->>'decision' = 'reduce')  AS reduce,
       count(*) FILTER (WHERE decision->>'decision' = 'reject')  AS reject,
       avg(latency_ms) / 1000.0 AS sr_czas_s, max(latency_ms) / 1000.0 AS max_czas_s,
       avg((decision->>'confidence')::numeric) AS sr_pewnosc
FROM agents.calls;
```

Backtest odtwarza polecenie `python -m algotrading.backtest.run_backtest` (wynik zapisywany w schemacie `backtest`).
