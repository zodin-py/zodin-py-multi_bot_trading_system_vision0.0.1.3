from types import ModuleType, SimpleNamespace

from backtesting import Strategy

from backend import backtesting_service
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


def test_catalog_discovers_rsi_strategy_but_not_analyzer():
    catalog = backtesting_service.BacktestManager().catalog()

    assert any(strategy["id"] == "strategy.rsi" for strategy in catalog["strategies"])
    assert all(strategy["id"] != "strategy.multi_coin" for strategy in catalog["strategies"])


def test_backtest_discovers_and_runs_strategy_from_strategies_folder(monkeypatch, tmp_path):
    module_name = "backend.analyzers.strategies.test_backtest_strategy"

    class ConfigurableStrategy(Strategy):
        backtest_id = "strategy.test_configurable"
        backtest_name = "Configurable"
        backtest_description = "Test strategy"
        backtest_default_config = {"entry_threshold": 101}
        entry_threshold = 101

        def init(self):
            pass

        def next(self):
            if len(self.data) == 2 and self.entry_threshold < 100:
                self.buy(size=0.1)
            elif self.position:
                self.position.close()

    ConfigurableStrategy.__module__ = module_name
    module = ModuleType(module_name)
    module.ConfigurableStrategy = ConfigurableStrategy

    monkeypatch.setattr(
        backtesting_service.pkgutil,
        "iter_modules",
        lambda paths: [SimpleNamespace(name="test_backtest_strategy")],
    )
    original_import_module = backtesting_service.importlib.import_module

    def import_strategy(name):
        if name == module_name:
            return module
        return original_import_module(name)

    monkeypatch.setattr(backtesting_service.importlib, "import_module", import_strategy)
    monkeypatch.setattr(backtesting_service, "BACKTEST_DIR", tmp_path)

    catalog = backtesting_service.BacktestManager().catalog()
    discovered = next(
        strategy for strategy in catalog["strategies"]
        if strategy["id"] == "strategy.test_configurable"
    )
    assert discovered["default_config"] == {"entry_threshold": 101}

    candles = [
        {
            "open_time": 1_700_000_000_000 + index * 60_000,
            "close_time": 1_700_000_060_000 + index * 60_000,
            "open": 100,
            "high": 101,
            "low": 99,
            "close": 100,
            "volume": 10,
        }
        for index in range(35)
    ]
    from backend.candles import manager as candle_manager

    monkeypatch.setattr(
        candle_manager,
        "load_candles",
        lambda symbol, timeframe: ({"candles": candles}, True),
    )
    backtest_id = "test-backtest"
    backtesting_service.BacktestManager()._run(
        backtest_id,
        {
            "symbol": "BTCUSDT",
            "timeframe": "1h",
            "strategy_id": "strategy.test_configurable",
            "strategy_params": {"entry_threshold": 99},
        },
    )

    record = backtesting_service.BacktestManager().get(backtest_id)
    assert record["status"] == "completed", record
    assert record["strategy_params"] == {"entry_threshold": 99}
    assert record["results"]["total_trades"] == 1
