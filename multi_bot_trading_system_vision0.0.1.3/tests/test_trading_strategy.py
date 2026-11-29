from backend.trading.models import Signal
from backend.trading.strategy import evaluate


def candle(close_time, close):
    return {"close_time": close_time, "close": close}


def test_evaluate_rejects_missing_1h_history():
    candles_1h = [candle(i, 100) for i in range(499)]
    candles_4h = [candle(i, 100) for i in range(500)]

    signal = evaluate("BTCUSDC", candles_1h, candles_4h)

    assert signal.action == "NO_TRADE"
    assert "1h" in signal.reason


def test_evaluate_rejects_missing_4h_history():
    candles_1h = [candle(i, 100) for i in range(500)]
    candles_4h = [candle(i, 100) for i in range(499)]

    signal = evaluate("BTCUSDC", candles_1h, candles_4h)

    assert signal.action == "NO_TRADE"
    assert "4h" in signal.reason


def test_evaluate_rejects_bearish_4h_trend():
    candles_1h = [candle(i, 100) for i in range(500)]
    candles_4h = [candle(i, 100 + i * 0.01) for i in range(499)] + [candle(499, 99)]

    signal = evaluate("BTCUSDC", candles_1h, candles_4h)

    assert signal.action == "NO_TRADE"
    assert "Trend" in signal.reason


def test_evaluate_returns_buy_for_fixed_mixed_candles():
    closes_1h = [100.0] * 490 + [100, 100, 100, 100, 100, 100, 100, 99, 100, 101]
    closes_4h = [100 + i * 0.01 for i in range(500)]
    candles_1h = [candle(i, close) for i, close in enumerate(closes_1h)]
    candles_4h = [candle(i, close) for i, close in enumerate(closes_4h)]

    signal = evaluate("BTCUSDC", candles_1h, candles_4h)

    assert signal.action == "BUY"
    assert signal.reason == "Alle Kaufbedingungen erfüllt"


def test_evaluate_rejects_when_macd_does_not_cross():
    candles_1h = [candle(i, 100) for i in range(500)]
    candles_4h = [candle(i, 100 + i * 0.01) for i in range(500)]

    signal = evaluate("BTCUSDC", candles_1h, candles_4h)

    assert signal.action == "NO_TRADE"
    assert "Trigger" in signal.reason


def test_evaluate_rejects_overheated_rsi():
    closes_1h = [100.0] * 490 + [100, 100, 100, 100, 100, 100, 100, 99, 100, 102]
    candles_1h = [candle(i, close) for i, close in enumerate(closes_1h)]
    candles_4h = [candle(i, 100 + i * 0.01) for i in range(500)]

    signal = evaluate("BTCUSDC", candles_1h, candles_4h)

    assert signal.action == "NO_TRADE"
    assert "RSI" in signal.reason
