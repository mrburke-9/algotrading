import logging  # komunikaty
from datetime import datetime, timezone  # czas pierwszego uruchomienia
from apscheduler.schedulers.blocking import BlockingScheduler  # scheduler zajmujący główny wątek programu
from apscheduler.triggers.cron import CronTrigger  # harmonogram w stylu cron (konkretna sekunda każdej minuty)
from algotrading.core.log_setup import setup_logging  # konfiguracja logów
from algotrading.ingestion import backfill_klines  # krok 1
from algotrading.quality import silver_klines as dq_silver_klines  # krok 3 (alias, bo nazwa modułu powtarza się w transform)
from algotrading.transform import silver_klines as transform_silver_klines  # krok 2

log = logging.getLogger(__name__)  

PIPELINE = [  # kroki łańcucha w kolejności wykonania: (nazwa, funkcja run)
    ("backfill_klines", backfill_klines.run),  # Binance -> raw
    ("transform_silver_klines", transform_silver_klines.run),  # raw -> silver
    ("dq_silver_klines", dq_silver_klines.run),  # testy jakości silver
]

def run_pipeline() -> None:  # jeden cykl łańcucha; błąd kroku przerywa cykl, ale nie zatrzymuje schedulera
    for name, step in PIPELINE:  # kroki po kolei
        try:  # wykonanie kroku
            counters = step()  # run() modułu - rejestruje się sam w meta.pipeline_runs
        except Exception:  # krok się nie powiódł
            log.exception("Krok %s nie powiódł się - pomijam dalsze kroki w tym cyklu", name)  # następne kroki nie mają sensu na niepełnych danych
            return  # koniec cyklu; następny za minutę
        log.info("%s OK (pobrane: %d, zapisane: %d)", name, counters.rows_fetched, counters.rows_written)  # krótkie podsumowanie kroku


def main() -> None:  # punkt wejścia
    setup_logging()  # konfiguracja logów
    scheduler = BlockingScheduler(timezone="UTC")  # wszystkie czasy w UTC, tak jak dane
    scheduler.add_job(  # rejestracja zadania cyklicznego
        run_pipeline,  # funkcja do wywołania
        CronTrigger(second=10, timezone="UTC"),  # co minutę w 10. sekundzie - świeca z poprzedniej minuty jest już zamknięta
        id="pipeline_1m",  # identyfikator zadania
        max_instances=1,  # nigdy dwa cykle naraz: jeśli cykl trwa ponad minutę, następny czeka
        coalesce=True,  # zaległe uruchomienia (np. po uśpieniu komputera) łączone w jedno, zamiast wykonywać je seriami
        misfire_grace_time=30,  # cykl spóźniony o ponad 30 s jest pomijany - następny i tak dociągnie dane dzięki watermarkom
        next_run_time=datetime.now(timezone.utc),  # pierwszy cykl od razu po starcie, bez czekania do pełnej minuty
    )
    log.info("Scheduler uruchomiony: cykl co minutę (sekunda 10 UTC). Ctrl+C kończy po bieżącym cyklu.")  # informacja
    try:  # praca do przerwania
        scheduler.start()  # blokuje program i uruchamia zadania według harmonogramu
    except (KeyboardInterrupt, SystemExit):  # Ctrl+C albo zamknięcie programu
        log.info("Zatrzymywanie - czekam na zakończenie bieżącego cyklu")  # informacja
        if scheduler.running:  # scheduler jeszcze działa
            scheduler.shutdown(wait=True)  # czeka, aż trwający cykl dokończy pracę (dane zostają spójne)
        log.info("Scheduler zatrzymany")  # koniec


if __name__ == "__main__":  # tylko przy bezpośrednim uruchomieniu
    main()  # start