from datetime import datetime

from backend.trading.models import Signal
from backend.trading.planner import build_plan
from backend.trading.store import TradingStore


def signal_with_atr(atr=20.0, price=1000.0):
    return Signal(
        symbol="BTCUSDC",
        action="BUY",
        reason="Alle Kaufbedingungen erfüllt",
        candle_close_time=1,
        price=price,
        atr=atr,
    )


def test_example_build_plan_returns_200_usdc():
    plan = build_plan(
        signal_with_atr(atr=13.3333333333),
        equity=1000.0,
        free_usdc=500.0,
        open_positions=0,
    )

    assert plan.quote_amount == 200.0
    assert plan.stop_distance == 20.0
    assert plan.reward_ratio == 2.0


def test_build_plan_rejects_max_open_positions():
    plan = build_plan(
        signal_with_atr(),
        equity=1000.0,
        free_usdc=500.0,
        open_positions=3,
    )

    assert hasattr(plan, "reason")
    assert "Positionslimit" in plan.reason


def test_store_creates_spec_tables_and_records_day_start(tmp_path):
    store = TradingStore(tmp_path / "bot.db")
    mode = "paper"
    date = "2026-11-29"

    store.record_day_start(date, mode, 1000.0)
    store.record_day_start(date, mode, 900.0)

    tables = store.table_names()
    assert {"runs", "signals", "orders", "positions", "day_start"} <= set(tables)
    assert store.get_day_start(date, mode) == 1000.0


def test_build_plan_rejects_stop_below_half_percent():
    plan = build_plan(
        signal_with_atr(atr=2.0, price=1000.0),
        equity=1000.0,
        free_usdc=500.0,
        open_positions=0,
    )

    assert hasattr(plan, "reason")
    assert "unter 0,8 %" in plan.reason


def test_build_plan_rejects_stop_above_five_percent():
    plan = build_plan(
        signal_with_atr(atr=40.0, price=1000.0),
        equity=1000.0,
        free_usdc=500.0,
        open_positions=0,
    )

    assert hasattr(plan, "reason")
    assert "über 5 %" in plan.reason


def test_store_prevents_duplicate_signal(tmp_path):
    store = TradingStore(tmp_path / "bot.db")
    run_id = store.record_run("2026-11-29T10:00:00+01:00", "RUNNING", 1000.0)

    first_id = store.record_signal(run_id, "BTCUSDC", 123, "BUY", "OK", 1000.0, 20.0)
    second_id = store.record_signal(run_id, "BTCUSDC", 123, "NO_TRADE", "Duplicate", 1000.0, 20.0)

    assert first_id == second_id


def test_store_records_and_lists_open_position(tmp_path):
    store = TradingStore(tmp_path / "bot.db")
    run_id = store.record_run("2026-11-29T10:00:00+01:00", "RUNNING", 1000.0)
    signal_id = store.record_signal(run_id, "BTCUSDC", 123, "BUY", "OK", 1000.0, 20.0)

    store.record_position(
        signal_id=signal_id,
        symbol="BTCUSDC",
        mode="paper",
        state="PROTECTED",
        qty=0.2,
        entry_price=1000.0,
        stop_price=980.0,
        target_price=1040.0,
    )

    positions = store.open_positions()
    assert len(positions) == 1
    assert positions[0]["symbol"] == "BTCUSDC"
