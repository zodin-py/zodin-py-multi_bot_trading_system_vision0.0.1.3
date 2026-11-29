"""Historical backtesting and replay data services."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List

import pandas as pd
from backtesting import Strategy
from backtesting.lib import FractionalBacktest


PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKTEST_DIR = PROJECT_ROOT / "data" / "backtests"
BACKTEST_DIR.mkdir(parents=True, exist_ok=True)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_candles(candles: Iterable[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], List[str]]:
    validated: List[Dict[str, Any]] = []
    issues: List[str] = []
    seen = set()

    for index, candle in enumerate(candles):
        try:
            open_time = int(candle["open_time"])
            close_time = int(candle["close_time"])
            open_price = float(candle["open"])
            high = float(candle["high"])
            low = float(candle["low"])
            close = float(candle["close"])
            volume = float(candle["volume"])
        except (KeyError, TypeError, ValueError):
            issues.append(f"Candle {index}: invalid or missing OHLCV fields")
            continue

        numeric = [open_price, high, low, close, volume]
        if open_time <= 0 or close_time <= open_time or any(value != value for value in numeric):
            issues.append(f"Candle {index}: invalid timestamps or numeric values")
            continue
        if open_time in seen:
            continue
        if min(numeric) < 0 or high < low or high < max(open_price, close) or low > min(open_price, close):
            issues.append(f"Candle {index}: invalid OHLCV range")
            continue

        seen.add(open_time)
        validated.append({
            "open_time": open_time,
            "close_time": close_time,
            "timestamp": candle.get("timestamp", ""),
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        })

    validated.sort(key=lambda candle: candle["open_time"])
    return validated, issues


def run_hourly_long_backtest(
    candles_1h: Iterable[Dict[str, Any]],
    candles_4h: Iterable[Dict[str, Any]],
    initial_capital: float,
    commission: float,
    slippage: float,
) -> Dict[str, Any]:
    """Run the spec strategy on closed candles, using long-only stop precedence."""
    from backend.trading.strategy import evaluate

    hourly = sorted(validate_candles(candles_1h)[0], key=lambda candle: candle["open_time"])
    four_hour = sorted(validate_candles(candles_4h)[0], key=lambda candle: candle["open_time"])
    if len(hourly) < 500 or len(four_hour) < 500:
        raise ValueError("NOT_ENOUGH_CANDLE_DATA")

    equity = float(initial_capital)
    peak = equity
    maximum_drawdown = 0.0
    trade_count = 0
    position = None

    for index in range(499, len(hourly) - 1):
        current_close_time = hourly[index]["close_time"]
        hourly_window = hourly[max(0, index - 499):index + 1]
        four_hour_window = [
            candle for candle in four_hour
            if candle["close_time"] <= current_close_time
        ][-500:]

        if position is not None:
            candle = hourly[index + 1]
            exit_price = None
            if candle["low"] <= position["stop"]:
                exit_price = position["stop"]
            elif candle["high"] >= position["target"]:
                exit_price = position["target"]
            if exit_price is not None:
                exit_fill = exit_price * (1 - slippage)
                proceeds = position["qty"] * exit_fill
                equity = proceeds - proceeds * commission
                position = None
                trade_count += 1
            peak = max(peak, equity)
            maximum_drawdown = max(maximum_drawdown, (peak - equity) / peak * 100)
            continue

        signal = evaluate("BTCUSDC", hourly_window, four_hour_window)
        if signal.action != "BUY" or signal.atr is None:
            continue

        stop_distance = 1.5 * signal.atr
        stop_pct = stop_distance / signal.price
        if stop_pct < 0.008 or stop_pct > 0.05:
            continue

        entry_candle = hourly[index + 1]
        entry_fill = float(entry_candle["open"]) * (1 + slippage)
        stop_distance = 1.5 * signal.atr
        stop = entry_fill - stop_distance
        target = entry_fill + 2 * stop_distance
        position_value = min(equity * 0.20, equity)
        position_cost = position_value * (1 + commission)
        if position_cost > equity:
            continue
        qty = position_value / entry_fill
        equity -= position_cost
        position = {"qty": qty, "stop": stop, "target": target}

    if position is not None:
        exit_fill = float(hourly[-1]["close"]) * (1 - slippage)
        proceeds = position["qty"] * exit_fill
        equity += proceeds - proceeds * commission
        position = None
        trade_count += 1

    btc_first = float(hourly[0]["close"])
    btc_last = float(hourly[-1]["close"])
    btc_hold_return_pct = (btc_last / btc_first - 1) * 100
    return {
        "initial_capital": initial_capital,
        "final_capital": equity,
        "net_profit_pct": (equity / initial_capital - 1) * 100,
        "maximum_drawdown": maximum_drawdown,
        "total_trades": trade_count,
        "btc_hold_return_pct": btc_hold_return_pct,
        "commission": commission,
        "slippage": slippage,
    }


class RsiBacktestStrategy(Strategy):
    """Adapter for the existing Wilder RSI implementation."""

    length = 14
    overbought = 70
    oversold = 30
    stop_loss_pct = 2.0
    take_profit_pct = 4.0
    progress = False
    finalize_trades = False

    def init(self) -> None:
        close = pd.Series(self.data.Close)
        gain = close.diff().clip(lower=0)
        loss = -close.diff().clip(upper=0)
        avg_gain = gain.rolling(self.length, min_periods=self.length).mean()
        avg_loss = loss.rolling(self.length, min_periods=self.length).mean()
        rs = avg_gain / avg_loss.replace(0, float("nan"))
        rsi = 100 - (100 / (1 + rs))
        rsi = rsi.fillna(50)
        self.rsi = self.I(lambda: rsi.values, name=f"RSI({self.length})")

    def next(self) -> None:
        index = len(self.data) - 1
        if index < self.length:
            return

        rsi = float(self.rsi[index])
        price = float(self.data.Close[-1])
        stop_distance = price * (self.stop_loss_pct / 100)
        take_distance = price * (self.take_profit_pct / 100)

        if not self.position:
            if rsi <= self.oversold:
                self.buy(
                    size=0.01,
                    sl=price - stop_distance,
                    tp=price + take_distance,
                )
            elif rsi >= self.overbought:
                self.sell(
                    size=0.01,
                    sl=price + stop_distance,
                    tp=price - take_distance,
                )


class BacktestManager:
    def __init__(self) -> None:
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def catalog(self) -> Dict[str, Any]:
        return {
            "success": True,
            "strategies": [
                {
                    "id": "strategy.hourly-long",
                    "name": "Stündlicher LONG",
                    "description": "EMA 200 4h, MACD 1h, EMA 20 1h und RSI 14 1h",
                    "default_config": {
                        "commission": 0.001,
                        "slippage": 0.0005,
                    },
                },
                {
                    "id": "strategy.rsi",
                    "name": "RSI",
                    "description": "Adapter for the existing Wilder RSI analyzer",
                    "default_config": {
                        "length": 14,
                        "overbought": 70,
                        "oversold": 30,
                        "stop_loss_pct": 2.0,
                        "take_profit_pct": 4.0,
                    },
                },
            ],
        }

    def start(self, request: Dict[str, Any]) -> Dict[str, Any]:
        backtest_id = str(uuid.uuid4())
        job = {
            "backtest_id": backtest_id,
            "status": "running",
            "created_at": _utc_now(),
            "request": request,
        }
        with self._lock:
            self._jobs[backtest_id] = job

        thread = threading.Thread(
            target=self._run,
            args=(backtest_id, request),
            name=f"backtest-{backtest_id}",
            daemon=True,
        )
        thread.start()
        return {"success": True, "backtest_id": backtest_id, "status": "running"}

    def get(self, backtest_id: str) -> Dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(backtest_id)
            if job is not None:
                job = dict(job)
        if job is not None:
            return job

        path = BACKTEST_DIR / f"{backtest_id}.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None

    def list(self) -> Dict[str, Any]:
        records = []
        for path in sorted(BACKTEST_DIR.glob("*.json"), reverse=True):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                records.append({
                    "backtest_id": record["backtest_id"],
                    "symbol": record["symbol"],
                    "timeframe": record["timeframe"],
                    "strategy_id": record["strategy_id"],
                    "status": record["status"],
                    "created_at": record["created_at"],
                })
            except (json.JSONDecodeError, KeyError, OSError):
                continue
        return {"success": True, "backtests": records}

    def _run(self, backtest_id: str, request: Dict[str, Any]) -> None:
        try:
            from backend.candles.manager import load_candles
            from backend.candles.manager import fetch_historical_candles_range

            symbol = str(request["symbol"])
            timeframe = str(request["timeframe"])
            strategy_id = str(request["strategy_id"])
            if strategy_id not in {"strategy.rsi", "strategy.hourly-long"}:
                raise ValueError("UNKNOWN_STRATEGY")

            if strategy_id == "strategy.hourly-long":
                now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
                end_time = int(request.get("end_time") or now_ms)
                start_time = int(request.get("start_time") or (end_time - 366 * 24 * 60 * 60 * 1000))
                if end_time - start_time < 365 * 24 * 60 * 60 * 1000:
                    raise ValueError("NOT_ENOUGH_CANDLE_DATA")

                candles_1h, error_1h = fetch_historical_candles_range(
                    symbol, "1h", start_time, end_time
                )
                candles_4h, error_4h = fetch_historical_candles_range(
                    symbol, "4h", start_time, end_time
                )
                if error_1h or error_4h:
                    raise ValueError("BACKTEST_FAILED")

                initial_capital = float(request.get("initial_capital", 10000))
                commission = float(request.get("commission", 0.001))
                slippage = float(request.get("slippage", 0.0005))
                if initial_capital <= 0 or commission < 0 or slippage < 0:
                    raise ValueError("INVALID_BACKTEST_CONFIG")

                report = run_hourly_long_backtest(
                    candles_1h,
                    candles_4h,
                    initial_capital,
                    commission,
                    slippage,
                )
                record = {
                    "backtest_id": backtest_id,
                    "status": "completed",
                    "created_at": _utc_now(),
                    "symbol": symbol,
                    "timeframe": "1h",
                    "strategy_id": strategy_id,
                    "strategy_params": {
                        "commission": commission,
                        "slippage": slippage,
                    },
                    "start_time": start_time,
                    "end_time": end_time,
                    "initial_capital": initial_capital,
                    "commission": commission,
                    "slippage": slippage,
                    "validation_issues": [],
                    "results": report,
                    "trades": [],
                    "equity_curve": [],
                }
                path = BACKTEST_DIR / f"{backtest_id}.json"
                path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
                with self._lock:
                    self._jobs[backtest_id] = record
                return

            candle_data, loaded = load_candles(symbol, timeframe)
            if not loaded:
                raise ValueError("NO_CANDLE_DATA")

            candles, issues = validate_candles(candle_data.get("candles", []))
            start_time = int(request.get("start_time") or candles[0]["open_time"])
            end_time = int(request.get("end_time") or candles[-1]["close_time"])
            candles = [
                candle for candle in candles
                if candle["open_time"] >= start_time and candle["close_time"] <= end_time
            ]
            if len(candles) < 30:
                raise ValueError("NOT_ENOUGH_CANDLE_DATA")

            frame = pd.DataFrame(candles)
            frame["timestamp"] = pd.to_datetime(frame["close_time"], unit="ms", utc=True)
            frame = frame.set_index("timestamp")
            frame = frame.rename(columns={
                "open": "Open",
                "high": "High",
                "low": "Low",
                "close": "Close",
                "volume": "Volume",
            })

            config = dict(request.get("strategy_params") or {})
            length = int(config.get("length", 14))
            overbought = float(config.get("overbought", 70))
            oversold = float(config.get("oversold", 30))
            stop_loss_pct = float(config.get("stop_loss_pct", 2.0))
            take_profit_pct = float(config.get("take_profit_pct", 4.0))
            if length < 1 or not 0 <= oversold < overbought <= 100:
                raise ValueError("INVALID_STRATEGY_CONFIG")
            if stop_loss_pct <= 0 or take_profit_pct <= 0:
                raise ValueError("INVALID_STRATEGY_CONFIG")

            strategy = RsiBacktestStrategy
            strategy.length = length
            strategy.overbought = overbought
            strategy.oversold = oversold
            strategy.stop_loss_pct = stop_loss_pct
            strategy.take_profit_pct = take_profit_pct

            initial_capital = float(request.get("initial_capital", 10000))
            commission = float(request.get("commission", 0.001))
            if initial_capital <= 0 or commission < 0:
                raise ValueError("INVALID_BACKTEST_CONFIG")

            result = FractionalBacktest(
                frame,
                strategy,
                cash=initial_capital,
                commission=commission,
                exclusive_orders=True,
            ).run(progress=False)

            trades = []
            for trade_id, trade in result._trades.iterrows():
                entry_time = pd.Timestamp(trade["EntryTime"])
                exit_time = pd.Timestamp(trade["ExitTime"]) if pd.notna(trade["ExitTime"]) else None
                trades.append({
                    "trade_id": str(trade_id),
                    "entry_time": int(entry_time.timestamp() * 1000),
                    "exit_time": int(exit_time.timestamp() * 1000) if exit_time is not None else None,
                    "entry_price": float(trade["EntryPrice"]),
                    "exit_price": float(trade["ExitPrice"]) if pd.notna(trade["ExitPrice"]) else None,
                    "size": float(trade["Size"]),
                    "sl": float(trade["SL"]) if pd.notna(trade["SL"]) else None,
                    "tp": float(trade["TP"]) if pd.notna(trade["TP"]) else None,
                    "profit": float(trade["PnL"]),
                    "profit_pct": float(trade["ReturnPct"] * 100),
                    "duration_ms": (
                        int((exit_time - entry_time).total_seconds() * 1000)
                        if exit_time is not None else None
                    ),
                })

            equity = [
                {"timestamp": int(timestamp.timestamp() * 1000), "equity": float(value)}
                for timestamp, value in result._equity_curve["Equity"].items()
            ]
            record = {
                "backtest_id": backtest_id,
                "status": "completed",
                "created_at": _utc_now(),
                "symbol": symbol,
                "timeframe": timeframe,
                "strategy_id": strategy_id,
                "strategy_params": {
                    "length": length,
                    "overbought": overbought,
                    "oversold": oversold,
                    "stop_loss_pct": stop_loss_pct,
                    "take_profit_pct": take_profit_pct,
                },
                "start_time": start_time,
                "end_time": end_time,
                "initial_capital": initial_capital,
                "commission": commission,
                "slippage": float(request.get("slippage", 0)),
                "validation_issues": issues,
                "results": {
                    "initial_capital": initial_capital,
                    "final_capital": float(result["Equity Final [$]"]),
                    "net_profit": float(result["Return [%]"]),
                    "net_profit_pct": float(result["Return [%]"]),
                    "total_trades": int(result["# Trades"]),
                    "winning_trades": sum(1 for trade in trades if trade["profit"] > 0),
                    "losing_trades": sum(1 for trade in trades if trade["profit"] < 0),
                    "win_rate": float(result["Win Rate [%]"]),
                    "profit_factor": float(result["Profit Factor"]) if pd.notna(result["Profit Factor"]) else None,
                    "maximum_drawdown": float(result["Max. Drawdown [%]"]),
                    "average_trade": float(result["Avg. Trade [%]"]),
                    "sharpe_ratio": (
                        float(result["Sharpe Ratio"])
                        if "Sharpe Ratio" in result and pd.notna(result["Sharpe Ratio"])
                        else None
                    ),
                },
                "trades": trades,
                "equity_curve": equity,
            }
        except Exception as exc:
            code = str(exc)
            if code not in {
                "NO_CANDLE_DATA",
                "NOT_ENOUGH_CANDLE_DATA",
                "UNKNOWN_STRATEGY",
                "INVALID_STRATEGY_CONFIG",
                "INVALID_BACKTEST_CONFIG",
            }:
                code = "BACKTEST_FAILED"
            record = {
                "backtest_id": backtest_id,
                "status": "failed",
                "created_at": _utc_now(),
                "error": {
                    "code": code,
                    "message": str(exc) if code == "BACKTEST_FAILED" else code.replace("_", " ").title(),
                },
            }

        path = BACKTEST_DIR / f"{backtest_id}.json"
        path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        with self._lock:
            self._jobs[backtest_id] = record


backtest_manager = BacktestManager()
