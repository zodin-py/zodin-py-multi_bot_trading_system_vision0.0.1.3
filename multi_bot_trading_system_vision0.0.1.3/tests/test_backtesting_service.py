from backend.backtesting_service import validate_candles


def valid_candle(open_time: int) -> dict:
    return {
        "open_time": open_time,
        "close_time": open_time + 1000,
        "timestamp": "",
        "open": 100,
        "high": 105,
        "low": 95,
        "close": 102,
        "volume": 10,
    }


def test_validate_candles_sort_deduplicates_and_rejects_invalid():
    candles = [
        valid_candle(2000),
        valid_candle(1000),
        valid_candle(1000),
        {**valid_candle(3000), "high": 90},
    ]

    validated, issues = validate_candles(candles)

    assert [candle["open_time"] for candle in validated] == [1000, 2000]
    assert len(issues) == 1


def test_validate_candles_rejects_missing_values():
    validated, issues = validate_candles([{"open_time": 1000}])

    assert validated == []
    assert issues
