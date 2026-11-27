"""Wskaźniki techniczne - własna implementacja na pandas (każdy wskaźnik = czysta funkcja serii)."""

import numpy as np  # operacje numeryczne (logarytm, maksimum elementów)
import pandas as pd  # szeregi czasowe


def ema(series: pd.Series, span: int) -> pd.Series:  # średnia wykładnicza
    return series.ewm(span=span, adjust=False, min_periods=span).mean()  # adjust=False = klasyczny wzór rekurencyjny; pierwsze span wartości puste


def rsi(close: pd.Series, period: int = 14) -> pd.Series:  # RSI wg Wildera
    delta = close.diff()  # zmiana ceny względem poprzedniej świecy
    gain = delta.clip(lower=0)  # tylko wzrosty (spadki -> 0)
    loss = -delta.clip(upper=0)  # tylko spadki jako liczby dodatnie (wzrosty -> 0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()  # wygładzanie Wildera: alfa = 1/okres
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()  # jw. dla spadków
    rs = avg_gain / avg_loss  # siła względna; dzielenie przez 0 da nieskończoność
    result = 100 - 100 / (1 + rs)  # wzór RSI; przy rs = nieskończoność wynik to 100
    return result.where(avg_loss != 0, 100.0).where(avg_gain.notna())  # brak spadków = RSI 100; zachowujemy puste wartości z okresu rozgrzewki


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:  # rzeczywisty zakres świecy
    prev_close = close.shift(1)  # zamknięcie poprzedniej świecy
    ranges = pd.concat(  # trzy kandydatury na zakres, obok siebie
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()],  # zakres świecy i luki względem poprzedniego zamknięcia
        axis=1,  # jako kolumny
    )
    return ranges.max(axis=1)  # największa z trzech (pierwsza świeca: tylko high - low, bo pozostałe są puste)


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:  # średni rzeczywisty zakres
    return true_range(high, low, close).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()  # wygładzanie Wildera


def log_return(close: pd.Series, periods: int = 1) -> pd.Series:  # logarytmiczny zwrot z n świec
    return np.log(close / close.shift(periods))  # ln(cena teraz / cena n świec temu); logarytmy sumują się w czasie


def realized_vol(close: pd.Series, window: int) -> pd.Series:  # zmienność zrealizowana
    return log_return(close, 1).rolling(window).std()  # odchylenie standardowe zwrotów jednoświecowych w oknie


def rolling_percentile(series: pd.Series, window: int) -> pd.Series:  # pozycja bieżącej wartości na tle okna (0-1)
    return series.rolling(window, min_periods=max(window // 4, 2)).rank(pct=True)  # ranga ostatniej wartości w oknie jako ułamek; wynik już po 1/4 okna