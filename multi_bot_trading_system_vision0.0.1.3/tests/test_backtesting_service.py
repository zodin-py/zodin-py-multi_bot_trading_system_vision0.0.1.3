from backend.backtesting_service import run_hourly_long_backtest, validate_candles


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


def test_hourly_backtest_report_has_required_metrics():
    candles_1h = []
    for index in range(510):
        close = 100.0 + index * 0.01
        candles_1h.append({
            "open_time": index * 3_600_000,
            "close_time": (index + 1) * 3_600_000 - 1,
            "open": close,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "volume": 100,
        })
    candles_4h = [
        {
            "open_time": index * 14_400_000,
            "close_time": (index + 1) * 14_400_000 - 1,
            "open": 100 + index * 0.01,
            "high": 101 + index * 0.01,
            "low": 99 + index * 0.01,
            "close": 100 + index * 0.01,
            "volume": 400,
        }
        for index in range(510)
    ]

    report = run_hourly_long_backtest(
        candles_1h,
        candles_4h,
        initial_capital=10_000,
        commission=0.001,
        slippage=0.0005,
    )

    assert "final_capital" in report
    assert "maximum_drawdown" in report
    assert "total_trades" in report
    assert "btc_hold_return_pct" in report


def test_historical_range_loader_pages_past_1000(monkeypatch):
    import backend.candles.manager as candle_manager

    pages = iter([
        ([{"open_time": index * 3600000} for index in range(1000)], None),
        ([{"open_time": 1000 * 3600000}], None),
        ([], None),
    ])

    monkeypatch.setattr(
        candle_manager,
        "fetch_historical_candles",
        lambda *args, **kwargs: next(pages),
    )

    candles, error = candle_manager.fetch_historical_candles_range(
        "BTCUSDC",
        "1h",
        0,
        1001 * 3600000,
    )

    assert error is None
    assert len(candles) == 1001
