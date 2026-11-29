"""Central hourly orchestrator for risk checks and coin analysis."""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend import config
from backend.services.Start_signal import (
    BERLIN,
    RiskManager,
    calculate_daily_performance,
    berlin_now,
    get_usdc_balance,
)

logger = logging.getLogger(__name__)


class HourlyTradingManager:
    def __init__(
        self,
        wallet_service: Any = None,
        trade_history_service: Any = None,
        analysis_engine: Any = None,
        risk_manager: RiskManager | None = None,
        log_path: Path | None = None,
        broker: Any = None,
        trading_store: Any = None,
        notifier: Any = None,
    ) -> None:
        if wallet_service is None:
            from backend.services.wallet_service import WalletService
            wallet_service = WalletService()
        if trade_history_service is None:
            from backend.services.trade_history_service import TradeHistoryService
            trade_history_service = TradeHistoryService()

        self.wallet_service = wallet_service
        self.trade_history_service = trade_history_service
        self.analysis_engine = analysis_engine
        self.risk_manager = risk_manager or RiskManager()
        if trading_store is None:
            from backend.trading.store import TradingStore
            trading_store = TradingStore()
        if broker is None:
            mode = str(getattr(config.config, "TRADING_MODE", "paper")).lower()
            if mode == "paper":
                from backend.trading.broker import PaperBroker
                broker = PaperBroker(initial_equity=1000.0, trading_store=trading_store)
            elif mode in {"testnet", "live"}:
                from backend.trading.broker import BinanceBroker
                broker = BinanceBroker(
                    risk_manager=self.risk_manager,
                    trading_store=trading_store,
                )
            else:
                raise ValueError(f"Unsupported TRADING_MODE: {mode}")
        self.broker = broker
        self.trading_store = trading_store
        if notifier is None:
            from backend.trading.notifier import TelegramNotifier
            notifier = TelegramNotifier()
        self.notifier = notifier
        project_root = Path(__file__).resolve().parents[1]
        self.project_root = project_root
        self.log_path = log_path or (project_root / "trades" / "hourly_runs.jsonl")
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._running = False
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    def _append_log(self, entry: dict[str, Any]) -> None:
        entry["timestamp"] = berlin_now().isoformat()
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _notify(self, message: str, entry: dict[str, Any]) -> bool:
        try:
            self.notifier.send(message)
            return True
        except Exception as error:
            logger.exception("Could not send Telegram notification")
            entry.setdefault("errors", []).append(f"Telegram notification failed: {error}")
            return False

    def _send_daily_summary(self, entry: dict[str, Any], run_date: str) -> None:
        state_key = f"daily-summary:{getattr(config.config, 'TRADING_MODE', 'paper')}"
        if self.trading_store.get_notification_state(state_key) == run_date:
            return
        message = (
            f"Tageszusammenfassung {run_date}: "
            f"Equity {self.broker.equity():.2f} USDC, "
            f"freies Guthaben {self.broker.free_usdc():.2f} USDC, "
            f"offene Positionen {len(self.broker.open_positions())}."
        )
        if self._notify(message, entry):
            self.trading_store.set_notification_state(state_key, run_date)

    def load_selected_coins(self) -> list[str]:
        trade_coins = getattr(config.config, "TRADE_COINS", ["BTCUSDC", "ETHUSDC", "SOLUSDC"])
        return list(dict.fromkeys(
            str(symbol).strip().upper()
            for symbol in trade_coins
            if str(symbol).strip()
        ))

    @staticmethod
    def _expected_candle_close_time(now_ms: int, timeframe: str) -> int:
        interval_ms = {"1h": 3_600_000, "4h": 14_400_000}[timeframe]
        return (now_ms // interval_ms) * interval_ms - 1

    @staticmethod
    def _candles_are_valid(candles: list[dict[str, Any]], timeframe: str) -> bool:
        if not candles:
            return False
        for candle in candles:
            if not isinstance(candle, dict):
                return False
            try:
                close_time = int(candle["close_time"])
                close = float(candle["close"])
                high = float(candle["high"]) if timeframe == "1h" else close
                low = float(candle["low"]) if timeframe == "1h" else close
            except (KeyError, TypeError, ValueError, OverflowError):
                return False
            if close_time <= 0 or not math.isfinite(close) or close <= 0:
                return False
            if not math.isfinite(high) or not math.isfinite(low) or high < low or low <= 0:
                return False
        return True

    @staticmethod
    def _cooldown_active(closed_at: str | None, now: datetime, hours: int) -> bool:
        if not closed_at or hours <= 0:
            return False
        try:
            closed = datetime.fromisoformat(closed_at.replace("Z", "+00:00"))
        except ValueError:
            logger.error("Ignoring invalid position close timestamp: %s", closed_at)
            return True
        if closed.tzinfo is None:
            closed = closed.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc) < closed.astimezone(timezone.utc) + timedelta(hours=hours)

    def analyze_coins(self, coins: list[str]) -> dict[str, dict[str, Any]]:
        if not coins or self.analysis_engine is None:
            return {coin: {"signal": "NO_TRADE", "result": None} for coin in coins}

        from backend.candles.manager import load_candles, update_candle_data

        selected = [
            {"analyzer_id": "indicator.rsi", "mode": "current", "config": {"length": 14, "source": "close", "overbought": 70, "oversold": 30}},
            {"analyzer_id": "indicator.macd", "mode": "current", "config": {}},
            {"analyzer_id": "indicator.ema", "mode": "current", "config": {"period": 20}},
        ]
        results = {}
        for coin in coins:
            try:
                update_candle_data(coin, "1h")
                candle_data, success = load_candles(coin, "1h")
                candles = candle_data.get("candles", []) if success and candle_data else []
                if not candles:
                    results[coin] = {"signal": "NO_TRADE", "result": {"error": "No candle data"}}
                    continue
                result = self.analysis_engine.run_analysis(
                    symbol=coin,
                    timeframe="1h",
                    mode="current",
                    selected=selected,
                    all_candles=candles,
                )
                bullish = 0
                bearish = 0
                for analyzer_result in result.get("results", {}).values():
                    for signal in analyzer_result.get("signals", []):
                        direction = str(signal.get("direction", signal.get("type", signal.get("signal", "")))).upper()
                        if "BUY" in direction or "BULL" in direction:
                            bullish += 1
                        elif "SELL" in direction or "BEAR" in direction:
                            bearish += 1
                signal = "BUY" if bullish > bearish and bullish > 0 else ("HOLD" if bearish == 0 else "NO_TRADE")
                results[coin] = {"signal": signal, "result": result}
            except Exception as error:
                logger.exception("Analysis failed for %s", coin)
                results[coin] = {"signal": "NO_TRADE", "result": {"error": str(error)}}
        return results

    def _run_broker_once(self) -> dict[str, Any]:
        from backend.candles.manager import load_candles, update_candle_data
        from backend.trading.broker import BrokerError
        from backend.trading.planner import build_plan
        from backend.trading.strategy import evaluate

        now = berlin_now()
        started_at = now.isoformat()
        run_id = self.trading_store.record_run(started_at, "RUNNING", 0.0)
        entry: dict[str, Any] = {
            "status": "RUNNING",
            "wallet_usdc": None,
            "equity": None,
            "selected_coins": self.load_selected_coins(),
            "analysis_results": {},
            "executed_orders": [],
            "stop_reasons": [],
            "errors": [],
        }
        mode = str(getattr(config.config, "TRADING_MODE", "paper")).lower()
        run_date = now.date().isoformat()
        now_ms = int(now.timestamp() * 1000)
        risk_state = self.risk_manager.state_store.load()
        manual_stop = bool(risk_state.get("manual_stop"))
        stop_trading = manual_stop

        try:
            entry["wallet_usdc"] = self.broker.free_usdc()
            entry["equity"] = self.broker.equity()
            day_start_equity = self.trading_store.get_day_start(run_date, mode)
            if day_start_equity is None:
                if now.hour == 0 and now.minute <= 5:
                    day_start_equity = entry["equity"]
                    self.trading_store.record_day_start(run_date, mode, day_start_equity)
                else:
                    stop_trading = True
                    entry["status"] = "STOPPED"
                    entry["stop_reasons"].append(
                        "Tagesstart-Equity um 00:00 (Berlin) fehlt; neue Käufe bleiben gesperrt"
                    )
            for position in self.broker.open_positions():
                try:
                    candle = None
                    if position.mode == "paper":
                        update_result = update_candle_data(position.symbol, "1h")
                        candle_data, success = load_candles(position.symbol, "1h")
                        candles = (
                            candle_data.get("candles", [])
                            if success and isinstance(candle_data, dict)
                            else []
                        )
                        if (
                            isinstance(update_result, dict)
                            and update_result.get("success")
                            and self._candles_are_valid(candles, "1h")
                            and int(candles[-1]["close_time"])
                            == self._expected_candle_close_time(now_ms, "1h")
                        ):
                            candle = candles[-1]
                    synced = self.broker.sync_position(position, candle)
                    self.trading_store.record_position(
                        signal_id=position.signal_id,
                        symbol=synced.symbol,
                        mode=synced.mode,
                        state=synced.state,
                        qty=synced.qty,
                        entry_price=synced.entry_price,
                        stop_price=synced.stop_price,
                        target_price=synced.target_price,
                        exit_price=synced.exit_price,
                        pnl=synced.pnl,
                        opened_at=synced.opened_at,
                        closed_at=synced.closed_at,
                        client_order_id=synced.client_order_id,
                        entry_order_id=synced.entry_order_id,
                        oco_order_id=synced.oco_order_id,
                        take_profit_order_id=synced.take_profit_order_id,
                        stop_loss_order_id=synced.stop_loss_order_id,
                        close_reason=synced.close_reason,
                    )
                    if synced.state == "CLOSED":
                        self._notify(
                            f"Verkauf {synced.symbol}: Ergebnis "
                            f"{synced.pnl:+.2f} USDC bei {synced.exit_price:.8f}.",
                            entry,
                        )
                except Exception as error:
                    logger.exception("Could not reconcile position %s", position.symbol)
                    entry["errors"].append(f"{position.symbol} reconciliation: {error}")
                    stop_trading = True
                    entry["status"] = "STOPPED"
                    entry["stop_reasons"].append(
                        f"Positionsabgleich für {position.symbol} fehlgeschlagen"
                    )
                    self._notify(f"Position reconciliation failed for {position.symbol}: {error}", entry)

            unresolved_positions = [
                position for position in self.broker.open_positions()
                if position.state in {"PENDING", "OPEN", "UNKNOWN"}
            ]
            if unresolved_positions:
                stop_trading = True
                entry["status"] = "STOPPED"
                reason = "Offene Positionen konnten nicht sicher abgeglichen/geschützt werden"
                if reason not in entry["stop_reasons"]:
                    entry["stop_reasons"].append(reason)
                self._notify(f"Trading stopped: {reason}", entry)

            entry["equity"] = self.broker.equity()
            entry["wallet_usdc"] = self.broker.free_usdc()
            equity_change = (
                entry["equity"] - day_start_equity
                if day_start_equity is not None
                else 0.0
            )
            denominator = max(day_start_equity or 0.0, 0.01)
            profit_percent = max(equity_change, 0.0) / denominator * 100
            loss_percent = max(-equity_change, 0.0) / denominator * 100
            risk = self.risk_manager.evaluate(
                usdc_balance=entry["wallet_usdc"],
                profit=max(equity_change, 0.0),
                loss=max(-equity_change, 0.0),
                performance_percent=equity_change / denominator * 100,
                profit_percent=profit_percent,
                loss_percent=loss_percent,
                now=now,
            )
            if risk["should_stop"]:
                stop_trading = True
                entry["status"] = "STOPPED"
                entry["stop_reasons"].extend(risk["reasons"])
                self._notify(f"Trading stopped: {'; '.join(risk['reasons'])}", entry)

            if not entry["selected_coins"]:
                raise RuntimeError("TRADE_COINS is empty; no coins are configured")
            invalid_coins = [
                coin for coin in entry["selected_coins"]
                if not coin.endswith("USDC") or coin not in config.config.COINS
            ]
            if invalid_coins:
                raise ValueError(f"Unsupported USDC trading symbols: {', '.join(invalid_coins)}")

            for coin in entry["selected_coins"]:
                signal_id: int | None = None
                try:
                    update_1h = update_candle_data(coin, "1h")
                    update_4h = update_candle_data(coin, "4h")
                    data_1h, success_1h = load_candles(coin, "1h")
                    data_4h, success_4h = load_candles(coin, "4h")
                    candles_1h = data_1h.get("candles", []) if success_1h and isinstance(data_1h, dict) else []
                    candles_4h = data_4h.get("candles", []) if success_4h and isinstance(data_4h, dict) else []

                    latest_1h = candles_1h[-1] if candles_1h else None
                    latest_4h = candles_4h[-1] if candles_4h else None
                    candle_error = None
                    if not isinstance(update_1h, dict) or not update_1h.get("success"):
                        candle_error = "1h-Kerzen konnten nicht aktualisiert werden"
                    elif not isinstance(update_4h, dict) or not update_4h.get("success"):
                        candle_error = "4h-Kerzen konnten nicht aktualisiert werden"
                    elif not success_1h or not success_4h:
                        candle_error = "Kerzendaten konnten nicht geladen werden"
                    elif not self._candles_are_valid(candles_1h, "1h"):
                        candle_error = "1h-Kerzen fehlen oder sind unvollständig"
                    elif not self._candles_are_valid(candles_4h, "4h"):
                        candle_error = "4h-Kerzen fehlen oder sind unvollständig"
                    elif int(latest_1h["close_time"]) != self._expected_candle_close_time(now_ms, "1h"):
                        candle_error = "Letzte 1h-Kerze fehlt, ist offen oder veraltet"
                    elif int(latest_4h["close_time"]) != self._expected_candle_close_time(now_ms, "4h"):
                        candle_error = "Letzte 4h-Kerze fehlt, ist offen oder veraltet"

                    if candle_error:
                        from backend.trading.models import Signal
                        signal = Signal(
                            coin,
                            "NO_TRADE",
                            f"Daten: {candle_error}",
                            int(latest_1h["close_time"]) if latest_1h else 0,
                            float(latest_1h.get("close", 0.0)) if latest_1h else 0.0,
                            None,
                        )
                    else:
                        signal = evaluate(coin, candles_1h, candles_4h)

                    signal_id = self.trading_store.record_signal(
                        run_id,
                        coin,
                        signal.candle_close_time,
                        signal.action,
                        signal.reason,
                        signal.price,
                        signal.atr,
                        mode=mode,
                    )
                    entry["analysis_results"][coin] = {
                        "action": signal.action,
                        "reason": signal.reason,
                        "price": signal.price,
                        "atr": signal.atr,
                        "signal_id": signal_id,
                    }

                    if signal.action == "BUY":
                        if stop_trading:
                            rejection_reason = (
                                "; ".join(entry["stop_reasons"]) or "Tägliches Risikolimit erreicht"
                            )
                            self.trading_store.finalize_signal(
                                signal_id, "NO_TRADE", rejection_reason
                            )
                            entry["analysis_results"][coin]["plan_rejection"] = rejection_reason
                            continue
                        existing_position = self.trading_store.position_for_signal(signal_id)
                        if existing_position is not None:
                            entry["analysis_results"][coin]["plan_rejection"] = (
                                f"Signal bereits verarbeitet (Position {existing_position['state']})"
                            )
                            continue
                        open_positions = self.broker.open_positions()
                        cooldown_close = self.trading_store.last_stop_loss_close(coin, mode)
                        cooldown_active = self._cooldown_active(
                            cooldown_close,
                            now,
                            int(getattr(config.config, "COOLDOWN_HOURS", 4)),
                        )
                        plan = build_plan(
                            signal,
                            equity=self.broker.equity(),
                            free_usdc=self.broker.free_usdc(),
                            open_positions=len(open_positions),
                            symbol_already_open=self.trading_store.has_open_position(coin, mode),
                            cooldown_active=cooldown_active,
                        )
                        if hasattr(plan, "quote_amount"):
                            client_order_id = f"{mode}-{coin}-{signal.candle_close_time}"
                            try:
                                position_id = self.trading_store.reserve_position(
                                    signal_id=signal_id,
                                    symbol=coin,
                                    mode=mode,
                                    entry_price=signal.price,
                                    stop_price=signal.price - plan.stop_distance,
                                    target_price=signal.price + plan.reward_ratio * plan.stop_distance,
                                    opened_at=berlin_now().isoformat(),
                                    client_order_id=client_order_id,
                                )
                            except sqlite3.IntegrityError:
                                existing_position = self.trading_store.position_for_signal(signal_id)
                                if existing_position is not None:
                                    rejection_reason = "Signal wurde bereits von einem anderen Lauf reserviert"
                                elif self.trading_store.has_open_position(coin, mode):
                                    rejection_reason = "Positionslimit: offene Position wurde parallel reserviert"
                                    self.trading_store.finalize_signal(
                                        signal_id, "NO_TRADE", rejection_reason
                                    )
                                else:
                                    raise
                                entry["analysis_results"][coin]["plan_rejection"] = rejection_reason
                                continue
                            if position_id is None:
                                entry["analysis_results"][coin]["plan_rejection"] = (
                                    "Signal wurde bereits von einem anderen Lauf reserviert"
                                )
                                continue
                            self.trading_store.update_order(
                                client_order_id,
                                "PENDING",
                                position_id=position_id,
                                order_type="MARKET_BUY",
                                price=signal.price,
                                created_at=berlin_now().isoformat(),
                            )
                            try:
                                position = self.broker.open_position(
                                    plan,
                                    client_order_id,
                                    signal_id=signal_id,
                                )
                            except BrokerError as error:
                                decision_action = "NO_TRADE" if error.state == "FAILED" else "UNKNOWN"
                                self.trading_store.finalize_signal(
                                    signal_id,
                                    decision_action,
                                    f"Order {error.state}: {error}",
                                )
                                pending = self.trading_store.position_for_signal(signal_id) or {}
                                self.trading_store.record_position(
                                    signal_id=signal_id,
                                    symbol=coin,
                                    mode=mode,
                                    state=error.state,
                                    qty=float(pending.get("qty") or 0),
                                    entry_price=float(pending.get("entry_price") or signal.price),
                                    stop_price=float(pending.get("stop_price") or signal.price - plan.stop_distance),
                                    target_price=float(pending.get("target_price") or signal.price + 2 * plan.stop_distance),
                                    opened_at=str(pending.get("opened_at") or ""),
                                    client_order_id=client_order_id,
                                )
                                self.trading_store.update_order(
                                    client_order_id,
                                    error.state,
                                    position_id=position_id,
                                    order_type="MARKET_BUY",
                                    price=signal.price,
                                    created_at=berlin_now().isoformat(),
                                )
                                entry["analysis_results"][coin]["execution_error"] = {
                                    "state": error.state,
                                    "message": str(error),
                                }
                                raise
                            position_id = self.trading_store.record_position(
                                signal_id=signal_id,
                                symbol=position.symbol,
                                mode=position.mode,
                                state=position.state,
                                qty=position.qty,
                                entry_price=position.entry_price,
                                stop_price=position.stop_price,
                                target_price=position.target_price,
                                exit_price=position.exit_price,
                                pnl=position.pnl,
                                opened_at=position.opened_at,
                                closed_at=position.closed_at,
                                client_order_id=position.client_order_id,
                                entry_order_id=position.entry_order_id,
                                oco_order_id=position.oco_order_id,
                                take_profit_order_id=position.take_profit_order_id,
                                stop_loss_order_id=position.stop_loss_order_id,
                                close_reason=position.close_reason,
                            )
                            self.trading_store.finalize_signal(
                                signal_id,
                                "BUY",
                                f"Order geschützt ({position.state})",
                            )
                            self.trading_store.update_order(
                                client_order_id,
                                "FILLED",
                                position_id=position_id,
                                binance_id=position.entry_order_id or "",
                                order_type="MARKET_BUY",
                                qty=position.qty,
                                price=position.entry_price,
                                fee=plan.quote_amount * float(
                                    getattr(self.broker, "commission", 0.0)
                                ),
                                created_at=position.opened_at,
                            )
                            if position.oco_order_id:
                                self.trading_store.update_order(
                                    f"{client_order_id}-oco",
                                    "PROTECTED",
                                    position_id=position_id,
                                    binance_id=position.oco_order_id,
                                    order_type="OCO",
                                    qty=position.qty,
                                    price=position.entry_price,
                                    created_at=position.opened_at,
                                )
                            if position.take_profit_order_id:
                                self.trading_store.update_order(
                                    f"{client_order_id}-tp",
                                    "PROTECTED",
                                    position_id=position_id,
                                    binance_id=position.take_profit_order_id,
                                    order_type="TAKE_PROFIT",
                                    qty=position.qty,
                                    price=position.target_price,
                                    created_at=position.opened_at,
                                )
                            if position.stop_loss_order_id:
                                self.trading_store.update_order(
                                    f"{client_order_id}-sl",
                                    "PROTECTED",
                                    position_id=position_id,
                                    binance_id=position.stop_loss_order_id,
                                    order_type="STOP_LOSS",
                                    qty=position.qty,
                                    price=position.stop_price,
                                    created_at=position.opened_at,
                                )
                            entry["executed_orders"].append({
                                "symbol": coin,
                                "client_order_id": client_order_id,
                                "entry_price": position.entry_price,
                                "qty": position.qty,
                                "state": position.state,
                            })
                            self._notify(
                                f"Kauf {coin}: {position.qty:.8f} zu "
                                f"{position.entry_price:.8f} USDC; "
                                f"Stop {position.stop_price:.8f}, Ziel {position.target_price:.8f}.",
                                entry,
                            )
                        else:
                            self.trading_store.finalize_signal(
                                signal_id, "NO_TRADE", plan.reason
                            )
                            entry["analysis_results"][coin]["plan_rejection"] = plan.reason
                except Exception as error:
                    logger.exception("Hourly trading failed for %s", coin)
                    entry["errors"].append(f"{coin}: {error}")
                    self._notify(f"Trading error for {coin}: {error}", entry)
                    if signal_id is not None:
                        position = self.trading_store.position_for_signal(signal_id)
                        action = (
                            "UNKNOWN"
                            if position and position["state"] in {"PENDING", "OPEN", "PROTECTED", "UNKNOWN"}
                            else "NO_TRADE"
                        )
                        self.trading_store.finalize_signal(
                            signal_id,
                            action,
                            f"Fehler: {error}; Ausführung vor erneutem Versuch abgleichen",
                        )
                    if coin not in entry["analysis_results"] or "signal_id" not in entry["analysis_results"][coin]:
                        from backend.trading.models import Signal
                        failed_signal = Signal(
                            coin,
                            "NO_TRADE",
                            f"Datenfehler: {error}",
                            self._expected_candle_close_time(now_ms, "1h"),
                            0.0,
                            None,
                        )
                        failed_signal_id = self.trading_store.record_signal(
                            run_id,
                            coin,
                            failed_signal.candle_close_time,
                            failed_signal.action,
                            failed_signal.reason,
                            failed_signal.price,
                            failed_signal.atr,
                            mode=mode,
                        )
                        if self.trading_store.position_for_signal(failed_signal_id) is None:
                            self.trading_store.finalize_signal(
                                failed_signal_id, "NO_TRADE", failed_signal.reason
                            )
                        entry["analysis_results"][coin] = {
                            "action": failed_signal.action,
                            "reason": failed_signal.reason,
                            "signal_id": failed_signal_id,
                        }
            if entry["errors"]:
                entry["status"] = "ERROR"
            entry["equity"] = self.broker.equity()
            entry["wallet_usdc"] = self.broker.free_usdc()
            if not entry["errors"]:
                self._send_daily_summary(entry, now.date().isoformat())
        except Exception as error:
            logger.exception("Paper hourly run failed")
            entry["status"] = "ERROR"
            entry["errors"].append(str(error))
            self._notify(f"Hourly trading run failed: {error}", entry)
            self.trading_store.finish_run(run_id, berlin_now().isoformat(), "ERROR", str(error))
            return entry

        self.trading_store.finish_run(run_id, berlin_now().isoformat(), entry["status"])
        return entry

    def run_once(self) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            entry = {"status": "ERROR", "error": "A previous hourly execution is still running"}
            self._append_log(entry)
            return entry

        try:
            if str(getattr(config.config, "TRADING_MODE", "paper")).lower() in {"paper", "testnet", "live"}:
                try:
                    entry = self._run_broker_once()
                except Exception as error:
                    logger.exception("Hourly broker run failed")
                    entry = {
                        "status": "ERROR",
                        "errors": [str(error)],
                    }
                    self._notify(f"Hourly broker run failed: {error}", entry)
                self._append_log(entry)
                return entry

            entry: dict[str, Any] = {
                "status": "RISK_CHECK",
                "wallet_usdc": None,
                "daily_profit": None,
                "daily_loss": None,
                "daily_performance_percent": None,
                "selected_coins": [],
                "analysis_results": {},
                "executed_orders": [],
                "stop_reasons": [],
                "errors": [],
            }
            try:
                wallet = self.wallet_service.get_wallet_sync()
                if wallet is None or "error" in wallet:
                    raise RuntimeError(wallet.get("error", "Wallet data is unavailable") if wallet else "Wallet data is unavailable")
                usdc_balance = get_usdc_balance(wallet)

                trades = self.trade_history_service.get_trade_history_sync(limit=1000)
                performance = calculate_daily_performance(trades, usdc_balance)
                entry.update({
                    "wallet_usdc": usdc_balance,
                    "daily_profit": performance["profit"],
                    "daily_loss": performance["loss"],
                    "daily_performance_percent": performance["performance_percent"],
                    "profit_percent": performance["profit_percent"],
                    "loss_percent": performance["loss_percent"],
                })

                risk = self.risk_manager.evaluate(
                    usdc_balance=usdc_balance,
                    profit=performance["profit"],
                    loss=performance["loss"],
                    performance_percent=performance["performance_percent"],
                    profit_percent=performance["profit_percent"],
                    loss_percent=performance["loss_percent"],
                )
                if risk["should_stop"]:
                    entry["status"] = "STOPPED"
                    entry["stop_reasons"] = risk["reasons"]
                    logger.warning("Trading stopped: %s", "; ".join(risk["reasons"]))
                    self._notify(
                        f"Trading stopped: {'; '.join(risk['reasons'])}",
                        entry,
                    )
                    self._append_log(entry)
                    return entry

                entry["status"] = "COIN_SELECTION"
                coins = self.load_selected_coins()
                entry["selected_coins"] = coins
                if not coins:
                    entry["status"] = "RUNNING"
                    entry["analysis_results"] = {}
                    self._append_log(entry)
                    return entry

                entry["status"] = "ANALYSIS"
                analysis = self.analyze_coins(coins)
                entry["analysis_results"] = analysis

                # Order execution is intentionally disabled in this project state.
                entry["status"] = "TRADING"
                entry["executed_orders"] = []
                entry["errors"].append("Order execution disabled: only analysis signals are generated")
                entry["status"] = "RUNNING"
            except Exception as error:
                logger.exception("Hourly trading manager failed")
                entry["status"] = "ERROR"
                entry["errors"].append(str(error))
                self._notify(f"Hourly trading manager failed: {error}", entry)
            self._append_log(entry)
            return entry
        finally:
            self._lock.release()

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event.clear()

        def loop() -> None:
            while not self._stop_event.is_set():
                now = berlin_now()
                next_run = self.next_full_hour_plus_grace(now)
                wait_seconds = max(0.0, (next_run - now).total_seconds())
                if self._stop_event.wait(wait_seconds):
                    break
                if not self._lock.locked():
                    self.run_once()

        self._thread = threading.Thread(target=loop, name="hourly-trading-manager", daemon=True)
        self._thread.start()
        logger.info("Hourly trading manager scheduler started")

    @staticmethod
    def next_full_hour_plus_grace(now: Any) -> Any:
        return now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1, seconds=60)

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=1)


def hourly_trading_manager() -> dict[str, Any]:
    """Module-level compatibility entry point for the hourly specification."""
    return HourlyTradingManager().run_once()
