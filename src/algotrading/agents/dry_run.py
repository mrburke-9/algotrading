"""Test agenta na sucho: hipotetyczna propozycja na bieżącym rynku, bez handlu. Użycie: python -m algotrading.agents.dry_run BTCUSDT long"""

import json  # wydruk kontekstu
import sys  # argumenty wiersza poleceń
from datetime import datetime, timezone  # czas

from algotrading.agents.context import build_context  # kontekst
from algotrading.agents.decision_agent import evaluate_signal  # agent
from algotrading.backtest.data import load_bars  # świece 1h z cechami
from algotrading.core.app_config import load_app_config  # konfiguracja
from algotrading.core.db import get_connection  # połączenie
from algotrading.core.log_setup import setup_logging  # logi


def main() -> None:  # punkt wejścia
    setup_logging()  # logi
    symbol = sys.argv[1] if len(sys.argv) > 1 else "BTCUSDT"  # symbol z argumentu
    side = -1 if len(sys.argv) > 2 and sys.argv[2] == "short" else 1  # kierunek z argumentu
    app = load_app_config()  # konfiguracja
    now = datetime.now(timezone.utc)  # bieżący czas
    with get_connection(autocommit=True) as conn:  # połączenie
        bars = load_bars(conn, symbol, now.replace(hour=0, minute=0) , None)  # dzisiejsze świece 1h (ostatnia = ATR i cena)
        last = bars.iloc[-1]  # ostatnia pełna świeca
        price, atr = float(last["close"]), float(last["atr_14"])  # cena i ATR
        stop = price - side * app.backtest.atr_stop_mult * atr  # stop
        take = price + side * app.backtest.atr_take_mult * atr  # cel
        context = build_context(conn, "agent", symbol, side, price, atr, stop, take, now)  # kontekst
        print(json.dumps(context, indent=1, ensure_ascii=False, default=str))  # podgląd kontekstu
        result = evaluate_signal(conn, app.agent, "agent", symbol, bars.index[-1].to_pydatetime(), side, context)  # agent
        print("\nDECYZJA:", result.decision.model_dump_json(indent=1))  # wynik
        print("call_id:", result.call_id, "| poprawna odpowiedź:", result.ok)  # identyfikator w agents.calls


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start