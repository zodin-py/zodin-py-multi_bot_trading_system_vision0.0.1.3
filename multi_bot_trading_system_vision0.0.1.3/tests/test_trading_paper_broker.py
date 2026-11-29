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

    now_ms = 1_800_000_000_000
    candles_1h = [
        {
            "open_time": (index - 500) * 3_600_000,
            "close_time": now_ms - (500 - index) * 3_600_000,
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
            "open_time": (index - 500) * 14_400_000,
            "close_time": now_ms - (500 - index) * 14_400_000,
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
    close_time = int(datetime.now(timezone.utc).timestamp() * 1000) - 60_000
    candles = [{"close_time": close_time}]

    monkeypatch.setattr(candle_manager, "update_candle_data", lambda *args: None)
    monkeypatch.setattr(
        candle_manager,
        "load_candles",
        lambda *args: ({"candles": candles}, True),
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
