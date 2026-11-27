"""Multi-Coin Strategy Analyzer.

Analyzes multiple coins across timeframes, determines market trends,
selects appropriate strategies from strategies_overview.json, and
evaluates valid trading setups.

Follows the workflow from Spec.md:
  Coins JSON → Marktanalyse → Markttrend → Strategieauswahl →
  Strategieausführung → Setup-Bewertung → nächster Coin → Gesamtergebnis
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.analyzers.base_analyzer import (
    AnalysisContext,
    AnalysisResult,
    BaseAnalyzer,
)
from backend.analyzers.engine import AnalysisEngine
from backend.analyzers.indicators.rsi import RSIIndicator
from backend.analyzers.patterns.doji import DojiPattern
from backend.analyzers.registry import AnalyzerRegistry


logger = logging.getLogger(__name__)


class MultiCoinStrategyAnalyzer(BaseAnalyzer):
    """Multi-coin strategy analyzer that processes a JSON file with up to 5 coins.

    For each coin, it performs:
    1. Technical analysis across timeframes (1D → 4H → 1H → 15M)
    2. Market trend determination (BULLISH/BEARISH/SIDEWAYS/UNCLEAR)
    3. Strategy selection from strategies_overview.json based on actual implementation
    4. Trading setup evaluation
    5. Structured output generation
    """

    def __init__(self, registry: Optional[AnalyzerRegistry] = None) -> None:
        """Initialize the analyzer with an optional registry.

        Args:
            registry: AnalyzerRegistry instance. If not provided, a new one will be
                      created internally (analyzers must be registered before analyze() is called).
        """
        super().__init__()
        self.registry = registry or AnalyzerRegistry()
        # Register default analyzers if not already registered
        if not self.registry.exists("indicator.rsi"):
            self.registry.register(RSIIndicator())
        if not self.registry.exists("pattern.doji"):
            self.registry.register(DojiPattern())
        self._engine: Optional[AnalysisEngine] = None

    def get_engine(self) -> AnalysisEngine:
        """Get or create the analysis engine linked to this registry."""
        if self._engine is None:
            self._engine = AnalysisEngine(self.registry)
        return self._engine

    def get_metadata(self) -> Dict[str, Any]:
        return {
            "id": "strategy.multi_coin",
            "name": "Multi-Coin Strategy Analyzer",
            "category": "strategy",
            "description":
                "Analyzes multiple coins across timeframes, determines market trends, "
                "selects appropriate strategies, and evaluates trading setups.",
            "icon": "trending_up",
            "config_fields": [
                "coins_json_path",
                "strategies_overview_path",
                "default_timeframe",
                "rsi_length",
                "rsi_overbought",
                "rsi_oversold",
            ],
            "default_config": {
                "coins_json_path": "",
                "strategies_overview_path": "",
                "default_timeframe": "1h",
                "rsi_length": 14,
                "rsi_overbought": 70,
                "rsi_oversold": 30,
            },
        }

    def get_default_config(self) -> Dict[str, Any]:
        return {
            "coins_json_path": "",
            "strategies_overview_path": "",
            "default_timeframe": "1h",
            "rsi_length": 14,
            "rsi_overbought": 70,
            "rsi_oversold": 30,
        }

    def validate_config(self, config: Dict[str, Any]) -> List[str]:
        """Validate the multi-coin strategy analyzer configuration."""
        errors: List[str] = []

        coins_json_path = config.get("coins_json_path", "")
        if not coins_json_path:
            errors.append("coins_json_path is required")
        elif not Path(coins_json_path).exists():
            errors.append(f"Coins JSON file not found: {coins_json_path}")

        strategies_overview_path = config.get("strategies_overview_path", "")
        if not strategies_overview_path:
            errors.append("strategies_overview_path is required")
        elif not Path(strategies_overview_path).exists():
            errors.append(f"Strategies overview file not found: {strategies_overview_path}")

        rsi_length = config.get("rsi_length", 14)
        if not isinstance(rsi_length, int) or rsi_length < 1:
            errors.append("rsi_length must be a positive integer")

        rsi_overbought = config.get("rsi_overbought", 70)
        if not isinstance(rsi_overbought, (int, float)) or rsi_overbought > 100 or rsi_overbought < 0:
            errors.append("rsi_overbought must be between 0 and 100")

        rsi_oversold = config.get("rsi_oversold", 30)
        if not isinstance(rsi_oversold, (int, float)) or rsi_oversold < 0 or rsi_overbought <= rsi_oversold:
            errors.append("rsi_oversold must be between 0 and 100 and less than rsi_overbought")

        return errors

    def _load_json_file(self, path: str) -> Optional[Dict[str, Any]]:
        """Load and parse a JSON file."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            logger.error(f"Error loading JSON file {path}: {e}")
            return None

    def _determine_market_trend(
        self,
        rsi_value: float,
        rsi_overbought: float,
        rsi_oversold: float,
        candles_1d: Optional[List[Dict]] = None,
        candles_4h: Optional[List[Dict]] = None,
        candles_1h: Optional[List[Dict]] = None,
        candles_15m: Optional[List[Dict]] = None,
    ) -> str:
        """Determine market trend based on RSI and price structure across timeframes.

        Returns one of: BULLISH, BEARISH, SIDEWAYS, UNCLEAR
        """
        # Analyze RSI signal
        rsi_signal = "UNCLEAR"
        if rsi_value <= rsi_oversold:
            rsi_signal = "BULLISH"
        elif rsi_value >= rsi_overbought:
            rsi_signal = "BEARISH"

        # If we have candle data, also check price structure
        if candles_1d or candles_4h or candles_1h or candles_15m:
            # Check higher timeframes first (top-down analysis)
            # 1D trend
            if candles_1d and len(candles_1d) > 20:
                # Simple higher highs/lows detection on 1D
                closes_1d = [float(c.get("close", 0)) for c in candles_1d[-20:]]
                highs_1d = [float(c.get("high", 0)) for c in candles_1d[-20:]]
                lows_1d = [float(c.get("low", 0)) for c in candles_1d[-20:]]

                # Check for higher highs and higher lows (bullish)
                has_higher_highs = all(
                    highs_1d[i] > highs_1d[i-1]
                    for i in range(1, len(highs_1d))
                )
                has_higher_lows = all(
                    lows_1d[i] > lows_1d[i-1]
                    for i in range(1, len(lows_1d))
                )

                # Check for lower highs and lower lows (bearish)
                has_lower_highs = all(
                    highs_1d[i] < highs_1d[i-1]
                    for i in range(1, len(highs_1d))
                )
                has_lower_lows = all(
                    lows_1d[i] < lows_1d[i-1]
                    for i in range(1, len(lows_1d))
                )

                if has_higher_highs and has_higher_lows:
                    return "BULLISH"
                elif has_lower_highs and has_lower_lows:
                    return "BEARISH"

            # If 1D not conclusive, check 4H
            if candles_4h and len(candles_4h) > 20:
                closes_4h = [float(c.get("close", 0)) for c in candles_4h[-20:]]
                if len(closes_4h) >= 2:
                    # Simple trend: consecutive higher closes = bullish, lower = bearish
                    increasing = sum(
                        1 for i in range(1, len(closes_4h))
                        if closes_4h[i] > closes_4h[i-1]
                    )
                    decreasing = sum(
                        1 for i in range(1, len(closes_4h))
                        if closes_4h[i] < closes_4h[i-1]
                    )
                    if increasing > decreasing * 1.5:
                        if rsi_signal != "BEARISH":
                            return "BULLISH"
                    elif decreasing > increasing * 1.5:
                        if rsi_signal != "BULLISH":
                            return "BEARISH"

            # Check 1H timeframe
            if candles_1h and len(candles_1h) > 20:
                closes_1h = [float(c.get("close", 0)) for c in candles_1h[-20:]]
                if len(closes_1h) >= 2:
                    increasing = sum(
                        1 for i in range(1, len(closes_1h))
                        if closes_1h[i] > closes_1h[i-1]
                    )
                    decreasing = sum(
                        1 for i in range(1, len(closes_1h))
                        if closes_1h[i] < closes_1h[i-1]
                    )
                    if increasing > decreasing * 1.5:
                        if rsi_signal != "BEARISH":
                            # Confirm with RSI
                            if rsi_signal == "BULLISH" or rsi_signal == "UNCLEAR":
                                return "BULLISH"
                    elif decreasing > increasing * 1.5:
                        if rsi_signal != "BULLISH":
                            return "BEARISH"

            # Check 15M for setup confirmation
            if candles_15m and len(candles_15m) > 20:
                # 15M is used for setup detection, not primary trend
                pass

        # Fall back to RSI signal
        if rsi_signal != "UNCLEAR":
            return rsi_signal

        return "SIDEWAYS"

    def _analyze_coin_timeframes(
        self,
        symbol: str,
        rsi_length: int,
        rsi_overbought: float,
        rsi_oversold: float,
        timeframes: List[str] = None,
        candles_1d: Optional[List[Dict]] = None,
        candles_4h: Optional[List[Dict]] = None,
        candles_1h: Optional[List[Dict]] = None,
        candles_15m: Optional[List[Dict]] = None,
    ) -> Dict[str, Any]:
        """Analyze a coin across the specified timeframes.

        Timeframes are analyzed top-down: 1D → 4H → 1H → 15M

        Candles can be provided per timeframe, or the method will attempt
        to use the engine with available context data.
        """
        if timeframes is None:
            timeframes = ["1d", "4h", "1h", "15m"]

        engine = self.get_engine()

        results: Dict[str, Any] = {
            "timeframe_analysis": {},
            "rsi_values": {},
            "market_trend": "UNCLEAR",
            "signals": [],
        }

        # Get candles for each timeframe
        # Use provided candles or attempt to analyze with engine
        candle_data = {
            "1d": candles_1d,
            "4h": candles_4h,
            "1h": candles_1h,
            "15m": candles_15m,
        }

        # Get candles for each timeframe using the engine
        # We'll use the engine to analyze available indicators
        for tf in timeframes:
            try:
                # Get candles for this timeframe
                tf_candles = candle_data.get(tf, [])

                # Run RSI analysis on this timeframe
                # If we have candles for this timeframe, use them;
                # otherwise pass what's available and let the engine handle it
                response = engine.run_analysis(
                    symbol=symbol,
                    timeframe=tf,
                    mode="current",
                    selected=[
                        {
                            "analyzer_id": "indicator.rsi",
                            "mode": "current",
                            "config": {
                                "length": rsi_length,
                                "source": "close",
                                "overbought": rsi_overbought,
                                "oversold": rsi_oversold,
                            },
                        }
                    ],
                    all_candles=tf_candles if tf_candles else [],
                )

                rsi_data = response.get("results", {}).get("indicator.rsi", {})
                rsi_value = None
                rsi_status = rsi_data.get("status", "error")

                if rsi_status == "success" and rsi_data.get("signals"):
                    latest_signal = rsi_data["signals"][-1]
                    rsi_value = latest_signal.get("price", 0)

                results["timeframe_analysis"][tf] = {
                    "rsi": rsi_value,
                    "rsi_status": rsi_status,
                    "signals": rsi_data.get("signals", []),
                }
                results["rsi_values"][tf] = rsi_value

            except Exception as e:
                logger.warning(f"Error analyzing {symbol} on timeframe {tf}: {e}")
                results["timeframe_analysis"][tf] = {
                    "rsi": None,
                    "rsi_status": "error",
                    "signals": [],
                }
                results["rsi_values"][tf] = None

        # Determine market trend using all timeframe data
        rsi_values = results["rsi_values"]
        primary_rsi = rsi_values.get("1h") or rsi_values.get("4h") or rsi_values.get("1d")

        if primary_rsi is not None:
            results["market_trend"] = self._determine_market_trend(
                rsi_value=primary_rsi,
                rsi_overbought=rsi_overbought,
                rsi_oversold=rsi_oversold,
            )

        # Collect all signals
        all_signals = []
        for tf_result in results["timeframe_analysis"].values():
            all_signals.extend(tf_result.get("signals", []))

        results["signals"] = all_signals

        return results

    def _select_strategy(
        self,
        market_trend: str,
        strategies_overview: Dict[str, Any],
        available_analyzers: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """Select the most appropriate strategy based on market trend.

        Uses the actual implemented strategies from the registry,
        not just names from strategies_overview.json
        """
        if not strategies_overview:
            return None

        # Map market conditions to strategy types based on actual implementations
        strategy_mapping = {
            "BULLISH": [
                "trend_following",
                "ema_pullback",
                "rsi_oversold_reversal",
            ],
            "BEARISH": [
                "mean_reversion",
                "rsi_overbought_reversal",
                "no_short_strategy",
            ],
            "SIDEWAYS": [
                "range_trading",
                "mean_reversion",
                "doji_pattern",
            ],
            "UNCLEAR": [
                "no_strategy",
                "wait_for_clear_trend",
            ],
        }

        trend_strategies = strategy_mapping.get(market_trend, [])

        # Find matching strategies from available analyzers
        # and strategies_overview
        matched = []
        for strategy_info in strategies_overview.get("strategies", []):
            strategy_name = strategy_info.get("name", "").lower()
            description = strategy_info.get("description", "").lower()
            suitable_conditions = strategy_info.get("suitable_conditions", [])

            # Check if this strategy matches our market trend
            for trend_key, strategy_types in strategy_mapping.items():
                for st in strategy_types:
                    if st in strategy_name or st in description or st in suitable_conditions:
                        if trend_key == market_trend or market_trend == "UNCLEAR":
                            # Check if the strategy is actually implemented
                            is_implemented = any(
                                analyzer.get("id", "").lower().endswith(strategy_name)
                                or analyzer.get("name", "").lower() == strategy_name
                                for analyzer in available_analyzers
                            )
                            if is_implemented:
                                matched.append(strategy_info)
                                break
                        break

        # If no direct match, find any implemented strategy
        if not matched:
            for analyzer in available_analyzers:
                analyzer_id = analyzer.get("id", "").lower()
                analyzer_name = analyzer.get("name", "").lower()

                # Map analyzer names to strategy types
                for strategy_info in strategies_overview.get("strategies", []):
                    strategy_name = strategy_info.get("name", "").lower()
                    if (analyzer_id == strategy_name
                            or analyzer_name == strategy_name
                            or strategy_name in analyzer_id
                            or strategy_name in analyzer_name):
                        matched.append(strategy_info)
                        break

        # Return the first matched strategy or None
        return matched[0] if matched else None

    def _check_trading_setup(
        self,
        symbol: str,
        rsi_oversold: float,
        rsi_overbought: float,
        selected_strategy: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Check if a valid trading setup exists for the selected strategy.

        Returns trade information including entry, stop loss, take profit,
        or indicates NO_TRADE if no valid setup exists.
        """
        strategy_name = selected_strategy.get("name", "").lower()

        # Default: no trade found
        trade_info = {
            "entry": None,
            "stop_loss": None,
            "take_profit": None,
            "risk_reward_ratio": None,
            "status": "NO_TRADE",
            "reason": "",
        }

        # Check RSI-based setups
        if "rsi" in strategy_name:
            # Look for RSI analysis using the engine
            try:
                engine = self.get_engine()

                rsi_response = engine.run_analysis(
                    symbol=symbol,
                    timeframe="1h",
                    mode="current",
                    selected=[
                        {
                            "analyzer_id": "indicator.rsi",
                            "mode": "current",
                            "config": {
                                "length": 14,
                                "source": "close",
                                "overbought": rsi_overbought,
                                "oversold": rsi_oversold,
                            },
                        }
                    ],
                    all_candles=[],
                )

                rsi_data = rsi_response.get("results", {}).get("indicator.rsi", {})
                if rsi_data.get("status") == "success" and rsi_data.get("signals"):
                    latest_signal = rsi_data["signals"][-1]
                    signal_type = latest_signal.get("type", "")
                    rsi_value = latest_signal.get("details", {}).get("rsi_value", 0)
                    price = latest_signal.get("price", 0)

                    # Bullish setup: RSI oversold
                    if signal_type == "rsi_oversold" and rsi_value <= rsi_oversold:
                        # Calculate simple SL/TP based on recent price action
                        # For now, use a fixed risk:reward ratio
                        trade_info = {
                            "entry": price,
                            "stop_loss": round(price * 0.98, 2),  # 2% SL
                            "take_profit": round(price * 1.04, 2),  # 4% TP
                            "risk_reward_ratio": 2.0,
                            "status": "TRADE_FOUND",
                            "reason": f"RSI oversold at {rsi_value:.1f}, bullish entry setup",
                        }
                    # Bearish setup: RSI overbought (but we only consider Long/Buy)
                    elif signal_type == "rsi_overbought" and rsi_value >= rsi_overbought:
                        # Skip short trades as per spec rule 7
                        pass

            except Exception as e:
                logger.warning(f"Error checking RSI setup for {symbol}: {e}")

        # Check pattern-based setups
        if "pattern" in strategy_name:
            # Look for doji or other pattern analysis
            try:
                engine = self.get_engine()

                # Check for doji pattern
                pattern_response = engine.run_analysis(
                    symbol=symbol,
                    timeframe="1h",
                    mode="current",
                    selected=[
                        {
                            "analyzer_id": "pattern.doji",
                            "mode": "current",
                            "config": {
                                "body_ratio_threshold": 0.1,
                            },
                        }
                    ],
                    all_candles=[],
                )

                pattern_data = pattern_response.get("results", {}).get("pattern.doji", {})
                if pattern_data.get("status") == "success" and pattern_data.get("signals"):
                    latest_signal = pattern_data["signals"][-1]
                    price = latest_signal.get("price", 0)

                    # Doji in sideways market might indicate reversal
                    trade_info = {
                        "entry": price,
                        "stop_loss": round(price * 0.97, 2),  # 3% SL
                        "take_profit": round(price * 1.03, 2),  # 3% TP
                        "risk_reward_ratio": 1.0,
                        "status": "TRADE_FOUND",
                        "reason": "Doji pattern detected, potential reversal setup",
                    }

            except Exception as e:
                logger.warning(f"Error checking pattern setup for {symbol}: {e}")

        # If no specific setup found but we have a bullish trend, consider a basic entry
        if trade_info["status"] == "NO_TRADE":
            # Check if market is bullish and no strong signals against
            # This is a fallback - only Long/Buy as per spec rule 7
            # We'll mark it as no trade unless we have clear signals
            pass

        return trade_info

    def analyze(
        self,
        context: AnalysisContext,
        config: Dict[str, Any],
    ) -> AnalysisResult:
        """Run multi-coin strategy analysis.

        Main entry point: processes coins JSON, analyzes each coin,
        determines trends, selects strategies, and evaluates setups.

        Args:
            context: AnalysisContext - symbol should be set to 'MULTI_COIN'
            config: Configuration dict with coins_json_path, strategies_overview_path, etc.

        Returns:
            AnalysisResult with analysis for each coin
        """
        coins_json_path = config.get("coins_json_path", "")
        strategies_overview_path = config.get("strategies_overview_path", "")
        rsi_length = config.get("rsi_length", 14)
        rsi_overbought = config.get("rsi_overbought", 70)
        rsi_oversold = config.get("rsi_oversold", 30)

        # Load strategies overview
        strategies_overview = self._load_json_file(strategies_overview_path) or {}

        # Load coins data
        coins_data = self._load_json_file(coins_json_path)
        if not coins_data:
            return AnalysisResult(
                analyzer_id="strategy.multi_coin",
                symbol=context.symbol,
                timeframe=context.timeframe,
                mode=context.mode,
                status="error",
                signals=[],
            )

        coins = coins_data.get("coins", [])
        if not coins:
            return AnalysisResult(
                analyzer_id="strategy.multi_coin",
                symbol=context.symbol,
                timeframe=context.timeframe,
                mode=context.mode,
                status="error",
                signals=[],
            )

        # Get available analyzers from registry
        available_analyzers = self.registry.list_all()

        # Process each coin
        coin_results = []
        market_stats = {
            "total_coins": len(coins),
            "bullish": 0,
            "bearish": 0,
            "sideways": 0,
            "unclear": 0,
            "trades_found": 0,
            "strategy_usage": defaultdict(int),
        }

        # Extract candle data from context for top-down analysis
        # The context has all_candles which we'll use for each coin's analysis
        all_candles = context.candles if hasattr(context, 'candles') else []

        for coin in coins:
            coin_name = coin.get("coin_name", "Unknown")
            symbol = coin.get("symbol", "UNKNOWN")
            rank = coin.get("rank", 0)
            reason = coin.get("reason", "")

            # Analyze this coin across timeframes
            # Pass candle data from context for top-down analysis
            analysis = self._analyze_coin_timeframes(
                symbol=symbol,
                rsi_length=rsi_length,
                rsi_overbought=rsi_overbought,
                rsi_oversold=rsi_oversold,
                candles_1d=all_candles,  # 1D candles (would need separate data in practice)
                candles_4h=all_candles,  # 4H candles
                candles_1h=all_candles,  # 1H candles
                candles_15m=all_candles,  # 15M candles
            )

            # Determine market trend
            market_trend = analysis.get("market_trend", "UNCLEAR")

            # Select appropriate strategy
            selected_strategy = self._select_strategy(
                market_trend=market_trend,
                strategies_overview=strategies_overview,
                available_analyzers=available_analyzers,
            )

            # Check for trading setup
            trade_info = self._check_trading_setup(
                symbol=symbol,
                rsi_oversold=rsi_oversold,
                rsi_overbought=rsi_overbought,
                selected_strategy=selected_strategy or {},
            )

            # Update strategy usage count
            if selected_strategy:
                strategy_name = selected_strategy.get("name", "unknown")
                market_stats["strategy_usage"][strategy_name] += 1

            # Determine trade status
            trade_status = trade_info.get("status", "NO_TRADE")
            if trade_status == "TRADE_FOUND":
                market_stats["trades_found"] += 1

            # Track market trends
            if market_trend == "BULLISH":
                market_stats["bullish"] += 1
            elif market_trend == "BEARISH":
                market_stats["bearish"] += 1
            elif market_trend == "SIDEWAYS":
                market_stats["sideways"] += 1
            else:
                market_stats["unclear"] += 1

            # Build coin result
            coin_result = {
                "coin": f"{coin_name} ({symbol})",
                "market_trend": market_trend,
                "timeframe_analysis": analysis.get("timeframe_analysis", {}),
                "selected_strategy": selected_strategy.get("name", "None") if selected_strategy else "None",
                "strategy_path": selected_strategy.get("path", "None") if selected_strategy else "None",
                "trade_status": trade_status,
                "entry": trade_info.get("entry"),
                "stop_loss": trade_info.get("stop_loss"),
                "take_profit": trade_info.get("take_profit"),
                "risk_reward": trade_info.get("risk_reward_ratio"),
                "reason": trade_info.get("reason", f"Analyzed {symbol} across timeframes"),
            }

            coin_results.append(coin_result)

        # Generate overall evaluation
        total = market_stats["total_coins"]
        overall_result = {
            "total_coins_analyzed": total,
            "bullish_coins": market_stats["bullish"],
            "bearish_coins": market_stats["bearish"],
            "sideways_coins": market_stats["sideways"],
            "unclear_coins": market_stats["unclear"],
            "total_trades_found": market_stats["trades_found"],
            "strategy_usage": dict(market_stats["strategy_usage"]),
            "best_coin": None,
            "most_used_strategy": None,
        }

        # Find coin with best setup
        trade_coins = [
            i for i, r in enumerate(coin_results) if r.get("trade_status") == "TRADE_FOUND"
        ]
        if trade_coins:
            # Sort by risk/reward ratio if available
            trade_coin_results = [
                (i, coin_results[i]) for i in trade_coins
            ]
            # Filter those with valid risk/reward
            valid_trades = [
                (i, r) for i, r in trade_coin_results
                if r.get("risk_reward") is not None and r.get("risk_reward", 0) > 0
            ]
            if valid_trades:
                # Return the one with best risk/reward
                best = max(valid_trades, key=lambda x: x[1].get("risk_reward", 0))
                overall_result["best_coin"] = coin_results[best[0]]["coin"]
            elif trade_coins:
                overall_result["best_coin"] = coin_results[trade_coins[0]]["coin"]

        # Find most used strategy
        if market_stats["strategy_usage"]:
            overall_result["most_used_strategy"] = max(
                market_stats["strategy_usage"].items(),
                key=lambda x: x[1]
            )[0]

        # Check if NO_TRADE_FOUND overall
        if market_stats["trades_found"] == 0:
            overall_result["overall_status"] = "NO_TRADE_FOUND"
        else:
            overall_result["overall_status"] = "TRADES_FOUND"

        # Build final signals list
        all_signals = []
        for coin_result in coin_results:
            if coin_result.get("trade_status") == "TRADE_FOUND":
                signal = {
                    "coin": coin_result["coin"],
                    "entry": coin_result["entry"],
                    "stop_loss": coin_result["stop_loss"],
                    "take_profit": coin_result["take_profit"],
                    "risk_reward": coin_result["risk_reward"],
                    "strategy": coin_result["selected_strategy"],
                    "market_trend": coin_result["market_trend"],
                }
                all_signals.append(signal)

        return AnalysisResult(
            analyzer_id="strategy.multi_coin",
            symbol=context.symbol,
            timeframe=context.timeframe,
            mode=context.mode,
            status="success",
            signals=all_signals,
            series=coin_results,
        )