"""Dashboard (Streamlit): odpowiedzi na 4 pytania z karty projektu.
Uruchomienie: uv run streamlit run src/algotrading/app/dashboard.py"""

from datetime import datetime, timezone  # bieżący czas

import pandas as pd  # tabele
import plotly.express as px  # wykresy interaktywne
import streamlit as st  # aplikacja webowa

from algotrading.core.app_config import load_app_config  # symbole z konfiguracji
from algotrading.core.db import get_connection  # połączenie z bazą

st.set_page_config(page_title="Algotrading – monitor systemu", layout="wide")  # tytuł karty przeglądarki, pełna szerokość

SYMBOLS = load_app_config().binance.symbols  # symbole z settings.toml


@st.cache_data(ttl=60, show_spinner=False)  # wynik zapamiętany na 60 s - kolejne odświeżenia strony nie obciążają bazy
def query(sql: str, params: tuple = ()) -> pd.DataFrame:  # zapytanie SQL -> tabela pandas
    with get_connection(autocommit=True, readonly=True) as conn:  # konto dashboard_ro - baza sama blokuje każdy zapis  # połączenie tylko do odczytu w praktyce (same SELECT)
        cur = conn.execute(sql, params)  # wykonanie
        columns = [c.name for c in cur.description]  # nazwy kolumn z wyniku
        return pd.DataFrame(cur.fetchall(), columns=columns)  # tabela


def fmt(value: object, spec: str) -> str:  # formatowanie odporne na brak wartości
    return "–" if value is None or pd.isna(value) else format(value, spec)  # brak -> kreska


def side_label(side: object) -> str:  # kierunek liczbowy -> tekst
    return "–" if side is None or pd.isna(side) else {1: "long", -1: "short", 0: "brak pozycji"}.get(int(side), "?")  # mapowanie


def max_drawdown(curve: pd.Series) -> float:  # największy spadek od szczytu
    return float((curve / curve.cummax() - 1).min()) if len(curve) else float("nan")  # brak danych -> NaN


# ---------------------------------------------------------------- panel boczny
with st.sidebar:  # panel boczny
    st.header("Algotrading")  # nagłówek
    st.caption("Monitor systemu dla BTC, ETH, SOL (kontrakty perpetual USDT-M)")  # opis
    if st.button("Odśwież dane"):  # przycisk
        st.cache_data.clear()  # czyści pamięć podręczną - następne zapytania pójdą do bazy
    st.caption(f"Teraz: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. Dane odświeżane co najmniej co 60 s.")  # czas
    st.warning("Paper trading na danych rynkowych – bez realnego kapitału. Wyniki nie są rekomendacją inwestycyjną.")  # zastrzeżenie

tab_market, tab_perf, tab_agent, tab_quality = st.tabs(  # cztery zakładki = cztery pytania
    ["1. Rynek teraz", "2. Wyniki strategii", "3. Agent LLM", "4. Jakość danych"]
)

# ---------------------------------------------------------------- 1. rynek
with tab_market:  # pytanie 1
    st.subheader("W jakim stanie jest teraz rynek?")  # pytanie z karty
    features = query("""
        SELECT DISTINCT ON (symbol) symbol, bucket, close, rsi_14, dist_ema_200, vol_pctile, taker_buy_ratio
        FROM gold.features WHERE timeframe = '1h' ORDER BY symbol, bucket DESC
    """)  # ostatnia pełna świeca 1h każdego symbolu
    regimes = query("""
        SELECT DISTINCT ON (symbol, timeframe) symbol, timeframe, regime
        FROM gold.market_regime ORDER BY symbol, timeframe, bucket DESC
    """)  # ostatni reżim 4h i 1d
    deriv = query("""
        SELECT DISTINCT ON (symbol) symbol, funding_rate, funding_pctile_90d, oi_change_24h
        FROM gold.derivatives_features ORDER BY symbol, bucket DESC
    """)  # ostatnie cechy pochodnych
    signals = query("""
        SELECT DISTINCT ON (symbol) symbol, bar, desired_side
        FROM paper.decisions WHERE account_id = 'baseline' ORDER BY symbol, bar DESC
    """)  # ostatni sygnał strategii

    for col, symbol in zip(st.columns(len(SYMBOLS)), SYMBOLS):  # jedna kolumna na symbol
        with col:  # zawartość kolumny
            f = features[features["symbol"] == symbol]  # cechy symbolu
            if f.empty:  # brak danych
                st.warning(f"{symbol}: brak cech")  # komunikat
                continue  # następny symbol
            f = f.iloc[0]  # jeden wiersz
            st.metric(symbol, f"{fmt(f['close'], ',.2f')} USDT", help=f"Zamknięcie świecy 1h z {f['bucket']:%Y-%m-%d %H:%M} UTC")  # cena
            reg = regimes[regimes["symbol"] == symbol].set_index("timeframe")["regime"]  # reżimy symbolu
            sig = signals[signals["symbol"] == symbol]  # sygnał symbolu
            d = deriv[deriv["symbol"] == symbol]  # pochodne symbolu
            d = d.iloc[0] if not d.empty else {}  # wiersz albo pusty słownik
            st.markdown(  # zestawienie w punktach
                f"- **Reżim 1d / 4h:** {reg.get('1d', '–')} / {reg.get('4h', '–')}\n"
                f"- **Sygnał strategii:** {side_label(sig.iloc[0]['desired_side']) if not sig.empty else '–'}\n"
                f"- **RSI 14 (1h):** {fmt(f['rsi_14'], '.1f')}\n"
                f"- **Odległość od EMA 200:** {fmt(f['dist_ema_200'], '+.2%')}\n"
                f"- **Percentyl zmienności (90 dni):** {fmt(f['vol_pctile'], '.2f')}\n"
                f"- **Funding:** {fmt(d.get('funding_rate'), '.4%')} (percentyl 90 dni: {fmt(d.get('funding_pctile_90d'), '.2f')})\n"
                f"- **Zmiana OI 24h:** {fmt(d.get('oi_change_24h'), '+.2%')}"
            )

    st.divider()  # linia oddzielająca
    c1, c2 = st.columns([1, 3])  # kontrolki | miejsce
    chart_symbol = c1.selectbox("Symbol na wykresie", SYMBOLS, key="market_symbol")  # wybór symbolu
    days = c1.slider("Liczba dni", 3, 90, 14, key="market_days")  # zakres
    chart = query("""
        SELECT bucket, close, ema_20, ema_50, ema_200 FROM gold.features
        WHERE timeframe = '1h' AND symbol = %s AND bucket > now() - %s::interval ORDER BY bucket
    """, (chart_symbol, f"{days} days"))  # świece 1h z średnimi
    fig = px.line(chart, x="bucket", y=["close", "ema_20", "ema_50", "ema_200"],
                  labels={"bucket": "czas (UTC)", "value": "cena (USDT)", "variable": "seria"},
                  title=f"{chart_symbol}: cena zamknięcia 1h i średnie wykładnicze")  # wykres liniowy
    st.plotly_chart(fig)  # wyświetlenie

# ---------------------------------------------------------------- 2. wyniki
with tab_perf:  # pytanie 2
    st.subheader("Jak strategia radzi sobie na żywo i w backteście?")  # pytanie z karty
    equity = query("""
        SELECT DISTINCT ON (account_id, date_trunc('hour', ts)) account_id, date_trunc('hour', ts) AS hour, equity
        FROM paper.equity ORDER BY account_id, date_trunc('hour', ts), ts DESC
    """)  # kapitał: ostatni pomiar z każdej godziny (zamiast punktu co minutę)
    accounts = query("SELECT account_id, initial_capital, halted, halt_reason FROM paper.accounts ORDER BY account_id")  # konta
    stats = query("""
        SELECT account_id, count(*) AS trades, avg((net_pnl > 0)::int)::float8 AS win_rate,
               sum(net_pnl) AS net_pnl, sum(fees) AS fees, sum(funding) AS funding
        FROM paper.positions WHERE status = 'closed' GROUP BY account_id
    """)  # statystyki zamkniętych transakcji

    if equity.empty:  # brak danych
        st.info("Paper trading nie zapisał jeszcze kapitału.")  # komunikat
    else:  # są dane
        common_start = equity.groupby("account_id")["hour"].min().max()  # konta powstały w różnych momentach - porównujemy od wspólnego startu
        compare = equity[equity["hour"] >= common_start]  # wspólny okres
        rows = []  # wiersze tabeli podsumowania
        for acc in accounts.itertuples():  # każde konto
            curve = compare[compare["account_id"] == acc.account_id]["equity"]  # krzywa kapitału konta
            s = stats[stats["account_id"] == acc.account_id]  # statystyki konta
            s = s.iloc[0] if not s.empty else {}  # wiersz albo pusty słownik
            rows.append({  # podsumowanie konta
                "konto": acc.account_id,
                "kapitał (USDT)": float(curve.iloc[-1]) if len(curve) else acc.initial_capital,
                "zmiana od wspólnego startu": float(curve.iloc[-1] / curve.iloc[0] - 1) if len(curve) else 0.0,
                "maks. obsunięcie": max_drawdown(curve),
                "transakcje": int(s.get("trades", 0) or 0),
                "trafność": s.get("win_rate"),
                "prowizje (USDT)": s.get("fees"),
                "funding (USDT)": s.get("funding"),
                "zatrzymane (kill switch)": bool(acc.halted),
            })
        st.dataframe(pd.DataFrame(rows), hide_index=True, column_config={  # tabela z formatowaniem
            "kapitał (USDT)": st.column_config.NumberColumn(format="%.2f"),
            "zmiana od wspólnego startu": st.column_config.NumberColumn(format="percent"),
            "maks. obsunięcie": st.column_config.NumberColumn(format="percent"),
            "trafność": st.column_config.NumberColumn(format="percent"),
            "prowizje (USDT)": st.column_config.NumberColumn(format="%.2f"),
            "funding (USDT)": st.column_config.NumberColumn(format="%.2f"),
        })
        st.caption(f"Porównanie kont od wspólnego startu: {common_start:%Y-%m-%d %H:%M} UTC.")  # wyjaśnienie okresu
        fig = px.line(compare, x="hour", y="equity", color="account_id",
                      labels={"hour": "czas (UTC)", "equity": "kapitał (USDT)", "account_id": "konto"},
                      title="Paper trading: kapitał kont baseline i agent")  # krzywe kapitału
        st.plotly_chart(fig)  # wyświetlenie

    open_pos = query("""
        SELECT account_id, symbol, CASE side WHEN 1 THEN 'long' ELSE 'short' END AS side, qty,
               entry_time, entry_price, stop_price, take_price, funding
        FROM paper.positions WHERE status = 'open' ORDER BY entry_time DESC
    """)  # otwarte pozycje
    st.markdown("**Otwarte pozycje**")  # nagłówek
    if open_pos.empty:  # brak pozycji
        st.caption("Brak otwartych pozycji.")  # informacja
    else:  # są pozycje
        st.dataframe(open_pos, hide_index=True)  # tabela

    closed = query("""
        SELECT account_id, symbol, CASE side WHEN 1 THEN 'long' ELSE 'short' END AS side,
               entry_time, exit_time, exit_reason, round(net_pnl::numeric, 2)::float8 AS net_pnl
        FROM paper.positions WHERE status = 'closed' ORDER BY exit_time DESC LIMIT 20
    """)  # ostatnie zamknięte

    st.markdown("**Ostatnie zamknięte transakcje**")  # nagłówek
    if closed.empty:  # brak transakcji
        st.caption("Brak zamkniętych transakcji.")  # informacja
    else:  # są transakcje
        st.dataframe(closed, hide_index=True)  # tabela

    st.divider()  # linia
    st.markdown("**Ostatni backtest (strategia vs buy & hold)**")  # nagłówek
    bt = query("""
        SELECT symbol, metrics, period_start, period_end FROM backtest.runs
        WHERE run_id = (SELECT run_id FROM backtest.runs ORDER BY created_at DESC LIMIT 1) ORDER BY symbol
    """)  # wyniki ostatniego uruchomienia backtestu
    if bt.empty:  # brak backtestu
        st.caption("Brak wyników backtestu.")  # informacja
    else:  # są wyniki
        bt_rows = []  # wiersze tabeli
        for row in bt.itertuples():  # każdy symbol + portfel
            m, bh = row.metrics, row.metrics.get("benchmark_buy_and_hold", {})  # metryki strategii i benchmarku
            bt_rows.append({
                "symbol": row.symbol, "zwrot": m.get("total_return"), "zwrot B&H": bh.get("total_return"),
                "Sharpe": m.get("sharpe"), "Sharpe B&H": bh.get("sharpe"),
                "maks. obsunięcie": m.get("max_drawdown"), "maks. obsunięcie B&H": bh.get("max_drawdown"),
                "transakcje": m.get("trades"), "prowizje (USDT)": m.get("total_fees"),
            })
        st.dataframe(pd.DataFrame(bt_rows), hide_index=True, column_config={  # tabela z formatowaniem
            c: st.column_config.NumberColumn(format="percent")
            for c in ["zwrot", "zwrot B&H", "maks. obsunięcie", "maks. obsunięcie B&H"]
        })
        st.caption(f"Okres: {bt['period_start'].min():%Y-%m-%d} – {bt['period_end'].max():%Y-%m-%d}. "
                   "Wynik historyczny nie gwarantuje przyszłych wyników.")  # okres i zastrzeżenie

# ---------------------------------------------------------------- 3. agent
with tab_agent:  # pytanie 3
    st.subheader("Czy agent LLM wnosi wartość?")  # pytanie z karty
    calls = query("""
        SELECT c.call_id, c.called_at, c.symbol, CASE c.proposed_side WHEN 1 THEN 'long' ELSE 'short' END AS side,
               coalesce(c.decision->>'decision', 'błąd') AS decision,
               (c.decision->>'size_factor')::float8 AS size_factor, (c.decision->>'confidence')::float8 AS confidence,
               c.decision->>'reasoning' AS reasoning, c.latency_ms, c.error,
               b.net_pnl AS baseline_pnl, b.status AS baseline_status
        FROM agents.calls AS c
        LEFT JOIN LATERAL (
            SELECT net_pnl, status FROM paper.positions AS p
            WHERE p.account_id = 'baseline' AND p.symbol = c.symbol AND p.side = c.proposed_side
              AND p.entry_time >= c.bar + interval '1 hour' AND p.entry_time < c.bar + interval '2 hours'
            ORDER BY p.entry_time LIMIT 1
        ) AS b ON true
        ORDER BY c.called_at DESC
    """)  # wywołania agenta + ta sama transakcja konta baseline (wejście w godzinie po świecy decyzji)

    if calls.empty:  # brak wywołań
        st.info("Agent nie był jeszcze wywołany. Wywołanie następuje, gdy strategia proponuje wejście, "
                "a risk manager dopuszcza transakcję.")  # wyjaśnienie
    else:  # są wywołania
        rejected = calls[(calls["decision"] == "reject") & (calls["baseline_status"] == "closed")]  # odrzucone z rozstrzygniętym odpowiednikiem
        c1, c2, c3, c4 = st.columns(4)  # cztery wskaźniki
        c1.metric("Wywołania", len(calls))  # liczba wywołań
        c2.metric("Błędy agenta", int((calls["decision"] == "błąd").sum()))  # awarie (= bezpieczne odrzucenia)
        c3.metric("Średni czas odpowiedzi", f"{calls['latency_ms'].mean() / 1000:.1f} s" if calls["latency_ms"].notna().any() else "–")  # opóźnienie
        c4.metric("Trafne odrzucenia", f"{(rejected['baseline_pnl'] < 0).mean():.0%}" if len(rejected) else "–",
                  help="Odsetek sygnałów odrzuconych przez agenta, na których konto baseline straciło. "
                       f"Podstawa: {len(rejected)} rozstrzygniętych transakcji.")  # trafność filtra
        fig = px.histogram(calls, x="decision", color="symbol", barmode="group",
                           labels={"decision": "decyzja agenta", "count": "liczba"}, title="Decyzje agenta")  # rozkład decyzji
        st.plotly_chart(fig)  # wyświetlenie
        st.dataframe(calls.drop(columns=["call_id"]), hide_index=True, column_config={  # pełna lista z uzasadnieniami
            "baseline_pnl": st.column_config.NumberColumn("wynik baseline (USDT)", format="%.2f"),
            "reasoning": st.column_config.TextColumn("uzasadnienie", width="large"),
        })
        st.caption("Dopasowanie do konta baseline: ten sam symbol i kierunek, wejście w ciągu godziny po świecy decyzji. "
                   "Mała liczba decyzji – wnioski o wartości agenta wymagają miesięcy obserwacji.")  # metoda i ograniczenie

# ---------------------------------------------------------------- 4. jakość
with tab_quality:  # pytanie 4
    st.subheader("Czy dane, na których system podejmuje decyzje, są aktualne i wiarygodne?")  # pytanie z karty
    fresh = query("""
        SELECT 'świece 1m' AS stream, s.symbol AS item, k.data_until, interval '5 minutes' AS max_age
        FROM unnest(%s::text[]) AS s(symbol)
        CROSS JOIN LATERAL (
            SELECT open_time + interval '1 minute' AS data_until FROM silver.klines
            WHERE symbol = s.symbol AND interval = '1m' ORDER BY open_time DESC LIMIT 1
        ) AS k
        UNION ALL
        SELECT 'cechy 1h (gold)', symbol, max(bucket) + interval '1 hour', interval '90 minutes'
        FROM gold.features WHERE timeframe = '1h' GROUP BY symbol
        UNION ALL
        SELECT 'funding', symbol, max(funding_time), interval '9 hours' FROM silver.funding_rates GROUP BY symbol
        UNION ALL
        SELECT 'open interest', symbol, max(ts), interval '30 minutes' FROM silver.open_interest GROUP BY symbol
        UNION ALL
        SELECT 'makro (FRED)', o.series_id, max(o.obs_date)::timestamptz, make_interval(days => ms.max_staleness_days)
        FROM silver.macro_observations AS o JOIN silver.macro_series AS ms USING (series_id)
        GROUP BY o.series_id, ms.max_staleness_days
    """, (SYMBOLS,))  # moment, do którego dane są kompletne, i dopuszczalny wiek - progi jak w testach aktualności
    now = pd.Timestamp.now(tz="UTC")  # teraz
    fresh["wiek"] = now - pd.to_datetime(fresh["data_until"], utc=True)  # wiek danych
    fresh["status"] = fresh.apply(lambda r: "✅ aktualne" if r["wiek"] <= r["max_age"] else "❌ nieaktualne", axis=1)  # ocena

    dq = query("""
        SELECT DISTINCT ON (check_name) check_name, target_table, rule_type, severity, passed,
               failed_rows, checked_rows, checked_at
        FROM meta.dq_results ORDER BY check_name, checked_at DESC
    """)  # ostatni wynik każdego testu
    dq["status"] = dq.apply(lambda r: "✅ zaliczony" if r["passed"] else ("⚠️ ostrzeżenie" if r["severity"] == "warn" else "❌ niezaliczony"), axis=1)  # ocena

    stale = int((fresh["status"] != "✅ aktualne").sum())  # nieaktualne strumienie
    blocking = int(((~dq["passed"]) & (dq["severity"] == "error")).sum())  # niezaliczone testy blokujące
    if stale == 0 and blocking == 0:  # wszystko w porządku
        st.success("Dane aktualne, wszystkie testy blokujące zaliczone – system może podejmować decyzje.")  # komunikat
    else:  # problem
        st.error(f"Problem z danymi: nieaktualne strumienie: {stale}, niezaliczone testy blokujące: {blocking}. "
                 "Risk manager nie dopuści nowych pozycji na nieaktualnych danych.")  # komunikat

    st.markdown("**Aktualność strumieni danych**")  # nagłówek
    fresh["wiek"] = fresh["wiek"].apply(lambda t: str(t).split(".")[0])  # czytelny zapis wieku (bez ułamków sekund)
    st.dataframe(fresh[["status", "stream", "item", "data_until", "wiek"]], hide_index=True)  # tabela

    st.markdown("**Ostatnie wyniki testów jakości**")  # nagłówek
    st.dataframe(dq[["status", "check_name", "target_table", "rule_type", "failed_rows", "checked_rows", "checked_at"]], hide_index=True)  # tabela

    runs = query("""
        SELECT job_name, count(*) FILTER (WHERE status = 'success') AS ok, count(*) FILTER (WHERE status = 'failed') AS failed,
               round(avg(extract(epoch FROM finished_at - started_at))::numeric, 2)::float8 AS avg_seconds, max(started_at) AS last_run
        FROM meta.pipeline_runs WHERE started_at > now() - interval '24 hours'
        GROUP BY job_name ORDER BY job_name
    """)  # zadania potoku z ostatniej doby
    st.markdown("**Zadania potoku – ostatnie 24 godziny**")  # nagłówek
    st.dataframe(runs, hide_index=True)  # tabela

    errors = query("""
        SELECT started_at, job_name, left(error_message, 200) AS error_message
        FROM meta.pipeline_runs WHERE status = 'failed' ORDER BY started_at DESC LIMIT 10
    """)  # ostatnie błędy
    st.markdown("**Ostatnie błędy**")  # nagłówek
    if errors.empty:  # brak błędów
        st.caption("Brak błędów.")  # informacja
    else:  # są błędy
        st.dataframe(errors, hide_index=True)  # tabela