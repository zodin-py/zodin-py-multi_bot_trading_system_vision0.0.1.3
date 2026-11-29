"""Historical backtesting and replay data services."""

from __future__ import annotations

import importlib
import inspect
import json
import pkgutil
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
STRATEGIES_DIR = PROJECT_ROOT / "backend" / "analyzers" / "strategies"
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


def _discover_backtest_strategies() -> Dict[str, Dict[str, Any]]:
    """Load concrete backtesting.Strategy subclasses from the strategies package.

    Strategy modules can optionally define ``backtest_id``, ``backtest_name``,
    ``backtest_description``, and ``backtest_default_config`` on the class.
    Each default-config key must also be a class-level strategy parameter.
    """
    strategies: Dict[str, Dict[str, Any]] = {}
    package = "backend.analyzers.strategies"

    for module_info in pkgutil.iter_modules([str(STRATEGIES_DIR)]):
        module = importlib.import_module(f"{package}.{module_info.name}")
        for _, candidate in inspect.getmembers(module, inspect.isclass):
            if (
                candidate is Strategy
                or not issubclass(candidate, Strategy)
                or candidate.__module__ != module.__name__
                or inspect.isabstract(candidate)
            ):
                continue

            strategy_id = str(
                getattr(candidate, "backtest_id", f"strategy.{candidate.__name__.lower()}")
            ).strip()
            if not strategy_id:
                raise ValueError("INVALID_STRATEGY_ID")
            default_config = getattr(candidate, "backtest_default_config", {})
            if not isinstance(default_config, dict) or any(
                not isinstance(key, str) or not key.isidentifier() or key.startswith("_")
                for key in default_config
            ) or any(not hasattr(candidate, key) for key in default_config):
                raise ValueError(f"INVALID_STRATEGY_CONFIG: {strategy_id}")
            if strategy_id in strategies:
                raise ValueError(f"DUPLICATE_STRATEGY_ID: {strategy_id}")

            strategies[strategy_id] = {
                "class": candidate,
                "name": str(getattr(candidate, "backtest_name", candidate.__name__)),
                "description": str(getattr(candidate, "backtest_description", "")),
                "default_config": dict(default_config),
            }

    return strategies


class BacktestManager:
    def __init__(self) -> None:
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def catalog(self) -> Dict[str, Any]:
        strategies = [
            {
                "id": strategy_id,
                "name": strategy["name"],
                "description": strategy["description"],
                "default_config": strategy["default_config"],
            }
            for strategy_id, strategy in sorted(_discover_backtest_strategies().items())
        ]
        return {
            "success": True,
            "strategies": strategies,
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

            symbol = str(request["symbol"])
            timeframe = str(request["timeframe"])
            strategy_id = str(request["strategy_id"])
            discovered_strategies = _discover_backtest_strategies()
            discovered = discovered_strategies.get(strategy_id)
            if discovered is None:
                raise ValueError("UNKNOWN_STRATEGY")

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

            config = request.get("strategy_params")
            if config is None:
                config = {}
            if not isinstance(config, dict):
                raise ValueError("INVALID_STRATEGY_CONFIG")
            default_config = discovered["default_config"]
            if set(config) - set(default_config):
                raise ValueError("INVALID_STRATEGY_CONFIG")
            effective_config = {**default_config, **config}
            if strategy_id == "strategy.rsi":
                length = int(effective_config["length"])
                overbought = float(effective_config["overbought"])
                oversold = float(effective_config["oversold"])
                stop_loss_pct = float(effective_config["stop_loss_pct"])
                take_profit_pct = float(effective_config["take_profit_pct"])
                if length < 1 or not 0 <= oversold < overbought <= 100:
                    raise ValueError("INVALID_STRATEGY_CONFIG")
                if stop_loss_pct <= 0 or take_profit_pct <= 0:
                    raise ValueError("INVALID_STRATEGY_CONFIG")
                effective_config = {
                    "length": length,
                    "overbought": overbought,
                    "oversold": oversold,
                    "stop_loss_pct": stop_loss_pct,
                    "take_profit_pct": take_profit_pct,
                }
            strategy = discovered["class"]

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
            ).run(**effective_config)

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
                "strategy_params": effective_config,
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
