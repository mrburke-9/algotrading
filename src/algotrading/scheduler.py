"""Harmonogram: świece co minutę, funding i open interest co 5 minut, makro co godzinę, pełny przegląd jakości raz na dobę."""
import signal
import logging
from collections.abc import Callable
from datetime import datetime, timezone

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from algotrading.core.log_setup import setup_logging
from algotrading.core.runs import RunCounters
from algotrading.ingestion import backfill_funding, backfill_klines, backfill_open_interest
from algotrading.quality import silver_derivatives as dq_silver_derivatives
from algotrading.quality import silver_klines as dq_silver_klines
from algotrading.transform import silver_funding, silver_open_interest
from algotrading.transform import silver_klines as transform_silver_klines

from algotrading.ingestion import backfill_fred
from algotrading.quality import silver_macro as dq_silver_macro
from algotrading.transform import silver_macro
from algotrading.features import build_features
from algotrading.features import build_derivatives_features, build_macro_features, build_regime
from algotrading.paper import trader as paper_trader

log = logging.getLogger(__name__)

Step = tuple[str, Callable[[], RunCounters]]

KLINES_PIPELINE: list[Step] = [
    ("backfill_klines", backfill_klines.run),
    ("transform_silver_klines", transform_silver_klines.run),
    ("dq_silver_klines", dq_silver_klines.run),
    ("build_features", build_features.run),
    ("build_regime", build_regime.run),
     ("paper_trader", paper_trader.run),
]

DERIVATIVES_PIPELINE: list[Step] = [
    ("backfill_funding", backfill_funding.run),
    ("backfill_open_interest", backfill_open_interest.run),
    ("transform_silver_funding", silver_funding.run),
    ("transform_silver_open_interest", silver_open_interest.run),
    ("dq_silver_derivatives", dq_silver_derivatives.run),
    ("build_derivatives_features", build_derivatives_features.run),
]
MACRO_PIPELINE: list[Step] = [
    ("backfill_fred", backfill_fred.run),
    ("transform_silver_macro", silver_macro.run),
    ("dq_silver_macro", dq_silver_macro.run),
    ("build_macro_features", build_macro_features.run),
]
DQ_FULL_PIPELINE: list[Step] = [
    ("dq_silver_klines_full", dq_silver_klines.run_full),
]

def run_pipeline(name: str, steps: list[Step]) -> None:
    for step_name, step in steps:
        try:
            counters = step()
        except Exception:
            log.exception("[%s] krok %s nie powiódł się - pomijam dalsze kroki w tym cyklu", name, step_name)
            return
        log.info("[%s] %s OK (pobrane: %d, zapisane: %d)", name, step_name, counters.rows_fetched, counters.rows_written)

def _graceful_exit(signum: int, frame: object) -> None:
    raise SystemExit(0)

def main() -> None:
    signal.signal(signal.SIGTERM, _graceful_exit)
    setup_logging()
    scheduler = BlockingScheduler(timezone="UTC")
    now = datetime.now(timezone.utc)

    scheduler.add_job(
        run_pipeline,
        CronTrigger(second=10, timezone="UTC"),
        args=["klines", KLINES_PIPELINE],
        id="pipeline_klines",
        max_instances=1, coalesce=True, misfire_grace_time=30,
        next_run_time=now,
    )
    scheduler.add_job(
        run_pipeline,
        CronTrigger(minute="*/5", second=30, timezone="UTC"),
        args=["derivatives", DERIVATIVES_PIPELINE],
        id="pipeline_derivatives",
        max_instances=1, coalesce=True, misfire_grace_time=120,
        next_run_time=now,
    )
    scheduler.add_job(
        run_pipeline,
        CronTrigger(minute=7, second=40, timezone="UTC"),
        args=["macro", MACRO_PIPELINE],
        id="pipeline_macro",
        max_instances=1, coalesce=True, misfire_grace_time=600,
        next_run_time=now,
    )
    scheduler.add_job(
        run_pipeline,
        CronTrigger(hour=3, minute=17, second=50, timezone="UTC"),
        args=["dq_full", DQ_FULL_PIPELINE],
        id="pipeline_dq_full",
        max_instances=1, coalesce=True, misfire_grace_time=3600,
    )

    log.info("Scheduler uruchomiony: świece co 1 min, funding i OI co 5 min, makro co godzinę, pełne DQ raz na dobę. Ctrl+C kończy po bieżących cyklach.")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("Zatrzymywanie - czekam na zakończenie bieżących cykli")
        if scheduler.running:
            scheduler.shutdown(wait=True)
        log.info("Scheduler zatrzymany")


if __name__ == "__main__":
    main()
