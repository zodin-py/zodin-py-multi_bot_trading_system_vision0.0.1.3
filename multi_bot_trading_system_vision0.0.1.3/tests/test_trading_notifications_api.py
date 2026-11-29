from backend.hourly_trading_manager import HourlyTradingManager
from backend.trading.broker import PaperBroker
from backend.trading.notifier import TelegramNotifier
from backend.trading.store import TradingStore


class RecordingNotifier:
    def __init__(self):
        self.messages = []

    def send(self, message):
        self.messages.append(message)


def test_paper_run_failure_sends_telegram_notification(tmp_path, monkeypatch):
    import backend.candles.manager as candle_manager
    from backend import config

    notifier = RecordingNotifier()
    store = TradingStore(tmp_path / "bot.db")
    manager = HourlyTradingManager(
        wallet_service=object(),
        trade_history_service=object(),
        broker=PaperBroker(),
        trading_store=store,
        notifier=notifier,
        log_path=tmp_path / "hourly.jsonl",
    )
    manager.load_selected_coins = lambda: ["BTCUSDC"]
    monkeypatch.setattr(config.config, "TRADING_MODE", "paper")

    def fail_update(*args, **kwargs):
        raise RuntimeError("market data unavailable")

    monkeypatch.setattr(candle_manager, "update_candle_data", fail_update)

    result = manager.run_once()

    assert result["errors"]
    assert len(notifier.messages) == 1
    assert "BTCUSDC" in notifier.messages[0]
    assert "market data unavailable" in notifier.messages[0]


def test_bot_status_and_positions_routes_report_store_data(tmp_path, monkeypatch):
    from backend import api_only, config
    from backend.trading.store import TradingStore

    store = TradingStore(tmp_path / "bot.db")
    run_id = store.record_run("2026-11-29T10:00:00+01:00", "RUNNING", 1000)
    signal_id = store.record_signal(run_id, "BTCUSDC", 123, "NO_TRADE", "Trend", 100, None)
    store.record_position(
        signal_id, "BTCUSDC", "paper", "OPEN", 0.1, 100, 98, 104
    )
    manager = api_only.hourly_trading_manager
    old_store = manager.trading_store
    manager.trading_store = store
    monkeypatch.setattr(config.config, "API_TOKEN", "test-token")
    try:
        client = api_only.app.test_client()
        status = client.get("/api/bot/status")
        runs = client.get("/api/bot/runs")
        positions = client.get("/api/positions")
    finally:
        manager.trading_store = old_store

    assert status.status_code == 200
    assert status.get_json()["mode"] == "paper"
    assert runs.get_json()["runs"][0]["id"] == run_id
    assert positions.get_json()["positions"][0]["symbol"] == "BTCUSDC"


def test_telegram_notifier_rejects_missing_credentials(monkeypatch):
    from backend import config

    monkeypatch.setattr(config.config, "TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setattr(config.config, "TELEGRAM_CHAT_ID", "")

    try:
        TelegramNotifier().send("test")
    except ValueError as error:
        assert "Telegram" in str(error)
    else:
        raise AssertionError("Expected missing Telegram credentials")


def test_telegram_notifier_posts_to_bot_api(monkeypatch):
    import json
    from backend import config
    from backend.trading import notifier

    monkeypatch.setattr(config.config, "TELEGRAM_BOT_TOKEN", "bot-token")
    monkeypatch.setattr(config.config, "TELEGRAM_CHAT_ID", "chat-1")
    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"ok": true}'

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data)
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr(notifier.urllib.request, "urlopen", fake_urlopen)

    TelegramNotifier().send("test message")

    assert captured["url"].endswith("/botbot-token/sendMessage")
    assert captured["body"] == {"chat_id": "chat-1", "text": "test message"}
