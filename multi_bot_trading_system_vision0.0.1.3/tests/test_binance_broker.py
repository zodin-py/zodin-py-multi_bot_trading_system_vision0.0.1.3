import ccxt
import pytest

from backend import config
from backend.services.Start_signal import RiskManager, RiskStateStore
from backend.trading.broker import BinanceBroker, BrokerError
from backend.trading.models import TradePlan


class FakeExchange:
    has = {"createMarketBuyOrderWithCost": True}

    def __init__(self):
        self.buy_calls = []
        self.oco_calls = []
        self.sell_calls = []
        self.fail_buy = None
        self.fail_oco = None
        self.fail_sell = None
        self.fail_balance_attempts = 0
        self.balance_calls = 0
        self.buy_lookup = None
        self.order_list = {
            "listStatusType": "EXECUTING",
            "orderReports": [],
        }
        self.fetched_order = None

    def set_sandbox_mode(self, enabled):
        self.sandbox = enabled

    def load_time_difference(self):
        pass

    def fetch_balance(self):
        self.balance_calls += 1
        if self.fail_balance_attempts:
            self.fail_balance_attempts -= 1
            raise ccxt.NetworkError("temporary read failure")
        return {
            "USDC": {"free": 1000.0, "total": 1000.0},
            "BTC": {"free": 0.0, "total": 0.0},
        }

    def fetch_ticker(self, symbol):
        return {"last": 1000.0}

    def load_markets(self):
        return {"BTC/USDC": {"spot": True, "active": True}}

    def create_market_buy_order_with_cost(self, symbol, cost, params):
        self.buy_calls.append((symbol, cost, params))
        if self.fail_buy:
            raise self.fail_buy
        return {
            "id": "entry-1",
            "status": "closed",
            "filled": 0.2,
            "average": 1000.0,
            "fee": {"cost": 0.001, "currency": "BTC"},
        }

    def fetch_order(self, order_id, symbol, params=None):
        if params and params.get("origClientOrderId") and self.buy_lookup is not None:
            return self.buy_lookup
        if self.fetched_order is not None:
            return self.fetched_order
        raise ccxt.OrderNotFound("order not found")

    def amount_to_precision(self, symbol, amount):
        return f"{float(amount):.6f}"

    def price_to_precision(self, symbol, price):
        return f"{float(price):.2f}"

    def private_post_orderlist_oco(self, params):
        self.oco_calls.append(params)
        if self.fail_oco:
            raise self.fail_oco
        return {
            "orderListId": 10,
            "orderReports": [
                {"type": "LIMIT_MAKER", "orderId": 11},
                {"type": "STOP_LOSS", "orderId": 12},
            ],
        }

    def create_market_sell_order(self, symbol, amount):
        self.sell_calls.append((symbol, amount))
        if self.fail_sell:
            raise self.fail_sell
        return {"id": "recovery-sell"}

    def private_get_orderlist(self, params):
        return self.order_list


@pytest.fixture
def broker_config(monkeypatch, tmp_path):
    monkeypatch.setattr(config.config, "TRADING_MODE", "testnet")
    monkeypatch.setattr(config.config, "USE_TESTNET", True)
    monkeypatch.setattr(config.config, "TRADING_LIVE_CONFIRM", "")
    monkeypatch.setattr(config.config, "BINANCE_API_KEY", "test-key")
    monkeypatch.setattr(config.config, "BINANCE_SECRET_KEY", "test-secret")
    monkeypatch.setattr(config.config, "DEFAULT_QUOTE", "USDC")
    return RiskManager(RiskStateStore(tmp_path / "risk.json"))


def test_binance_broker_uses_client_id_and_protects_actual_fill(broker_config):
    exchange = FakeExchange()
    broker = BinanceBroker(exchange=exchange, risk_manager=broker_config)

    position = broker.open_position(
        TradePlan("BTCUSDC", quote_amount=200, stop_distance=20),
        "trade-btc-1",
    )

    assert position.state == "PROTECTED"
    assert position.entry_price == 1000.0
    assert position.qty == 0.199
    assert position.stop_price == 980.0
    assert position.target_price == 1040.0
    assert exchange.buy_calls[0][2]["newClientOrderId"] == "trade-btc-1"
    assert exchange.oco_calls[0]["quantity"] == "0.199000"
    assert exchange.oco_calls[0]["belowType"] == "STOP_LOSS"


def test_ambiguous_buy_is_unknown_and_never_resent(broker_config):
    exchange = FakeExchange()
    exchange.fail_buy = ccxt.NetworkError("response lost")
    broker = BinanceBroker(exchange=exchange, risk_manager=broker_config, read_retry_delay=0)

    with pytest.raises(BrokerError) as error:
        broker.open_position(
            TradePlan("BTCUSDC", quote_amount=200, stop_distance=20),
            "trade-btc-ambiguous",
        )

    assert error.value.state == "UNKNOWN"
    assert len(exchange.buy_calls) == 1


def test_unknown_buy_is_looked_up_by_client_id_without_resend(broker_config):
    exchange = FakeExchange()
    exchange.fail_buy = ccxt.NetworkError("response lost")
    exchange.buy_lookup = {
        "id": "entry-1",
        "status": "closed",
        "filled": 0.2,
        "average": 1000.0,
        "fee": {"cost": 0.001, "currency": "BTC"},
    }
    broker = BinanceBroker(exchange=exchange, risk_manager=broker_config, read_retry_delay=0)

    position = broker.open_position(
        TradePlan("BTCUSDC", quote_amount=200, stop_distance=20),
        "trade-btc-reconciled",
    )

    assert position.state == "PROTECTED"
    assert len(exchange.buy_calls) == 1


def test_sync_closes_a_filled_oco_leg(broker_config):
    exchange = FakeExchange()
    broker = BinanceBroker(exchange=exchange, risk_manager=broker_config)
    position = broker.open_position(
        TradePlan("BTCUSDC", quote_amount=200, stop_distance=20),
        "trade-btc-close",
    )
    exchange.order_list = {
        "listStatusType": "ALL_DONE",
        "orderReports": [{"orderId": 11, "status": "FILLED"}],
    }
    exchange.fetched_order = {"average": 1040.0, "filled": 0.199}

    closed = broker.sync_position(position)

    assert closed.state == "CLOSED"
    assert closed.exit_price == 1040.0
    assert closed.pnl == pytest.approx(7.96)
    assert closed.close_reason == "TAKE_PROFIT"


def test_balance_reads_retry_three_attempts(broker_config):
    exchange = FakeExchange()
    exchange.fail_balance_attempts = 2
    broker = BinanceBroker(exchange=exchange, risk_manager=broker_config, read_retry_delay=0)

    assert broker.free_usdc() == 1000.0
    assert exchange.balance_calls == 3


def test_binance_broker_reloads_stored_positions(broker_config, tmp_path):
    from backend.trading.store import TradingStore

    store = TradingStore(tmp_path / "bot.db")
    run_id = store.record_run("2026-11-29T10:00:00+01:00", "RUNNING", 1000)
    signal_id = store.record_signal(run_id, "BTCUSDC", 123, "BUY", "OK", 1000, 20)
    store.record_position(
        signal_id=signal_id,
        symbol="BTCUSDC",
        mode="testnet",
        state="PROTECTED",
        qty=0.2,
        entry_price=1000,
        stop_price=980,
        target_price=1040,
        client_order_id="testnet-btc-1",
        entry_order_id="entry-1",
        oco_order_id="10",
        take_profit_order_id="11",
        stop_loss_order_id="12",
    )
    broker = BinanceBroker(
        exchange=FakeExchange(),
        risk_manager=broker_config,
        trading_store=store,
    )

    positions = broker.open_positions()

    assert len(positions) == 1
    assert positions[0].client_order_id == "testnet-btc-1"
    assert positions[0].oco_order_id == "10"


def test_live_mode_uses_live_endpoint_when_explicitly_confirmed(monkeypatch, broker_config):
    monkeypatch.setattr(config.config, "TRADING_MODE", "live")
    monkeypatch.setattr(config.config, "USE_TESTNET", False)
    monkeypatch.setattr(config.config, "TRADING_LIVE_CONFIRM", "yes")

    exchange = FakeExchange()
    broker = BinanceBroker(exchange=exchange, risk_manager=broker_config)
    position = broker.open_position(
        TradePlan("BTCUSDC", quote_amount=200, stop_distance=20),
        "trade-live-confirmed",
    )

    assert broker.mode == "live"
    assert exchange.sandbox is False
    assert position.state == "PROTECTED"
    assert len(exchange.buy_calls) == 1


def test_oco_failure_attempts_immediate_market_close(broker_config):
    exchange = FakeExchange()
    exchange.fail_oco = ccxt.InvalidOrder("OCO rejected")
    broker = BinanceBroker(exchange=exchange, risk_manager=broker_config, read_retry_delay=0)

    with pytest.raises(BrokerError) as error:
        broker.open_position(
            TradePlan("BTCUSDC", quote_amount=200, stop_distance=20),
            "trade-btc-oco-fail",
        )

    assert error.value.state == "FAILED"
    assert exchange.sell_calls == [("BTC/USDC", 0.199)]


def test_failed_recovery_sets_manual_stop(broker_config):
    exchange = FakeExchange()
    exchange.fail_oco = ccxt.InvalidOrder("OCO rejected")
    exchange.fail_sell = ccxt.NetworkError("close rejected")
    broker = BinanceBroker(exchange=exchange, risk_manager=broker_config, read_retry_delay=0)

    with pytest.raises(BrokerError) as error:
        broker.open_position(
            TradePlan("BTCUSDC", quote_amount=200, stop_distance=20),
            "trade-btc-no-recovery",
        )

    assert error.value.state == "UNKNOWN"
    assert broker.risk_manager.state_store.load()["manual_stop"] is True


def test_ambiguous_oco_is_reconciled_without_duplicate_market_sell(broker_config):
    exchange = FakeExchange()
    exchange.fail_oco = ccxt.NetworkError("response lost")
    exchange.order_list = {
        "orderListId": 10,
        "orderReports": [
            {"type": "LIMIT_MAKER", "orderId": 11},
            {"type": "STOP_LOSS", "orderId": 12},
        ],
    }
    broker = BinanceBroker(exchange=exchange, risk_manager=broker_config, read_retry_delay=0)

    position = broker.open_position(
        TradePlan("BTCUSDC", quote_amount=200, stop_distance=20),
        "trade-btc-oco-reconciled",
    )

    assert position.state == "PROTECTED"
    assert position.oco_order_id == "10"
    assert exchange.sell_calls == []


def test_unconfirmed_oco_outcome_stops_without_duplicate_market_sell(broker_config):
    exchange = FakeExchange()
    exchange.fail_oco = ccxt.NetworkError("response lost")
    broker = BinanceBroker(exchange=exchange, risk_manager=broker_config, read_retry_delay=0)

    with pytest.raises(BrokerError) as error:
        broker.open_position(
            TradePlan("BTCUSDC", quote_amount=200, stop_distance=20),
            "trade-btc-oco-unknown",
        )

    assert error.value.state == "UNKNOWN"
    assert exchange.sell_calls == []
    assert broker.risk_manager.state_store.load()["manual_stop"] is True


def test_live_mode_requires_explicit_confirmation(monkeypatch, broker_config):
    monkeypatch.setattr(config.config, "TRADING_MODE", "live")
    monkeypatch.setattr(config.config, "USE_TESTNET", False)
    monkeypatch.setattr(config.config, "TRADING_LIVE_CONFIRM", "")
    monkeypatch.setattr(config.config, "BINANCE_API_KEY", "test-key")
    monkeypatch.setattr(config.config, "BINANCE_SECRET_KEY", "test-secret")

    with pytest.raises(ValueError, match="TRADING_LIVE_CONFIRM"):
        BinanceBroker(exchange=FakeExchange())
