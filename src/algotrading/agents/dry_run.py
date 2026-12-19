"""Test agenta na sucho: hipotetyczna propozycja na bieżącym rynku, bez handlu. Użycie: python -m algotrading.agents.dry_run BTCUSDT long"""

import json
import sys
from datetime import datetime, timezone

from algotrading.agents.context import build_context
from algotrading.agents.decision_agent import evaluate_signal
from algotrading.backtest.data import load_bars
from algotrading.core.app_config import load_app_config
from algotrading.core.db import get_connection
from algotrading.core.log_setup import setup_logging


def main() -> None:
    setup_logging()
    symbol = sys.argv[1] if len(sys.argv) > 1 else "BTCUSDT"
    side = -1 if len(sys.argv) > 2 and sys.argv[2] == "short" else 1
    app = load_app_config()
    now = datetime.now(timezone.utc)
    with get_connection(autocommit=True) as conn:
        bars = load_bars(conn, symbol, now.replace(hour=0, minute=0) , None)
        last = bars.iloc[-1]
        price, atr = float(last["close"]), float(last["atr_14"])
        stop = price - side * app.backtest.atr_stop_mult * atr
        take = price + side * app.backtest.atr_take_mult * atr
        context = build_context(conn, "agent", symbol, side, price, atr, stop, take, now)
        print(json.dumps(context, indent=1, ensure_ascii=False, default=str))
        result = evaluate_signal(conn, app.agent, "agent", symbol, bars.index[-1].to_pydatetime(), side, context)
        print("\nDECYZJA:", result.decision.model_dump_json(indent=1))
        print("call_id:", result.call_id, "| poprawna odpowiedź:", result.ok)


if __name__ == "__main__":
    main()
