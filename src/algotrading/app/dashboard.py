"""Dashboard (Streamlit): odpowiedzi na 4 pytania z karty projektu.
Uruchomienie: uv run streamlit run src/algotrading/app/dashboard.py"""

from datetime import datetime, timezone

import pandas as pd
import plotly.express as px
import streamlit as st

from algotrading.core.app_config import load_app_config
from algotrading.core.db import get_connection

st.set_page_config(page_title="Algotrading – monitor systemu", layout="wide")

SYMBOLS = load_app_config().binance.symbols


@st.cache_data(ttl=60, show_spinner=False)
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    with get_connection(autocommit=True, readonly=True) as conn:
        cur = conn.execute(sql, params)
        columns = [c.name for c in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=columns)


def fmt(value: object, spec: str) -> str:
    return "–" if value is None or pd.isna(value) else format(value, spec)


def side_label(side: object) -> str:
    return "–" if side is None or pd.isna(side) else {1: "long", -1: "short", 0: "brak pozycji"}.get(int(side), "?")


def max_drawdown(curve: pd.Series) -> float:
    return float((curve / curve.cummax() - 1).min()) if len(curve) else float("nan")


with st.sidebar:
    st.header("Algotrading")
    st.caption("Monitor systemu dla BTC, ETH, SOL (kontrakty perpetual USDT-M)")
    if st.button("Odśwież dane"):
        st.cache_data.clear()
    st.caption(f"Teraz: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. Dane odświeżane co najmniej co 60 s.")
    st.warning("Paper trading na danych rynkowych – bez realnego kapitału. Wyniki nie są rekomendacją inwestycyjną.")

tab_market, tab_perf, tab_agent, tab_quality = st.tabs(
    ["1. Rynek teraz", "2. Wyniki strategii", "3. Agent LLM", "4. Jakość danych"]
)

with tab_market:
    st.subheader("W jakim stanie jest teraz rynek?")
    features = query("""
        SELECT DISTINCT ON (symbol) symbol, bucket, close, rsi_14, dist_ema_200, vol_pctile, taker_buy_ratio
        FROM gold.features WHERE timeframe = '1h' ORDER BY symbol, bucket DESC
    """)
    regimes = query("""
        SELECT DISTINCT ON (symbol, timeframe) symbol, timeframe, regime
        FROM gold.market_regime ORDER BY symbol, timeframe, bucket DESC
    """)
    deriv = query("""
        SELECT DISTINCT ON (symbol) symbol, funding_rate, funding_pctile_90d, oi_change_24h
        FROM gold.derivatives_features ORDER BY symbol, bucket DESC
    """)
    signals = query("""
        SELECT DISTINCT ON (symbol) symbol, bar, desired_side
        FROM paper.decisions WHERE account_id = 'baseline' ORDER BY symbol, bar DESC
    """)

    for col, symbol in zip(st.columns(len(SYMBOLS)), SYMBOLS):
        with col:
            f = features[features["symbol"] == symbol]
            if f.empty:
                st.warning(f"{symbol}: brak cech")
                continue
            f = f.iloc[0]
            st.metric(symbol, f"{fmt(f['close'], ',.2f')} USDT", help=f"Zamknięcie świecy 1h z {f['bucket']:%Y-%m-%d %H:%M} UTC")
            reg = regimes[regimes["symbol"] == symbol].set_index("timeframe")["regime"]
            sig = signals[signals["symbol"] == symbol]
            d = deriv[deriv["symbol"] == symbol]
            d = d.iloc[0] if not d.empty else {}
            st.markdown(
                f"- **Reżim 1d / 4h:** {reg.get('1d', '–')} / {reg.get('4h', '–')}\n"
                f"- **Sygnał strategii:** {side_label(sig.iloc[0]['desired_side']) if not sig.empty else '–'}\n"
                f"- **RSI 14 (1h):** {fmt(f['rsi_14'], '.1f')}\n"
                f"- **Odległość od EMA 200:** {fmt(f['dist_ema_200'], '+.2%')}\n"
                f"- **Percentyl zmienności (90 dni):** {fmt(f['vol_pctile'], '.2f')}\n"
                f"- **Funding:** {fmt(d.get('funding_rate'), '.4%')} (percentyl 90 dni: {fmt(d.get('funding_pctile_90d'), '.2f')})\n"
                f"- **Zmiana OI 24h:** {fmt(d.get('oi_change_24h'), '+.2%')}"
            )

    st.divider()
    c1, c2 = st.columns([1, 3])
    chart_symbol = c1.selectbox("Symbol na wykresie", SYMBOLS, key="market_symbol")
    days = c1.slider("Liczba dni", 3, 90, 14, key="market_days")
    chart = query("""
        SELECT bucket, close, ema_20, ema_50, ema_200 FROM gold.features
        WHERE timeframe = '1h' AND symbol = %s AND bucket > now() - %s::interval ORDER BY bucket
    """, (chart_symbol, f"{days} days"))
    fig = px.line(chart, x="bucket", y=["close", "ema_20", "ema_50", "ema_200"],
                  labels={"bucket": "czas (UTC)", "value": "cena (USDT)", "variable": "seria"},
                  title=f"{chart_symbol}: cena zamknięcia 1h i średnie wykładnicze")
    st.plotly_chart(fig)

with tab_perf:
    st.subheader("Jak strategia radzi sobie na żywo i w backteście?")
    equity = query("""
        SELECT DISTINCT ON (account_id, date_trunc('hour', ts)) account_id, date_trunc('hour', ts) AS hour, equity
        FROM paper.equity ORDER BY account_id, date_trunc('hour', ts), ts DESC
    """)
    accounts = query("SELECT account_id, initial_capital, halted, halt_reason FROM paper.accounts ORDER BY account_id")
    stats = query("""
        SELECT account_id, count(*) AS trades, avg((net_pnl > 0)::int)::float8 AS win_rate,
               sum(net_pnl) AS net_pnl, sum(fees) AS fees, sum(funding) AS funding
        FROM paper.positions WHERE status = 'closed' GROUP BY account_id
    """)

    if equity.empty:
        st.info("Paper trading nie zapisał jeszcze kapitału.")
    else:
        common_start = equity.groupby("account_id")["hour"].min().max()
        compare = equity[equity["hour"] >= common_start]
        rows = []
        for acc in accounts.itertuples():
            curve = compare[compare["account_id"] == acc.account_id]["equity"]
            s = stats[stats["account_id"] == acc.account_id]
            s = s.iloc[0] if not s.empty else {}
            rows.append({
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
        st.dataframe(pd.DataFrame(rows), hide_index=True, column_config={
            "kapitał (USDT)": st.column_config.NumberColumn(format="%.2f"),
            "zmiana od wspólnego startu": st.column_config.NumberColumn(format="percent"),
            "maks. obsunięcie": st.column_config.NumberColumn(format="percent"),
            "trafność": st.column_config.NumberColumn(format="percent"),
            "prowizje (USDT)": st.column_config.NumberColumn(format="%.2f"),
            "funding (USDT)": st.column_config.NumberColumn(format="%.2f"),
        })
        st.caption(f"Porównanie kont od wspólnego startu: {common_start:%Y-%m-%d %H:%M} UTC.")
        fig = px.line(compare, x="hour", y="equity", color="account_id",
                      labels={"hour": "czas (UTC)", "equity": "kapitał (USDT)", "account_id": "konto"},
                      title="Paper trading: kapitał kont baseline i agent")
        st.plotly_chart(fig)

    open_pos = query("""
        SELECT account_id, symbol, CASE side WHEN 1 THEN 'long' ELSE 'short' END AS side, qty,
               entry_time, entry_price, stop_price, take_price, funding
        FROM paper.positions WHERE status = 'open' ORDER BY entry_time DESC
    """)
    st.markdown("**Otwarte pozycje**")
    if open_pos.empty:
        st.caption("Brak otwartych pozycji.")
    else:
        st.dataframe(open_pos, hide_index=True)

    closed = query("""
        SELECT account_id, symbol, CASE side WHEN 1 THEN 'long' ELSE 'short' END AS side,
               entry_time, exit_time, exit_reason, round(net_pnl::numeric, 2)::float8 AS net_pnl
        FROM paper.positions WHERE status = 'closed' ORDER BY exit_time DESC LIMIT 20
    """)

    st.markdown("**Ostatnie zamknięte transakcje**")
    if closed.empty:
        st.caption("Brak zamkniętych transakcji.")
    else:
        st.dataframe(closed, hide_index=True)

    st.divider()
    st.markdown("**Ostatni backtest (strategia vs buy & hold)**")
    bt = query("""
        SELECT symbol, metrics, period_start, period_end FROM backtest.runs
        WHERE run_id = (SELECT run_id FROM backtest.runs ORDER BY created_at DESC LIMIT 1) ORDER BY symbol
    """)
    if bt.empty:
        st.caption("Brak wyników backtestu.")
    else:
        bt_rows = []
        for row in bt.itertuples():
            m, bh = row.metrics, row.metrics.get("benchmark_buy_and_hold", {})
            bt_rows.append({
                "symbol": row.symbol, "zwrot": m.get("total_return"), "zwrot B&H": bh.get("total_return"),
                "Sharpe": m.get("sharpe"), "Sharpe B&H": bh.get("sharpe"),
                "maks. obsunięcie": m.get("max_drawdown"), "maks. obsunięcie B&H": bh.get("max_drawdown"),
                "transakcje": m.get("trades"), "prowizje (USDT)": m.get("total_fees"),
            })
        st.dataframe(pd.DataFrame(bt_rows), hide_index=True, column_config={
            c: st.column_config.NumberColumn(format="percent")
            for c in ["zwrot", "zwrot B&H", "maks. obsunięcie", "maks. obsunięcie B&H"]
        })
        st.caption(f"Okres: {bt['period_start'].min():%Y-%m-%d} – {bt['period_end'].max():%Y-%m-%d}. "
                   "Wynik historyczny nie gwarantuje przyszłych wyników.")

with tab_agent:
    st.subheader("Czy agent LLM wnosi wartość?")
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
    """)

    if calls.empty:
        st.info("Agent nie był jeszcze wywołany. Wywołanie następuje, gdy strategia proponuje wejście, "
                "a risk manager dopuszcza transakcję.")
    else:
        rejected = calls[(calls["decision"] == "reject") & (calls["baseline_status"] == "closed")]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Wywołania", len(calls))
        c2.metric("Błędy agenta", int((calls["decision"] == "błąd").sum()))
        c3.metric("Średni czas odpowiedzi", f"{calls['latency_ms'].mean() / 1000:.1f} s" if calls["latency_ms"].notna().any() else "–")
        c4.metric("Trafne odrzucenia", f"{(rejected['baseline_pnl'] < 0).mean():.0%}" if len(rejected) else "–",
                  help="Odsetek sygnałów odrzuconych przez agenta, na których konto baseline straciło. "
                       f"Podstawa: {len(rejected)} rozstrzygniętych transakcji.")
        fig = px.histogram(calls, x="decision", color="symbol", barmode="group",
                           labels={"decision": "decyzja agenta", "count": "liczba"}, title="Decyzje agenta")
        st.plotly_chart(fig)
        st.dataframe(calls.drop(columns=["call_id"]), hide_index=True, column_config={
            "baseline_pnl": st.column_config.NumberColumn("wynik baseline (USDT)", format="%.2f"),
            "reasoning": st.column_config.TextColumn("uzasadnienie", width="large"),
        })
        st.caption("Dopasowanie do konta baseline: ten sam symbol i kierunek, wejście w ciągu godziny po świecy decyzji. "
                   "Mała liczba decyzji – wnioski o wartości agenta wymagają miesięcy obserwacji.")

with tab_quality:
    st.subheader("Czy dane, na których system podejmuje decyzje, są aktualne i wiarygodne?")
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
    """, (SYMBOLS,))
    now = pd.Timestamp.now(tz="UTC")
    fresh["wiek"] = now - pd.to_datetime(fresh["data_until"], utc=True)
    fresh["status"] = fresh.apply(lambda r: "✅ aktualne" if r["wiek"] <= r["max_age"] else "❌ nieaktualne", axis=1)

    dq = query("""
        SELECT DISTINCT ON (check_name) check_name, target_table, rule_type, severity, passed,
               failed_rows, checked_rows, checked_at
        FROM meta.dq_results ORDER BY check_name, checked_at DESC
    """)
    dq["status"] = dq.apply(lambda r: "✅ zaliczony" if r["passed"] else ("⚠️ ostrzeżenie" if r["severity"] == "warn" else "❌ niezaliczony"), axis=1)

    stale = int((fresh["status"] != "✅ aktualne").sum())
    blocking = int(((~dq["passed"]) & (dq["severity"] == "error")).sum())
    if stale == 0 and blocking == 0:
        st.success("Dane aktualne, wszystkie testy blokujące zaliczone – system może podejmować decyzje.")
    else:
        st.error(f"Problem z danymi: nieaktualne strumienie: {stale}, niezaliczone testy blokujące: {blocking}. "
                 "Risk manager nie dopuści nowych pozycji na nieaktualnych danych.")

    st.markdown("**Aktualność strumieni danych**")
    fresh["wiek"] = fresh["wiek"].apply(lambda t: str(t).split(".")[0])
    st.dataframe(fresh[["status", "stream", "item", "data_until", "wiek"]], hide_index=True)

    st.markdown("**Ostatnie wyniki testów jakości**")
    st.dataframe(dq[["status", "check_name", "target_table", "rule_type", "failed_rows", "checked_rows", "checked_at"]], hide_index=True)

    runs = query("""
        SELECT job_name, count(*) FILTER (WHERE status = 'success') AS ok, count(*) FILTER (WHERE status = 'failed') AS failed,
               round(avg(extract(epoch FROM finished_at - started_at))::numeric, 2)::float8 AS avg_seconds, max(started_at) AS last_run
        FROM meta.pipeline_runs WHERE started_at > now() - interval '24 hours'
        GROUP BY job_name ORDER BY job_name
    """)
    st.markdown("**Zadania potoku – ostatnie 24 godziny**")
    st.dataframe(runs, hide_index=True)

    errors = query("""
        SELECT started_at, job_name, left(error_message, 200) AS error_message
        FROM meta.pipeline_runs WHERE status = 'failed' ORDER BY started_at DESC LIMIT 10
    """)
    st.markdown("**Ostatnie błędy**")
    if errors.empty:
        st.caption("Brak błędów.")
    else:
        st.dataframe(errors, hide_index=True)
