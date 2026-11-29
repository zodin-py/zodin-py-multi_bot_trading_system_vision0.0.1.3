from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from typing import Any, Protocol

import ccxt

from backend import config
from backend.services.Start_signal import RiskManager
from backend.services.trade_execution_service import TradeExecutionService
from backend.services.wallet_service import WalletService
from backend.trading.models import Position, TradePlan


class Broker(Protocol):
    def equity(self) -> float: ...
    def free_usdc(self) -> float: ...
    def open_position(self, plan: TradePlan, client_order_id: str, **kwargs: Any) -> Position: ...
    def sync_position(
        self, position: Position, candle: dict[str, Any] | None = None
    ) -> Position: ...


class BrokerError(RuntimeError):
    def __init__(self, message: str, state: str) -> None:
        super().__init__(message)
        self.state = state


class PaperBroker:
    commission = 0.001
    slippage = 0.0005

    def __init__(
        self,
        initial_equity: float = 1000.0,
        price_provider=None,
        trading_store: Any = None,
    ) -> None:
        self._initial_equity = float(initial_equity)
        self._equity = float(initial_equity)
        self._free_usdc = float(initial_equity)
        self._positions: dict[str, Position] = {}
        self.price_provider = price_provider
        self.trading_store = trading_store
        self._restored = False

    def _restore(self) -> None:
        if self._restored or self.trading_store is None:
            return
        self._restored = True
        rows = self.trading_store.paper_positions()
        fees = self.trading_store.paper_entry_fees()
        realized = 0.0
        open_notional = 0.0
        entry_fees = 0.0
        for row in rows:
            fee = fees.get(int(row["id"]), 0.0)
            entry_fees += fee
            if row["state"] == "CLOSED":
                realized += float(row.get("pnl") or 0)
            elif row["state"] in {"PENDING", "OPEN", "PROTECTED", "UNKNOWN"}:
                open_notional += float(row.get("qty") or 0) * float(row.get("entry_price") or 0)
                client_order_id = row.get("client_order_id") or ""
                if client_order_id:
                    self._positions[client_order_id] = Position(
                        id=int(row["id"]),
                        signal_id=int(row["signal_id"]),
                        symbol=str(row["symbol"]),
                        mode="paper",
                        state=str(row["state"]),
                        qty=float(row.get("qty") or 0),
                        entry_price=float(row.get("entry_price") or 0),
                        stop_price=float(row.get("stop_price") or 0),
                        target_price=float(row.get("target_price") or 0),
                        exit_price=row.get("exit_price"),
                        pnl=float(row.get("pnl") or 0),
                        opened_at=str(row.get("opened_at") or ""),
                        closed_at=row.get("closed_at"),
                        client_order_id=client_order_id,
                    )
        self._free_usdc = self._initial_equity + realized - entry_fees - open_notional
        self._equity = self._initial_equity + realized - entry_fees

    def equity(self) -> float:
        self._restore()
        equity = self._equity
        for position in self._positions.values():
            if position.state not in {"PENDING", "OPEN", "PROTECTED", "UNKNOWN"} or position.qty <= 0:
                continue
            market_price = self._market_price(position.symbol)
            exit_price = market_price * (1 - self.slippage)
            exit_proceeds = position.qty * exit_price
            entry_notional = position.qty * position.entry_price
            equity += exit_proceeds - entry_notional - exit_proceeds * self.commission
        return round(equity, 8)

    def free_usdc(self) -> float:
        self._restore()
        return round(self._free_usdc, 8)

    def open_position(
        self,
        plan: TradePlan,
        client_order_id: str,
        **kwargs: Any,
    ) -> Position:
        self._restore()
        if not 0 < plan.quote_amount <= self._free_usdc:
            raise ValueError("Insufficient paper USDC")

        market_price = kwargs.get("market_price")
        if market_price is None:
            market_price = self._market_price(plan.symbol)
        price = float(market_price)
        entry_price = price * (1 + self.slippage)
        qty = plan.quote_amount / entry_price
        fee = plan.quote_amount * self.commission
        cost = plan.quote_amount + fee
        if cost > self._free_usdc:
            raise ValueError("Insufficient paper USDC including fee")

        self._free_usdc -= cost
        self._equity -= fee
        stop_price = entry_price - plan.stop_distance
        target_price = entry_price + plan.reward_ratio * plan.stop_distance
        position = Position(
            id=len(self._positions) + 1,
            signal_id=int(kwargs.get("signal_id", len(self._positions) + 1)),
            symbol=plan.symbol,
            mode="paper",
            state="PROTECTED",
            qty=qty,
            entry_price=entry_price,
            stop_price=stop_price,
            target_price=target_price,
            opened_at=datetime.now(timezone.utc).isoformat(),
            client_order_id=client_order_id,
        )
        self._positions[client_order_id] = position
        return position

    def _market_price(self, symbol: str) -> float:
        price_provider = self.price_provider
        if price_provider is None:
            from backend.services.price_service import PriceService
            price_provider = PriceService.get_price_sync
        price_data = price_provider(symbol)
        market_price = price_data.get("price") if isinstance(price_data, dict) else None
        try:
            price = float(market_price)
        except (TypeError, ValueError) as error:
            raise ValueError(f"Paper market price is unavailable for {symbol}") from error
        if not math.isfinite(price) or price <= 0:
            raise ValueError(f"Paper market price is invalid for {symbol}")
        return price

    def sync_position(
        self,
        position: Position,
        candle: dict[str, Any] | None = None,
    ) -> Position:
        if position.state not in {"OPEN", "PROTECTED", "UNKNOWN"}:
            return position

        if candle is None:
            return Position(**{**position.__dict__, "state": "UNKNOWN"})

        high = float(candle["high"])
        low = float(candle["low"])
        exit_price = None
        if low <= position.stop_price:
            exit_price = position.stop_price
        elif high >= position.target_price:
            exit_price = position.target_price

        if exit_price is None:
            return Position(**{**position.__dict__, "state": "PROTECTED"})

        exit_fill = exit_price * (1 - self.slippage)
        proceeds = position.qty * exit_fill
        fee = proceeds * self.commission
        pnl = (proceeds - fee) - (position.entry_price * position.qty)
        self._free_usdc += proceeds - fee
        self._equity += pnl
        closed = Position(
            **{
                **position.__dict__,
                "state": "CLOSED",
                "exit_price": exit_fill,
                "pnl": pnl,
                "closed_at": datetime.now(timezone.utc).isoformat(),
                "close_reason": "STOP_LOSS" if low <= position.stop_price else "TAKE_PROFIT",
            }
        )
        self._positions[position.client_order_id] = closed
        return closed

    def open_positions(self) -> list[Position]:
        self._restore()
        return [
            position for position in self._positions.values()
            if position.state in {"PENDING", "OPEN", "PROTECTED", "UNKNOWN"}
        ]


class BinanceBroker:
    def __init__(
        self,
        exchange: Any = None,
        risk_manager: RiskManager | None = None,
        trading_store: Any = None,
        read_retry_delay: float = 1.0,
    ) -> None:
        self.mode = str(getattr(config.config, "TRADING_MODE", "paper")).lower()
        use_testnet = bool(getattr(config.config, "USE_TESTNET", True))
        if self.mode not in {"testnet", "live"}:
            raise ValueError("BinanceBroker requires TRADING_MODE=testnet or live")
        if (self.mode == "testnet") != use_testnet:
            raise ValueError("TRADING_MODE and USE_TESTNET do not match")
        if self.mode == "live" and str(
            getattr(config.config, "TRADING_LIVE_CONFIRM", "")
        ).lower() != "yes":
            raise ValueError("Live trading requires TRADING_LIVE_CONFIRM=yes")
        if str(getattr(config.config, "DEFAULT_QUOTE", "USDC")).upper() != "USDC":
            raise ValueError("BinanceBroker only supports USDC-quoted pairs")
        if not config.config.BINANCE_API_KEY or not config.config.BINANCE_SECRET_KEY:
            raise ValueError("Binance API keys are required for BinanceBroker")

        self.exchange = exchange or WalletService().exchange
        self.exchange.set_sandbox_mode(use_testnet)
        self.risk_manager = risk_manager or RiskManager()
        self.trading_store = trading_store
        self.read_retry_delay = max(0.0, read_retry_delay)
        self._positions: dict[str, Position] = {}

    def _read(self, operation, *args, **kwargs):
        last_error = None
        for attempt in range(3):
            try:
                return operation(*args, **kwargs)
            except Exception as error:
                last_error = error
                if attempt < 2 and self.read_retry_delay:
                    time.sleep(self.read_retry_delay * (attempt + 1))
        raise BrokerError(f"Binance read failed after 3 attempts: {last_error}", "UNKNOWN") from last_error

    def _balance(self) -> dict[str, Any]:
        try:
            self._read(self.exchange.load_time_difference)
            value = self._read(self.exchange.fetch_balance)
        except AttributeError as error:
            raise BrokerError("Binance balance API is unavailable", "UNKNOWN") from error
        if not isinstance(value, dict):
            raise BrokerError("Binance returned an invalid balance", "UNKNOWN")
        return value

    def free_usdc(self) -> float:
        balance = self._balance()
        quote = balance.get("USDC", {})
        try:
            free = float(quote.get("free", 0)) if isinstance(quote, dict) else 0.0
        except (TypeError, ValueError) as error:
            raise BrokerError("Binance returned an invalid USDC balance", "UNKNOWN") from error
        if not math.isfinite(free) or free < 0:
            raise BrokerError("Binance returned an invalid USDC balance", "UNKNOWN")
        return free

    def equity(self) -> float:
        balance = self._balance()
        quote = balance.get("USDC", {})
        try:
            total = float(quote.get("total", quote.get("free", 0))) if isinstance(quote, dict) else 0.0
        except (TypeError, ValueError) as error:
            raise BrokerError("Binance returned an invalid USDC equity", "UNKNOWN") from error

        symbols = getattr(config.config, "TRADE_COINS", [])
        for configured_symbol in symbols:
            symbol = str(configured_symbol).upper()
            if not symbol.endswith("USDC"):
                continue
            asset = symbol[:-4]
            asset_balance = balance.get(asset, {})
            try:
                amount = float(asset_balance.get("total", asset_balance.get("free", 0)))
            except (TypeError, ValueError) as error:
                raise BrokerError(f"Binance returned an invalid {asset} balance", "UNKNOWN") from error
            if amount <= 0:
                continue
            ticker = self._read(self.exchange.fetch_ticker, f"{asset}/USDC")
            price = ticker.get("last") if isinstance(ticker, dict) else None
            try:
                total += amount * float(price)
            except (TypeError, ValueError) as error:
                raise BrokerError(f"Could not value {asset} balance in USDC", "UNKNOWN") from error
        if not math.isfinite(total) or total < 0:
            raise BrokerError("Binance returned an invalid account equity", "UNKNOWN")
        return total

    def open_position(self, plan: TradePlan, client_order_id: str, **kwargs: Any) -> Position:
        quote = str(getattr(config.config, "DEFAULT_QUOTE", "USDC")).upper()
        compact_symbol = plan.symbol.upper().replace("/", "")
        if not compact_symbol.endswith(quote):
            raise BrokerError(f"Trading pair must be quoted in {quote}", "FAILED")
        base = compact_symbol[:-len(quote)]
        symbol = f"{base}/{quote}"
        if plan.quote_amount > self.free_usdc():
            raise BrokerError(f"Insufficient free {quote} balance", "FAILED")

        markets = self._read(self.exchange.load_markets)
        market = markets.get(symbol) if isinstance(markets, dict) else None
        if not isinstance(market, dict) or market.get("spot") is False:
            raise BrokerError(f"Spot market {symbol} is unavailable", "FAILED")

        ticker = self._read(self.exchange.fetch_ticker, symbol)
        try:
            current_price = float(ticker["last"])
        except (KeyError, TypeError, ValueError) as error:
            raise BrokerError("Could not read current Binance price", "UNKNOWN") from error
        if not math.isfinite(current_price) or current_price <= 0:
            raise BrokerError("Could not read current Binance price", "UNKNOWN")

        if not self.exchange.has.get("createMarketBuyOrderWithCost"):
            raise BrokerError("Quote-cost market buy is not supported", "FAILED")

        try:
            order = self.exchange.create_market_buy_order_with_cost(
                symbol,
                plan.quote_amount,
                {"newClientOrderId": client_order_id},
            )
        except Exception as error:
            try:
                order = self._read(
                    self.exchange.fetch_order,
                    client_order_id,
                    symbol,
                    {"origClientOrderId": client_order_id},
                )
            except Exception as lookup_error:
                raise BrokerError(
                    "Market-buy outcome is unknown; reconcile using client_order_id before retrying",
                    "UNKNOWN",
                ) from lookup_error
            if not isinstance(order, dict) or str(order.get("status", "")).lower() != "closed":
                raise BrokerError(
                    "Market-buy outcome is not confirmed; reconcile before retrying",
                    "UNKNOWN",
                ) from error

        if not isinstance(order, dict):
            raise BrokerError(
                "Market-buy response is unknown; reconcile before retrying",
                "UNKNOWN",
            )
        filled = order.get("filled")
        if filled is None and order.get("status") == "closed":
            filled = order.get("amount")
        try:
            filled_qty_text = self.exchange.amount_to_precision(symbol, filled)
            filled_qty = float(filled_qty_text)
        except (TypeError, ValueError, ccxt.BaseError) as error:
            raise BrokerError("Filled quantity is unknown; reconcile before retrying", "UNKNOWN") from error
        base_fee = TradeExecutionService._fee_in_currency(order, base)
        if base_fee is not None:
            filled_qty_text = self.exchange.amount_to_precision(symbol, filled_qty - base_fee)
            filled_qty = float(filled_qty_text)
        if not math.isfinite(filled_qty) or filled_qty <= 0:
            raise BrokerError("Market buy was not confirmed filled", "UNKNOWN")

        try:
            entry_price = float(order.get("average") or order.get("price") or 0)
        except (TypeError, ValueError) as error:
            raise BrokerError("Actual fill price is unavailable", "UNKNOWN") from error
        if entry_price <= 0 or not math.isfinite(entry_price):
            cost = order.get("cost")
            try:
                entry_price = float(cost) / float(filled)
            except (TypeError, ValueError, ZeroDivisionError) as error:
                raise BrokerError("Actual fill price is unavailable", "UNKNOWN") from error

        stop_price = entry_price - plan.stop_distance
        target_price = entry_price + plan.reward_ratio * plan.stop_distance
        try:
            oco, stop_price_text, target_price_text = self._place_oco(
                symbol, compact_symbol, filled_qty_text, stop_price,
                target_price, client_order_id,
            )
        except Exception as oco_error:
            if isinstance(oco_error, ccxt.NetworkError):
                oco = self._lookup_oco(client_order_id)
                if oco is None:
                    self.risk_manager.manual_stop(
                        "OCO placement outcome is unknown; reconcile before trading"
                    )
                    raise BrokerError(
                        "OCO placement outcome is unknown; position requires reconciliation",
                        "UNKNOWN",
                    ) from oco_error
                stop_price_text = self.exchange.price_to_precision(symbol, stop_price)
                target_price_text = self.exchange.price_to_precision(symbol, target_price)
            else:
                try:
                    self.exchange.create_market_sell_order(symbol, filled_qty)
                except Exception as close_error:
                    self.risk_manager.manual_stop(
                        "OCO placement and emergency market close both failed"
                    )
                    raise BrokerError(
                        "Position is unprotected; manual recovery required",
                        "UNKNOWN",
                    ) from close_error
                raise BrokerError(
                    "OCO placement failed; position was closed with market sell",
                    "FAILED",
                ) from oco_error

        reports = oco.get("orderReports") or []
        take_profit_id = next(
            (str(item["orderId"]) for item in reports
             if item.get("type") == "LIMIT_MAKER" and item.get("orderId") is not None),
            None,
        )
        stop_loss_id = next(
            (str(item["orderId"]) for item in reports
             if item.get("type") == "STOP_LOSS" and item.get("orderId") is not None),
            None,
        )
        if not take_profit_id or not stop_loss_id:
            self.risk_manager.manual_stop(
                "Binance OCO response did not confirm both protective legs"
            )
            raise BrokerError("OCO response did not confirm both protective legs", "UNKNOWN")

        position = Position(
            id=0,
            signal_id=int(kwargs.get("signal_id", 0)),
            symbol=plan.symbol,
            mode=self.mode,
            state="PROTECTED",
            qty=filled_qty,
            entry_price=entry_price,
            stop_price=float(stop_price_text),
            target_price=float(target_price_text),
            opened_at=datetime.now(timezone.utc).isoformat(),
            client_order_id=client_order_id,
            entry_order_id=str(order.get("id")) if order.get("id") is not None else None,
            oco_order_id=str(oco.get("orderListId")) if oco.get("orderListId") is not None else None,
            take_profit_order_id=take_profit_id,
            stop_loss_order_id=stop_loss_id,
        )
        self._positions[client_order_id] = position
        return position

    def _lookup_oco(self, client_order_id: str) -> dict[str, Any] | None:
        get_order_list = getattr(self.exchange, "private_get_orderlist", None)
        if get_order_list is None:
            return None
        try:
            order_list = self._read(
                get_order_list,
                {"origClientOrderId": f"{client_order_id}-oco"},
            )
        except BrokerError:
            return None
        if not isinstance(order_list, dict):
            return None
        reports = order_list.get("orderReports") or []
        has_tp = any(item.get("type") == "LIMIT_MAKER" for item in reports)
        has_sl = any(item.get("type") == "STOP_LOSS" for item in reports)
        return order_list if has_tp and has_sl else None

    def _place_oco(
        self,
        symbol: str,
        compact_symbol: str,
        quantity: str,
        stop_price: float,
        target_price: float,
        client_order_id: str,
    ) -> tuple[dict[str, Any], str, str]:
        stop_price_text = self.exchange.price_to_precision(symbol, stop_price)
        target_price_text = self.exchange.price_to_precision(symbol, target_price)
        create_oco = getattr(self.exchange, "private_post_orderlist_oco", None)
        if create_oco is None:
            raise RuntimeError("Binance OCO endpoint is unavailable")
        oco = create_oco({
            "symbol": compact_symbol,
            "side": "SELL",
            "quantity": str(quantity),
            "aboveType": "LIMIT_MAKER",
            "abovePrice": target_price_text,
            "belowType": "STOP_LOSS",
            "belowStopPrice": stop_price_text,
            "listClientOrderId": f"{client_order_id}-oco",
        })
        if not isinstance(oco, dict):
            raise RuntimeError("Binance returned an invalid OCO response")
        return oco, stop_price_text, target_price_text

    def sync_position(
        self,
        position: Position,
        candle: dict[str, Any] | None = None,
    ) -> Position:
        if position.state not in {"PENDING", "OPEN", "PROTECTED", "UNKNOWN"}:
            return position
        if not position.oco_order_id:
            return self._reconcile_unprotected(position)

        fetch_order_list = getattr(self.exchange, "private_get_orderlist", None)
        if fetch_order_list is None:
            return Position(**{**position.__dict__, "state": "UNKNOWN"})
        try:
            order_list = self._read(
                fetch_order_list,
                {"orderListId": position.oco_order_id},
            )
        except BrokerError:
            return Position(**{**position.__dict__, "state": "UNKNOWN"})

        status = str(order_list.get("listStatusType", "")).upper()
        if status not in {"ALL_DONE", "EXEC_STARTED"}:
            return Position(**{**position.__dict__, "state": "PROTECTED"})

        reports = order_list.get("orderReports") or []
        filled_report = next(
            (item for item in reports if str(item.get("status", "")).upper() == "FILLED"),
            None,
        )
        if filled_report is None:
            return Position(**{**position.__dict__, "state": "UNKNOWN"})

        order_id = filled_report.get("orderId")
        try:
            filled_order = self._read(self.exchange.fetch_order, str(order_id), position.symbol.replace("USDC", "/USDC"))
            exit_price = float(
                filled_order.get("average")
                or filled_order.get("price")
                or filled_report.get("price")
            )
            filled_qty = float(filled_order.get("filled") or position.qty)
        except (BrokerError, TypeError, ValueError) as error:
            return Position(**{**position.__dict__, "state": "UNKNOWN"})

        pnl = filled_qty * (exit_price - position.entry_price)
        closed = Position(
            **{
                **position.__dict__,
                "state": "CLOSED",
                "exit_price": exit_price,
                "pnl": pnl,
                "closed_at": datetime.now(timezone.utc).isoformat(),
                "close_reason": self._oco_close_reason(filled_report, position),
            }
        )
        self._positions[position.client_order_id] = closed
        return closed

    @staticmethod
    def _oco_close_reason(
        report: dict[str, Any],
        position: Position,
    ) -> str | None:
        order_id = str(report.get("orderId", ""))
        order_type = str(report.get("type", "")).upper()
        if order_id == position.stop_loss_order_id or "STOP_LOSS" in order_type:
            return "STOP_LOSS"
        if order_id == position.take_profit_order_id or order_type == "LIMIT_MAKER":
            return "TAKE_PROFIT"
        return None

    def _reconcile_unprotected(self, position: Position) -> Position:
        if not position.client_order_id:
            return Position(**{**position.__dict__, "state": "UNKNOWN"})
        symbol = position.symbol.replace("USDC", "/USDC")
        try:
            order = self._read(
                self.exchange.fetch_order,
                position.client_order_id,
                symbol,
                {"origClientOrderId": position.client_order_id},
            )
        except (BrokerError, AttributeError):
            return Position(**{**position.__dict__, "state": "UNKNOWN"})
        if not isinstance(order, dict) or str(order.get("status", "")).lower() != "closed":
            return Position(**{**position.__dict__, "state": "UNKNOWN"})

        filled = order.get("filled") or order.get("amount")
        try:
            qty_text = self.exchange.amount_to_precision(symbol, filled)
            qty = float(qty_text)
            fee = TradeExecutionService._fee_in_currency(
                order,
                position.symbol.upper().replace("USDC", ""),
            )
            if fee is not None:
                qty_text = self.exchange.amount_to_precision(symbol, qty - fee)
                qty = float(qty_text)
            entry_price = float(order.get("average") or order.get("price"))
        except (TypeError, ValueError, ccxt.BaseError):
            return Position(**{**position.__dict__, "state": "UNKNOWN"})
        if qty <= 0 or entry_price <= 0:
            return Position(**{**position.__dict__, "state": "UNKNOWN"})

        distance = position.entry_price - position.stop_price
        if distance <= 0:
            return Position(**{**position.__dict__, "state": "UNKNOWN"})
        stop_price = entry_price - distance
        target_price = entry_price + 2 * distance
        compact_symbol = position.symbol.upper().replace("/", "")
        try:
            oco, stop_text, target_text = self._place_oco(
                symbol, compact_symbol, qty_text, stop_price, target_price,
                position.client_order_id,
            )
        except Exception as oco_error:
            try:
                self.exchange.create_market_sell_order(symbol, qty)
            except Exception as close_error:
                self.risk_manager.manual_stop(
                    "OCO placement and emergency market close both failed during reconciliation"
                )
                raise BrokerError("Unprotected position requires manual recovery", "UNKNOWN") from close_error
            raise BrokerError("OCO placement failed; position was closed", "FAILED") from oco_error

        reports = oco.get("orderReports") or []
        tp_id = next(
            (str(item["orderId"]) for item in reports
             if item.get("type") == "LIMIT_MAKER" and item.get("orderId") is not None),
            None,
        )
        sl_id = next(
            (str(item["orderId"]) for item in reports
             if item.get("type") == "STOP_LOSS" and item.get("orderId") is not None),
            None,
        )
        if not tp_id or not sl_id:
            return Position(**{**position.__dict__, "state": "UNKNOWN"})
        protected = Position(
            **{
                **position.__dict__,
                "state": "PROTECTED",
                "qty": qty,
                "entry_price": entry_price,
                "stop_price": float(stop_text),
                "target_price": float(target_text),
                "entry_order_id": str(order.get("id") or position.entry_order_id),
                "oco_order_id": str(oco.get("orderListId")) if oco.get("orderListId") else None,
                "take_profit_order_id": tp_id,
                "stop_loss_order_id": sl_id,
            }
        )
        self._positions[position.client_order_id] = protected
        return protected

    def open_positions(self) -> list[Position]:
        if self.trading_store is not None:
            for row in self.trading_store.open_positions(mode=self.mode):
                client_order_id = row.get("client_order_id") or ""
                if not client_order_id:
                    continue
                position = Position(
                    id=int(row["id"]),
                    signal_id=int(row["signal_id"]),
                    symbol=str(row["symbol"]),
                    mode=str(row["mode"]),
                    state=str(row["state"]),
                    qty=float(row["qty"] or 0),
                    entry_price=float(row["entry_price"] or 0),
                    stop_price=float(row["stop_price"] or 0),
                    target_price=float(row["target_price"] or 0),
                    exit_price=row.get("exit_price"),
                    pnl=float(row.get("pnl") or 0),
                    opened_at=str(row.get("opened_at") or ""),
                    closed_at=row.get("closed_at"),
                    client_order_id=client_order_id,
                    entry_order_id=row.get("entry_order_id"),
                    oco_order_id=row.get("oco_order_id"),
                    take_profit_order_id=row.get("take_profit_order_id"),
                    stop_loss_order_id=row.get("stop_loss_order_id"),
                    close_reason=row.get("close_reason"),
                )
                self._positions[client_order_id] = position
        return [
            position for position in self._positions.values()
            if position.mode == self.mode
            and position.state in {"PENDING", "OPEN", "PROTECTED", "UNKNOWN"}
        ]
