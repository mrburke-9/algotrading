"""Harmonogram: świece co minutę, funding i open interest co 5 minut."""
import signal
import logging  # komunikaty
from collections.abc import Callable  # typ "funkcja"
from datetime import datetime, timezone  # czas pierwszego uruchomienia

from apscheduler.schedulers.blocking import BlockingScheduler  # scheduler zajmujący główny wątek
from apscheduler.triggers.cron import CronTrigger  # harmonogram w stylu cron

from algotrading.core.log_setup import setup_logging  # konfiguracja logów
from algotrading.core.runs import RunCounters  # typ wyniku kroku
from algotrading.ingestion import backfill_funding, backfill_klines, backfill_open_interest  # kroki pobierania
from algotrading.quality import silver_derivatives as dq_silver_derivatives  # testy fundingu i OI
from algotrading.quality import silver_klines as dq_silver_klines  # testy świec
from algotrading.transform import silver_funding, silver_open_interest  # transformacje fundingu i OI
from algotrading.transform import silver_klines as transform_silver_klines  # transformacja świec

from algotrading.ingestion import backfill_fred  # krok pobierania makro
from algotrading.quality import silver_macro as dq_silver_macro  # testy makro
from algotrading.transform import silver_macro  # transformacja makro\
from algotrading.features import build_features #warstwa gold 
from algotrading.features import build_derivatives_features, build_macro_features, build_regime  # pozostałe kroki gold
from algotrading.paper import trader as paper_trader 

log = logging.getLogger(__name__)  # logger modułu

Step = tuple[str, Callable[[], RunCounters]]  # krok łańcucha: (nazwa, funkcja run)

KLINES_PIPELINE: list[Step] = [  # łańcuch świec - co minutę
    ("backfill_klines", backfill_klines.run),  # Binance -> raw
    ("transform_silver_klines", transform_silver_klines.run),  # raw -> silver
    ("dq_silver_klines", dq_silver_klines.run),  # testy jakości
    ("build_features", build_features.run),  # silver -> gold (tylko po zaliczonych testach)
    ("build_regime", build_regime.run), #plik regimes
     ("paper_trader", paper_trader.run), #decyzje o nowych świecach
]

DERIVATIVES_PIPELINE: list[Step] = [  # łańcuch fundingu i OI - co 5 minut
    ("backfill_funding", backfill_funding.run),  # funding: Binance -> raw
    ("backfill_open_interest", backfill_open_interest.run),  # OI: Binance -> raw
    ("transform_silver_funding", silver_funding.run),  # funding: raw -> silver
    ("transform_silver_open_interest", silver_open_interest.run),  # OI: raw -> silver
    ("dq_silver_derivatives", dq_silver_derivatives.run),  # testy jakości obu tabel
    ("build_derivatives_features", build_derivatives_features.run), #gold: cechy pochodnych
]
MACRO_PIPELINE: list[Step] = [  # łańcuch makro - co godzinę
    ("backfill_fred", backfill_fred.run),  # FRED -> raw
    ("transform_silver_macro", silver_macro.run),  # raw -> silver
    ("dq_silver_macro", dq_silver_macro.run),  # testy jakości
    ("build_macro_features", build_macro_features.run),  # silver -> gold: cechy makro
]
DQ_FULL_PIPELINE: list[Step] = [  # pełny przegląd jakości - raz na dobę
    ("dq_silver_klines_full", dq_silver_klines.run_full),  # testy świec na całej historii
]

def run_pipeline(name: str, steps: list[Step]) -> None:  # jeden cykl łańcucha; błąd kroku przerywa tylko ten cykl
    for step_name, step in steps:  # kroki po kolei
        try:  # wykonanie kroku
            counters = step()  # run() modułu
        except Exception:  # krok się nie powiódł
            log.exception("[%s] krok %s nie powiódł się - pomijam dalsze kroki w tym cyklu", name, step_name)  # pełny ślad
            return  # koniec cyklu
        log.info("[%s] %s OK (pobrane: %d, zapisane: %d)", name, step_name, counters.rows_fetched, counters.rows_written)  # podsumowanie kroku

def _graceful_exit(signum: int, frame: object) -> None:  # reakcja na SIGTERM
    raise SystemExit(0)  # zamieniamy sygnał na wyjątek, który main() już obsługuje (czeka na koniec bieżących cykli)

def main() -> None:  # punkt wejścia
    signal.signal(signal.SIGTERM, _graceful_exit)
    setup_logging()  # konfiguracja logów
    scheduler = BlockingScheduler(timezone="UTC")  # czasy w UTC
    now = datetime.now(timezone.utc)  # moment startu - pierwszy cykl każdego łańcucha od razu

    scheduler.add_job(  # łańcuch świec
        run_pipeline,  # funkcja
        CronTrigger(second=10, timezone="UTC"),  # co minutę w 10. sekundzie
        args=["klines", KLINES_PIPELINE],  # argumenty funkcji: nazwa i kroki
        id="pipeline_klines",  # identyfikator zadania
        max_instances=1, coalesce=True, misfire_grace_time=30,  # bez nakładania się, łączenie zaległości, limit spóźnienia
        next_run_time=now,  # pierwszy cykl od razu
    )
    scheduler.add_job(  # łańcuch fundingu i OI
        run_pipeline,  # funkcja
        CronTrigger(minute="*/5", second=30, timezone="UTC"),  # co 5 minut w 30. sekundzie - nie koliduje z łańcuchem świec
        args=["derivatives", DERIVATIVES_PIPELINE],  # argumenty funkcji
        id="pipeline_derivatives",  # identyfikator zadania
        max_instances=1, coalesce=True, misfire_grace_time=120,  # większa tolerancja spóźnienia przy rzadszym cyklu
        next_run_time=now,  # pierwszy cykl od razu
    )
    scheduler.add_job(  # łańcuch makro
        run_pipeline,  # funkcja
        CronTrigger(minute=7, second=40, timezone="UTC"),  # co godzinę w 7. minucie 40. sekundzie
        args=["macro", MACRO_PIPELINE],  # argumenty funkcji: nazwa i kroki
        id="pipeline_macro",  # identyfikator zadania
        max_instances=1, coalesce=True, misfire_grace_time=600,  # przy rzadkim cyklu duża tolerancja spóźnienia
        next_run_time=now,  # pierwszy cykl od razu
    )
    scheduler.add_job(  # pełny przegląd jakości
        run_pipeline,  # funkcja
        CronTrigger(hour=3, minute=17, second=50, timezone="UTC"),  # raz na dobę o 3:17 UTC
        args=["dq_full", DQ_FULL_PIPELINE],  # argumenty funkcji
        id="pipeline_dq_full",  # identyfikator
        max_instances=1, coalesce=True, misfire_grace_time=3600,  # jeśli przegapiony, może ruszyć do godziny później
    )

    log.info("Scheduler uruchomiony: świece co 1 min, funding i OI co 5 min, makro co godzinę, pełne DQ raz na dobę. Ctrl+C kończy po bieżących cyklach.")  # informacja
    try:  # praca do przerwania
        scheduler.start()  # blokuje program i uruchamia zadania
    except (KeyboardInterrupt, SystemExit):  # Ctrl+C
        log.info("Zatrzymywanie - czekam na zakończenie bieżących cykli")  # informacja
        if scheduler.running:  # scheduler jeszcze działa
            scheduler.shutdown(wait=True)  # czeka na trwające cykle
        log.info("Scheduler zatrzymany")  # koniec


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start