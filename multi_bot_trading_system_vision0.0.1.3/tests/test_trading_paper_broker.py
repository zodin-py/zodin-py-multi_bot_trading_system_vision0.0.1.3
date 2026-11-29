from datetime import datetime, timezone

import pytest

from backend.trading.broker import PaperBroker
from backend.trading.models import TradePlan


def test_paper_broker_applies_slippage_and_fee():
    broker = PaperBroker(initial_equity=1000.0)
    plan = TradePlan(
        symbol="BTCUSDC",
        quote_amount=200.0,
        stop_distance=20.0,
    )

    position = broker.open_position(plan, "paper-btc-1", market_price=1000.0)

    assert position.entry_price == 1000.5
    assert position.stop_price == 980.5
    assert position.target_price == 1040.5
    assert position.qty == 200.0 / 1000.5
    assert broker.free_usdc() == 799.8


def test_paper_equity_marks_open_position_to_market():
    price = {"value": 1000.0}
    broker = PaperBroker(
        initial_equity=1000.0,
        price_provider=lambda _symbol: {"price": price["value"]},
    )
    position = broker.open_position(
        TradePlan(symbol="BTCUSDC", quote_amount=200.0, stop_distance=20.0),
        "paper-btc-1",
        market_price=1000.0,
    )
    equity_at_entry = broker.equity()

    price["value"] = 1100.0
    equity_after_rise = broker.equity()

    assert equity_after_rise > equity_at_entry
    assert equity_after_rise == pytest.approx(
        1000.0 - 0.2
        + position.qty * (1100.0 * (1 - broker.slippage) * (1 - broker.commission)
                          - position.entry_price)
    )


def test_paper_broker_sync_hits_stop_before_target():
    broker = PaperBroker(initial_equity=1000.0)
    plan = TradePlan(symbol="BTCUSDC", quote_amount=200.0, stop_distance=20.0)
    position = broker.open_position(plan, "paper-btc-1", market_price=1000.0)

    position = broker.sync_position(position, candle={"high": 1041.0, "low": 979.0})

    assert position.state == "CLOSED"
    assert position.exit_price is not None
    assert position.exit_price <= position.stop_price
    assert position.close_reason == "STOP_LOSS"


def test_hourly_run_records_each_decision(tmp_path, monkeypatch):
    import backend.candles.manager as candle_manager

    from backend.hourly_trading_manager import HourlyTradingManager
    from backend.services.Start_signal import berlin_now
    from backend.trading.broker import PaperBroker
    from backend.trading.store import TradingStore

    store = TradingStore(tmp_path / "bot.db")
    broker = PaperBroker(initial_equity=1000.0)
    store.record_day_start(berlin_now().date().isoformat(), "paper", 1000.0)
    manager = HourlyTradingManager(
        broker=broker,
        trading_store=store,
        analysis_engine=None,
        log_path=tmp_path / "hourly.jsonl",
    )
    manager.load_selected_coins = lambda: ["BTCUSDC"]

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    latest_1h_close = (now_ms // 3_600_000) * 3_600_000 - 1
    latest_4h_close = (now_ms // 14_400_000) * 14_400_000 - 1
    candles_1h = [
        {
            "open_time": latest_1h_close - (499 - index) * 3_600_000 - 3_599_999,
            "close_time": latest_1h_close - (499 - index) * 3_600_000,
            "open": 100,
            "high": 101,
            "low": 99,
            "close": 100,
            "volume": 10,
        }
        for index in range(500)
    ]
    candles_4h = [
        {
            "open_time": latest_4h_close - (499 - index) * 14_400_000 - 14_399_999,
            "close_time": latest_4h_close - (499 - index) * 14_400_000,
            "open": 100,
            "high": 101,
            "low": 99,
            "close": 100,
            "volume": 40,
        }
        for index in range(500)
    ]

    def load_candles(symbol, timeframe):
        data = {"candles": candles_1h if timeframe == "1h" else candles_4h}
        return data, True

    monkeypatch.setattr(candle_manager, "update_candle_data", lambda *args: {"success": True})
    monkeypatch.setattr(candle_manager, "load_candles", load_candles)

    result = manager.run_once()

    assert result["status"] == "RUNNING"
    assert result["analysis_results"]["BTCUSDC"]["action"] == "NO_TRADE"


def test_hourly_run_blocks_buy_after_daily_equity_limit(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import Mock

    import backend.candles.manager as candle_manager
    import backend.trading.strategy as strategy
    from backend import config
    from backend.hourly_trading_manager import HourlyTradingManager
    from backend.services.Start_signal import RiskManager, RiskStateStore, berlin_now
    from backend.trading.models import Signal
    from backend.trading.store import TradingStore

    monkeypatch.setattr(config.config, "TRADING_MODE", "paper")
    store = TradingStore(tmp_path / "bot.db")
    broker = PaperBroker(initial_equity=1000.0)
    now = berlin_now()
    store.record_day_start(now.date().isoformat(), "paper", 900.0)
    manager = HourlyTradingManager(
        broker=broker,
        trading_store=store,
        risk_manager=RiskManager(RiskStateStore(tmp_path / "risk.json")),
        notifier=Mock(),
        log_path=tmp_path / "hourly.jsonl",
    )
    manager.load_selected_coins = lambda: ["BTCUSDC"]
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    close_time = (now_ms // 3_600_000) * 3_600_000 - 1
    close_time_4h = (now_ms // 14_400_000) * 14_400_000 - 1
    candles_1h = [{"close_time": close_time}]
    candles_4h = [{"close_time": close_time_4h}]

    monkeypatch.setattr(candle_manager, "update_candle_data", lambda *args: {"success": True})
    monkeypatch.setattr(
        candle_manager,
        "load_candles",
        lambda _symbol, timeframe: (
            {"candles": candles_1h if timeframe == "1h" else candles_4h},
            True,
        ),
    )
    monkeypatch.setattr(
        strategy,
        "evaluate",
        lambda symbol, *_args: Signal(
            symbol=symbol,
            action="BUY",
            reason="test buy signal",
            candle_close_time=close_time,
            price=1000.0,
            atr=20.0,
        ),
    )

    result = manager.run_once()

    assert result["status"] == "STOPPED", result.get("errors")
    assert "Tagesgewinn" in result["stop_reasons"][0]
    assert broker.open_positions() == []


def test_hourly_run_rejects_stale_candles_and_persists_reason(tmp_path, monkeypatch):
    from backend import config
    from backend.hourly_trading_manager import HourlyTradingManager
    from backend.services.Start_signal import berlin_now
    from backend.trading.store import TradingStore

    import backend.candles.manager as candle_manager

    monkeypatch.setattr(config.config, "TRADING_MODE", "paper")
    store = TradingStore(tmp_path / "bot.db")
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    store.record_day_start(berlin_now().date().isoformat(), "paper", 1000.0)
    manager = HourlyTradingManager(
        broker=PaperBroker(initial_equity=1000.0),
        trading_store=store,
        notifier=type("Notifier", (), {"send": lambda *_args: None})(),
        log_path=tmp_path / "hourly.jsonl",
    )
    manager.load_selected_coins = lambda: ["BTCUSDC"]
    stale_1h_close = (now_ms // 3_600_000) * 3_600_000 - 1 - 3_600_000
    latest_4h_close = (now_ms // 14_400_000) * 14_400_000 - 1
    monkeypatch.setattr(
        candle_manager,
        "update_candle_data",
        lambda *_args: {"success": True},
    )
    monkeypatch.setattr(
        candle_manager,
        "load_candles",
        lambda _symbol, timeframe: (
            {
                "candles": [{
                    "close_time": stale_1h_close if timeframe == "1h" else latest_4h_close,
                    "close": 100.0,
                    "high": 101.0,
                    "low": 99.0,
                }]
            },
            True,
        ),
    )

    result = manager.run_once()

    assert result["analysis_results"]["BTCUSDC"]["action"] == "NO_TRADE"
    assert "1h-Kerze" in result["analysis_results"]["BTCUSDC"]["reason"]
    persisted = store.recent_runs()[0]["signals"][0]
    assert persisted["final_action"] == "NO_TRADE"
    assert "veraltet" in persisted["final_reason"]


def test_hourly_run_rejects_cached_candles_when_refresh_fails(tmp_path, monkeypatch):
    from backend import config
    from backend.hourly_trading_manager import HourlyTradingManager
    from backend.services.Start_signal import RiskManager, RiskStateStore, berlin_now
    from backend.trading.store import TradingStore

    import backend.candles.manager as candle_manager
    import backend.trading.strategy as strategy

    monkeypatch.setattr(config.config, "TRADING_MODE", "paper")
    store = TradingStore(tmp_path / "bot.db")
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    close_1h = (now_ms // 3_600_000) * 3_600_000 - 1
    close_4h = (now_ms // 14_400_000) * 14_400_000 - 1
    store.record_day_start(berlin_now().date().isoformat(), "paper", 1000.0)
    manager = HourlyTradingManager(
        broker=PaperBroker(initial_equity=1000.0),
        trading_store=store,
        risk_manager=RiskManager(RiskStateStore(tmp_path / "risk.json")),
        notifier=type("Notifier", (), {"send": lambda *_args: None})(),
        log_path=tmp_path / "hourly.jsonl",
    )
    manager.load_selected_coins = lambda: ["BTCUSDC"]
    monkeypatch.setattr(
        candle_manager,
        "update_candle_data",
        lambda *_args: {"success": False, "error": "API unavailable"},
    )
    monkeypatch.setattr(
        candle_manager,
        "load_candles",
        lambda _symbol, timeframe: (
            {
                "candles": [{
                    "close_time": close_1h if timeframe == "1h" else close_4h,
                    "close": 1000.0,
                    "high": 1005.0,
                    "low": 995.0,
                }]
            },
            True,
        ),
    )
    monkeypatch.setattr(
        strategy,
        "evaluate",
        lambda *_args: (_ for _ in ()).throw(AssertionError("strategy must not run")),
    )

    result = manager.run_once()

    assert result["analysis_results"]["BTCUSDC"]["action"] == "NO_TRADE"
    assert "aktualisiert" in result["analysis_results"]["BTCUSDC"]["reason"]


def test_hourly_run_executes_and_persists_protected_paper_buy(tmp_path, monkeypatch):
    from backend import config
    from backend.hourly_trading_manager import HourlyTradingManager
    from backend.services.Start_signal import RiskManager, RiskStateStore, berlin_now
    from backend.trading.models import Signal
    from backend.trading.store import TradingStore

    import backend.candles.manager as candle_manager
    import backend.trading.strategy as strategy

    monkeypatch.setattr(config.config, "TRADING_MODE", "paper")
    store = TradingStore(tmp_path / "bot.db")
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    close_1h = (now_ms // 3_600_000) * 3_600_000 - 1
    close_4h = (now_ms // 14_400_000) * 14_400_000 - 1
    store.record_day_start(berlin_now().date().isoformat(), "paper", 1000.0)
    broker = PaperBroker(
        initial_equity=1000.0,
        price_provider=lambda _symbol: {"price": 1000.0},
        trading_store=store,
    )
    manager = HourlyTradingManager(
        broker=broker,
        trading_store=store,
        risk_manager=RiskManager(RiskStateStore(tmp_path / "risk.json")),
        notifier=type("Notifier", (), {"send": lambda *_args: None})(),
        log_path=tmp_path / "hourly.jsonl",
    )
    manager.load_selected_coins = lambda: ["BTCUSDC"]
    monkeypatch.setattr(
        candle_manager,
        "update_candle_data",
        lambda *_args: {"success": True},
    )
    monkeypatch.setattr(
        candle_manager,
        "load_candles",
        lambda _symbol, timeframe: (
            {
                "candles": [{
                    "close_time": close_1h if timeframe == "1h" else close_4h,
                    "close": 1000.0,
                    "high": 1005.0,
                    "low": 995.0,
                }]
            },
            True,
        ),
    )
    monkeypatch.setattr(
        strategy,
        "evaluate",
        lambda symbol, *_args: Signal(
            symbol, "BUY", "Test buy", close_1h, 1000.0, 20.0
        ),
    )

    result = manager.run_once()

    assert result["status"] == "RUNNING"
    assert result["executed_orders"][0]["state"] == "PROTECTED"
    saved_signal = store.recent_runs()[0]["signals"][0]
    assert saved_signal["final_action"] == "BUY"
    assert saved_signal["final_reason"] == "Order geschützt (PROTECTED)"
    assert store.open_positions("paper")[0]["state"] == "PROTECTED"


def test_paper_broker_restores_open_positions_after_restart(tmp_path):
    from backend.trading.store import TradingStore

    store = TradingStore(tmp_path / "bot.db")
    run_id = store.record_run("2026-11-29T10:00:00+01:00", "RUNNING", 1000)
    signal_id = store.record_signal(run_id, "BTCUSDC", 123, "BUY", "OK", 1000, 20)
    position_id = store.record_position(
        signal_id=signal_id,
        symbol="BTCUSDC",
        mode="paper",
        state="PROTECTED",
        qty=0.2,
        entry_price=1000,
        stop_price=980,
        target_price=1040,
        client_order_id="paper-btc-1",
    )
    store.update_order(
        "paper-btc-1",
        "FILLED",
        position_id=position_id,
        order_type="MARKET_BUY",
        qty=0.2,
        price=1000,
        fee=0.2,
    )

    broker = PaperBroker(
        trading_store=store,
        price_provider=lambda _symbol: {"price": 1000.0},
    )

    assert broker.free_usdc() == 799.8
    assert broker.equity() == pytest.approx(999.5001)
    assert broker.open_positions()[0].client_order_id == "paper-btc-1"
