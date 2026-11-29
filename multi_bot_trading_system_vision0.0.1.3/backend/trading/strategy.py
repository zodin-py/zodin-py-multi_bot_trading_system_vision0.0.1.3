from typing import Iterable

from backend.trading.indicators import atr, ema, macd, rsi
from backend.trading.models import Signal


def _closes(candles: Iterable[dict]) -> list[float]:
    return [float(candle["close"]) for candle in candles]


def evaluate(symbol: str, candles_1h: list[dict], candles_4h: list[dict]) -> Signal:
    if len(candles_1h) < 500:
        latest_time = int(candles_1h[-1]["close_time"]) if candles_1h else 0
        latest_close = float(candles_1h[-1]["close"]) if candles_1h else 0.0
        return Signal(symbol, "NO_TRADE", "Daten: weniger als 500 1h-Kerzen", latest_time, latest_close, None)
    if len(candles_4h) < 500:
        latest_time = int(candles_1h[-1]["close_time"])
        latest_close = float(candles_1h[-1]["close"])
        return Signal(symbol, "NO_TRADE", "Daten: weniger als 500 4h-Kerzen", latest_time, latest_close, None)

    closes_1h = _closes(candles_1h)
    closes_4h = _closes(candles_4h)
    latest_1h = candles_1h[-1]
    latest_time = int(latest_1h["close_time"])
    price = float(latest_1h["close"])

    ema200_4h = ema(closes_4h, 200)
    if price <= 0 or closes_4h[-1] <= ema200_4h[-1]:
        return Signal(symbol, "NO_TRADE", "Trend: Schlusskurs 4h liegt nicht über EMA 200", latest_time, price, atr(candles_1h))

    macd_line, signal_line = macd(closes_1h)
    if len(macd_line) < 2 or len(signal_line) < 2:
        return Signal(symbol, "NO_TRADE", "Trigger: MACD-Daten unvollständig", latest_time, price, atr(candles_1h))
    if not (macd_line[-2] <= signal_line[-2] and macd_line[-1] > signal_line[-1]):
        return Signal(symbol, "NO_TRADE", "Trigger: MACD kreuzt die Signallinie nicht nach oben", latest_time, price, atr(candles_1h))

    ema20_1h = ema(closes_1h, 20)
    if price <= ema20_1h[-1]:
        return Signal(symbol, "NO_TRADE", "Bestätigung: Schlusskurs 1h liegt nicht über EMA 20", latest_time, price, atr(candles_1h))

    rsi_values = rsi(closes_1h, 14)
    latest_rsi = rsi_values[-1]
    if latest_rsi < 45 or latest_rsi > 70:
        return Signal(symbol, "NO_TRADE", f"RSI: Wert {latest_rsi:.2f} liegt nicht zwischen 45 und 70", latest_time, price, atr(candles_1h))

    return Signal(symbol, "BUY", "Alle Kaufbedingungen erfüllt", latest_time, price, atr(candles_1h))
