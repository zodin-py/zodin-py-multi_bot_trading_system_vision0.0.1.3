from typing import Iterable


def ema(values: Iterable[float], period: int) -> list[float]:
    source = [float(value) for value in values]
    if not source:
        return []
    multiplier = 2.0 / (period + 1)
    result = [source[0]]
    for value in source[1:]:
        result.append((value - result[-1]) * multiplier + result[-1])
    return result


def macd(values: Iterable[float], fast: int = 12, slow: int = 26, signal: int = 9):
    source = [float(value) for value in values]
    fast_ema = ema(source, fast)
    slow_ema = ema(source, slow)
    macd_line = [a - b for a, b in zip(fast_ema, slow_ema)]
    signal_line = ema(macd_line, signal)
    return macd_line, signal_line


def rsi(values: Iterable[float], period: int = 14) -> list[float]:
    source = [float(value) for value in values]
    if len(source) < 2:
        return []
    gains = [0.0]
    losses = [0.0]
    for previous, current in zip(source, source[1:]):
        change = current - previous
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))

    if len(source) <= period:
        return [50.0] * len(source)

    avg_gain = sum(gains[1:period + 1]) / period
    avg_loss = sum(losses[1:period + 1]) / period
    result = [50.0] * period
    for index in range(period, len(source)):
        if index > period:
            avg_gain = (avg_gain * (period - 1) + gains[index]) / period
            avg_loss = (avg_loss * (period - 1) + losses[index]) / period
        if avg_loss == 0:
            result.append(100.0)
        else:
            relative_strength = avg_gain / avg_loss
            result.append(100.0 - (100.0 / (1.0 + relative_strength)))
    return result


def atr(candles: Iterable[dict], period: int = 14) -> float | None:
    rows = list(candles)
    if len(rows) < period + 1:
        return None
    true_ranges = []
    previous_close = None
    for candle in rows:
        close = float(candle["close"])
        high = float(candle.get("high", close))
        low = float(candle.get("low", close))
        range_value = high - low
        if previous_close is not None:
            range_value = max(range_value, abs(high - previous_close), abs(low - previous_close))
        true_ranges.append(range_value)
        previous_close = close
    value = sum(true_ranges[1:period + 1]) / period
    for range_value in true_ranges[period + 1:]:
        value = (value * (period - 1) + range_value) / period
    return value
