from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from backend.hourly_trading_manager import HourlyTradingManager


def test_rsi_bearish_direction_is_not_treated_as_bullish(monkeypatch):
    calls = []

    class Engine:
        def run_analysis(self, **kwargs):
            return {
                "results": {
                    "rsi": {
                        "signals": [{"direction": "bearish", "type": "rsi_overbought"}]
                    }
                }
            }

    manager = HourlyTradingManager(analysis_engine=Engine())

    import backend.candles.manager as candle_manager

    monkeypatch.setattr(
        candle_manager,
        "update_candle_data",
        lambda symbol, timeframe: calls.append(("update", symbol, timeframe)) or {"success": True},
    )
    monkeypatch.setattr(
        candle_manager,
        "load_candles",
        lambda symbol, timeframe: calls.append(("load", symbol, timeframe)) or (
            {"candles": [{"close_time": 1}]},
            True,
        ),
    )

    result = manager.analyze_coins(["BTCUSDC"])

    assert calls[0][0] == "update"
    assert calls[1][0] == "load"
    assert result["BTCUSDC"]["signal"] == "NO_TRADE"


def test_scheduler_runs_at_full_hour_plus_sixty_seconds():
    berlin = ZoneInfo("Europe/Berlin")
    now = datetime(2026, 11, 29, 10, 17, 30, tzinfo=berlin)

    next_run = HourlyTradingManager.next_full_hour_plus_grace(now)

    assert next_run == datetime(2026, 11, 29, 11, 1, tzinfo=berlin)


def test_stop_loss_cooldown_expires_at_configured_boundary():
    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

    assert HourlyTradingManager._cooldown_active(
        (now - timedelta(hours=3)).isoformat(),
        now,
        4,
    )
    assert not HourlyTradingManager._cooldown_active(
        (now - timedelta(hours=4)).isoformat(),
        now,
        4,
    )


def test_coin_selection_uses_only_configured_symbols(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config.config, "TRADE_COINS", [])
    manager = HourlyTradingManager.__new__(HourlyTradingManager)
    manager.project_root = tmp_path
    selection_file = tmp_path / "backend" / "News_card" / "today-coins.json"
    selection_file.parent.mkdir(parents=True)
    selection_file.write_text('{"coins": [{"symbol": "ADA"}]}', encoding="utf-8")

    assert manager.load_selected_coins() == []


def test_live_mode_uses_documented_environment_variables(monkeypatch):
    from backend.config import TradingConfig

    monkeypatch.setenv("TRADING_MODE", "live")
    monkeypatch.setenv("TRADING_LIVE_CONFIRM", "yes")

    settings = TradingConfig(_env_file=None)

    assert settings.TRADING_MODE == "live"
    assert settings.TRADING_LIVE_CONFIRM == "yes"


def test_post_route_requires_api_token(monkeypatch):
    from backend import api_only

    monkeypatch.setattr(api_only.config.config, "API_TOKEN", "test-secret")

    response = api_only.app.test_client().post("/api/hourly/run")

    assert response.status_code == 401
