# 1. Kontekst projektu

## Problem

Rynek kontraktów perpetual na kryptowaluty działa 24/7, a decyzje handlowe opierają się na wielu strumieniach danych o różnej częstotliwości i wiarygodności: świecach minutowych, stawkach fundingu, open interest i danych makroekonomicznych publikowanych z opóźnieniem. Ręczne śledzenie tych danych jest niemożliwe, a system automatyczny jest wart tyle, ile dane, na których działa: luka w świecach, nieaktualny funding albo użycie danych makro „z przyszłości” najczęściej prowadzą do błędnych decyzji, których nie widać w wynikach aż do poniesienia strat.

Celem projektu jest zbudowanie **potoku danych zasilającego system algotradingowy** dla trzech instrumentów (BTCUSDT, ETHUSDT, SOLUSDT, kontrakty perpetual USDT-M na Binance Futures). Potok automatycznie pobiera dane, przechowuje je warstwowo (raw → silver → gold), weryfikuje ich jakość, liczy cechy i reżim rynku, a na tej podstawie:

- strategia regułowa proponuje pozycje (long/short, bez dźwigni),
- risk manager odrzuca propozycje łamiące twarde limity ryzyka,
- agent LLM (lokalny model uruchamiany przez Ollamę) filtruje zatwierdzone propozycje,
- paper trading symuluje handel na żywo na dwóch kontach (z agentem i bez),
- dashboard odpowiada na wybrane pytania potencjalnych odbiorców.

System działa wyłącznie w trybie **paper tradingu** – nie składa zleceń na giełdzie i nie używa kluczy API giełdy.

## Odbiorcy

**Operator systemu** – trader-analityk, który potrzebuje wiedzieć, w jakim stanie jest rynek, czy system działa poprawnie i czy można ufać jego decyzjom.
**Osoba oceniająca strategię** – analityk, który potrzebuje porównać wyniki strategii z benchmarkiem i ocenić, czy warstwa agenta LLM wnosi wartość.

## Decyzje i procesy, które wspiera system

- **Codzienny nadzór nad systemem (operator):** czy dane są aktualne i poprawne, czy decyzjom systemu można ufać, czy trzeba interweniować (np. odblokować kill switch, naprawić źródło danych).
- **Decyzja o dalszym rozwoju strategii (osoba oceniająca):** czy strategia bazowa po kosztach ma sens, czy warstwa agenta LLM poprawia wyniki na tyle, by ją utrzymywać, i czy system jest gotowy na kolejny etap (np. realny kapitał lub inne instrumenty).
- **Proces paper tradingu:** automatyczne decyzje co godzinę na dwóch kontach, z zapisem danych wejściowych każdej decyzji do późniejszej oceny.

## Pytania, na które odpowiada system

Każde pytanie odpowiada jednej zakładce dashboardu, czyli:

1. **W jakim stanie jest teraz rynek?** - ostatnia zamknięta świeca 1h, RSI, odległość od EMA 200, percentyl zmienności, presja kupujących, reżim 4h i 1d, funding i open interest dla każdego symbolu.
2. **Jak strategia radzi sobie na żywo i w backteście?** – kapitał kont paper tradingu od wspólnego startu, pozycje otwarte i zamknięte, wynik ostatniego backtestu na tle strategii kup-i-trzymaj.
3. **Czy agent LLM wnosi wartość?** – decyzje agenta (approve / reduce / reject) zestawione z tym, co stało się z tą samą transakcją na koncie bez agenta.
4. **Czy dane, na których system podejmuje decyzje, są aktualne i wiarygodne?** – świeżość każdego strumienia, ostatni wynik każdego testu jakości, statystyki uruchomień zadań z 24 h i ostatnie błędy.

## Zakres

| W zakresie | Poza zakresem |
|---|---|
| Binance Futures USDT-M: świece 1m, funding, open interest (5m) | Realne zlecenia na giełdzie, klucze API giełdy |
| FRED: 7 dziennych/miesięcznych serii makro | Dźwignia (wszystkie pozycje 1x) |
| BTC, ETH, SOL | Inne giełdy, akcje, forex |
| Horyzont intraday (sygnały 1h, reżim 4h/1d) | Strategie wysokiej częstotliwości, arbitraż |
| Paper trading dwóch kont, backtest | Rekomendacje inwestycyjne dla osób trzecich |
