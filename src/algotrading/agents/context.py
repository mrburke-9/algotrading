"""Kontekst dla agenta: wyłącznie dane dostępne w chwili decyzji, zaokrąglone i uporządkowane."""

import math  # wykrywanie NaN
from datetime import datetime  # czas decyzji
from typing import Any  # wartości kontekstu

import psycopg  # typ połączenia (do adnotacji)
from psycopg.rows import dict_row  # wiersze jako słowniki


def r(value: object, digits: int = 4) -> float | None:  # zaokrąglenie odporne na NULL i NaN
    if value is None:  # brak wartości w bazie
        return None  # zostaje brak
    number = float(value)  # Decimal / float -> float
    return None if math.isnan(number) else round(number, digits)  # NaN traktujemy jak brak


def fetch_all(conn: psycopg.Connection, sql: str, params: tuple) -> list[dict[str, Any]]:  # wiersze jako słowniki
    with conn.cursor(row_factory=dict_row) as cur:  # kursor słownikowy
        return cur.execute(sql, params).fetchall()  # wszystkie wiersze


def build_context(  # kontekst decyzji dla jednego symbolu
    conn: psycopg.Connection, account_id: str, symbol: str, side: int,
    entry: float, atr: float, stop: float, take: float, now: datetime,
) -> dict[str, Any]:
    bars = fetch_all(conn, """
        SELECT bucket, close, ema_20, ema_50, ema_200, ema_50_slope, dist_ema_200, rsi_14,
               ret_1, ret_24, atr_pct, vol_pctile, taker_buy_ratio
        FROM gold.features
        WHERE symbol = %s AND timeframe = '1h' AND bucket + interval '1 hour' <= %s
        ORDER BY bucket DESC LIMIT 12
    """, (symbol, now))  # 12 ostatnich ZAMKNIĘTYCH świec 1h, od najnowszej

    regimes = fetch_all(conn, """
        SELECT DISTINCT ON (timeframe) timeframe, bucket, trend, volatility, dist_ema_200, ema_50_slope, vol_pctile
        FROM gold.market_regime
        WHERE symbol = %s
          AND bucket + CASE timeframe WHEN '4h' THEN interval '4 hours' ELSE interval '1 day' END <= %s
        ORDER BY timeframe, bucket DESC
    """, (symbol, now))  # ostatni zamknięty reżim 4h i 1d

    derivatives = fetch_all(conn, """
        SELECT bucket, funding_rate, funding_7d_avg, funding_pctile_90d, oi_change_1h, oi_change_24h, price_ret_24h
        FROM gold.derivatives_features
        WHERE symbol = %s AND bucket + interval '1 hour' <= %s
        ORDER BY bucket DESC LIMIT 1
    """, (symbol, now))  # ostatnie cechy pochodnych

    macro = fetch_all(conn, """
        SELECT * FROM gold.macro_features WHERE as_of_date < %s ORDER BY as_of_date DESC LIMIT 1
    """, (now.date(),))  # makro opublikowane najpóźniej wczoraj (zasada z warstwy gold)

    history = fetch_all(conn, """
        SELECT side, entry_time, exit_time, exit_reason, net_pnl
        FROM paper.positions
        WHERE account_id = %s AND symbol = %s AND status = 'closed'
        ORDER BY exit_time DESC LIMIT 5
    """, (account_id, symbol))  # ostatnie transakcje tego konta na tym symbolu

    d = derivatives[0] if derivatives else None  # cechy pochodnych albo brak
    m = macro[0] if macro else None  # cechy makro albo brak
    return {
        "symbol": symbol,  # symbol
        "decision_time_utc": now.isoformat(timespec="minutes"),  # moment decyzji
        "proposal": {  # propozycja strategii po zatwierdzeniu przez risk manager
            "side": "long" if side == 1 else "short",  # kierunek
            "entry_price": r(entry, 2), "stop_price": r(stop, 2), "take_price": r(take, 2),  # poziomy
            "stop_distance_pct": r(abs(entry - stop) / entry * 100, 2),  # odległość stopu w procentach
            "reward_to_risk": r(abs(take - entry) / abs(entry - stop), 2),  # stosunek zysku do ryzyka
            "atr_1h": r(atr, 2),  # ATR
        },
        "bars_1h_newest_first": [  # świece 1h, od najnowszej
            {
                "bucket_utc": b["bucket"].isoformat(timespec="minutes"), "close": r(b["close"], 2),
                "rsi_14": r(b["rsi_14"], 1), "ema_20_minus_ema_50_pct": r((b["ema_20"] / b["ema_50"] - 1) * 100, 3) if b["ema_20"] and b["ema_50"] else None,
                "dist_ema_200_pct": r(b["dist_ema_200"] * 100, 2) if b["dist_ema_200"] is not None else None,
                "ret_1_pct": r(b["ret_1"] * 100, 3) if b["ret_1"] is not None else None,
                "atr_pct": r(b["atr_pct"] * 100, 3) if b["atr_pct"] is not None else None,
                "vol_pctile": r(b["vol_pctile"], 2), "taker_buy_ratio": r(b["taker_buy_ratio"], 3),
            }
            for b in bars
        ],
        "regime": {  # reżim na wyższych interwałach
            x["timeframe"]: {
                "trend": x["trend"], "volatility": x["volatility"],
                "dist_ema_200_pct": r(x["dist_ema_200"] * 100, 2), "ema_50_slope_pct": r(x["ema_50_slope"] * 100, 3),
                "vol_pctile": r(x["vol_pctile"], 2),
            }
            for x in regimes
        },
        "derivatives": None if d is None else {  # rynek pochodnych
            "funding_rate_pct": r(d["funding_rate"] * 100, 4) if d["funding_rate"] is not None else None,
            "funding_7d_avg_pct": r(d["funding_7d_avg"] * 100, 4) if d["funding_7d_avg"] is not None else None,
            "funding_pctile_90d": r(d["funding_pctile_90d"], 2),
            "oi_change_1h_pct": r(d["oi_change_1h"] * 100, 2) if d["oi_change_1h"] is not None else None,
            "oi_change_24h_pct": r(d["oi_change_24h"] * 100, 2) if d["oi_change_24h"] is not None else None,
            "price_ret_24h_pct": r(d["price_ret_24h"] * 100, 2) if d["price_ret_24h"] is not None else None,
        },
        "macro": None if m is None else {  # tło makro
            "as_of_date": m["as_of_date"].isoformat(), "fed_funds_pct": r(m["fed_funds"], 2),
            "yield_curve_10y_2y_pct": r(m["curve_10y_2y"], 2), "dxy_change_20d_pct": r(m["dxy_chg_20d"] * 100, 2) if m["dxy_chg_20d"] is not None else None,
            "vix": r(m["vix"], 1), "vix_pctile_1y": r(m["vix_pctile_1y"], 2),
            "nasdaq_ret_20d_pct": r(m["nasdaq_ret_20d"] * 100, 2) if m["nasdaq_ret_20d"] is not None else None,
            "m2_yoy_pct": r(m["m2_yoy"] * 100, 2) if m["m2_yoy"] is not None else None,
        },
        "recent_trades_this_symbol": [  # ostatnie transakcje - agent widzi własne wyniki
            {
                "side": "long" if h["side"] == 1 else "short", "exit_reason": h["exit_reason"],
                "net_pnl_usdt": r(h["net_pnl"], 2), "closed_utc": h["exit_time"].isoformat(timespec="minutes"),
            }
            for h in history
        ],
    }