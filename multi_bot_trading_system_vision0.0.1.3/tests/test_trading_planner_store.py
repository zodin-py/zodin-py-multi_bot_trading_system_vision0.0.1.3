import sqlite3

import pytest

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


def test_build_plan_rejects_existing_coin_position_and_stop_loss_cooldown():
    existing = build_plan(
        signal_with_atr(),
        equity=1000.0,
        free_usdc=500.0,
        open_positions=1,
        symbol_already_open=True,
    )
    cooldown = build_plan(
        signal_with_atr(),
        equity=1000.0,
        free_usdc=500.0,
        open_positions=0,
        cooldown_active=True,
    )

    assert "offene Position" in existing.reason
    assert "Cooldown" in cooldown.reason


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


def test_store_isolates_signals_by_trading_mode(tmp_path):
    store = TradingStore(tmp_path / "bot.db")
    run_id = store.record_run("2026-11-29T10:00:00+01:00", "RUNNING", 1000.0)

    paper_signal = store.record_signal(run_id, "BTCUSDC", 123, "BUY", "A", 1000, 20)
    testnet_signal = store.record_signal(
        run_id, "BTCUSDC", 123, "BUY", "A", 1000, 20, mode="testnet"
    )

    assert paper_signal != testnet_signal


def test_store_migrates_existing_signal_table_to_mode_scoped_keys(tmp_path):
    database = tmp_path / "legacy.db"
    with sqlite3.connect(database) as connection:
        connection.execute("""
            CREATE TABLE signals (
                id INTEGER PRIMARY KEY,
                run_id INTEGER,
                symbol TEXT,
                candle_close_time INTEGER,
                action TEXT,
                reason TEXT,
                price REAL,
                atr REAL,
                UNIQUE(symbol, candle_close_time)
            )
        """)
        connection.execute(
            "INSERT INTO signals VALUES (1, 1, 'BTCUSDC', 123, 'BUY', 'Legacy', 1000, 20)"
        )

    store = TradingStore(database)
    with store._connect() as connection:
        migrated = connection.execute(
            "SELECT mode, final_action, final_reason FROM signals WHERE id = 1"
        ).fetchone()

    assert tuple(migrated) == ("paper", "BUY", "Legacy")


def test_store_persists_final_decision_and_exit_reason(tmp_path):
    store = TradingStore(tmp_path / "bot.db")
    run_id = store.record_run("2026-11-29T10:00:00+01:00", "RUNNING", 1000.0)
    signal_id = store.record_signal(run_id, "BTCUSDC", 123, "BUY", "Strategy", 1000, 20)
    store.finalize_signal(signal_id, "NO_TRADE", "Cooldown")

    with store._connect() as connection:
        signal = connection.execute(
            "SELECT final_action, final_reason FROM signals WHERE id = ?",
            (signal_id,),
        ).fetchone()
    assert signal["final_action"] == "NO_TRADE"
    assert signal["final_reason"] == "Cooldown"

    store.record_position(
        signal_id=signal_id,
        symbol="BTCUSDC",
        mode="paper",
        state="CLOSED",
        qty=0.2,
        entry_price=1000,
        stop_price=980,
        target_price=1040,
        closed_at="2026-11-29T10:30:00+00:00",
        close_reason="STOP_LOSS",
    )
    assert store.last_stop_loss_close("BTCUSDC", "paper") == "2026-11-29T10:30:00+00:00"


def test_store_allows_only_one_active_position_per_symbol_and_mode(tmp_path):
    store = TradingStore(tmp_path / "bot.db")
    run_id = store.record_run("2026-11-29T10:00:00+01:00", "RUNNING", 1000.0)
    first_signal = store.record_signal(run_id, "BTCUSDC", 123, "BUY", "A", 1000, 20)
    second_signal = store.record_signal(run_id, "BTCUSDC", 456, "BUY", "B", 1000, 20)

    position_id = store.reserve_position(
        first_signal, "BTCUSDC", "paper", 1000, 980, 1040, "now", "paper-order-1"
    )
    assert position_id is not None
    assert store.reserve_position(
        first_signal, "BTCUSDC", "paper", 1000, 980, 1040, "now", "paper-order-1"
    ) is None
    with pytest.raises(sqlite3.IntegrityError):
        store.reserve_position(
            second_signal, "BTCUSDC", "paper", 1000, 980, 1040, "now", "paper-order-2"
        )
    testnet_reservation = store.reserve_position(
        second_signal, "BTCUSDC", "testnet", 1000, 980, 1040, "now", "testnet-order-1"
    )
    assert testnet_reservation is not None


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
