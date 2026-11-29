from datetime import datetime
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


def test_post_route_requires_api_token(monkeypatch):
    from backend import api_only

    monkeypatch.setattr(api_only.config.config, "API_TOKEN", "test-secret")

    response = api_only.app.test_client().post("/api/hourly/run")

    assert response.status_code == 401
