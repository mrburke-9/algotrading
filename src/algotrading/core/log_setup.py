import logging  # standardowy moduł logowania


def setup_logging(level: int = logging.INFO) -> None:  # ustawia format i poziom logów; wywoływana raz na starcie programu
    logging.basicConfig(  # konfiguracja głównego loggera
        level=level,  # minimalny poziom wyświetlanych komunikatów
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",  # czas, poziom, moduł, treść
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx loguje każde zapytanie - co minutę to szum, zostawiamy tylko ostrzeżenia
    logging.getLogger("apscheduler").setLevel(logging.WARNING)  # jw. dla schedulera