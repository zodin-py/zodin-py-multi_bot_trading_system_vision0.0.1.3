"""Indicators service — fetches indicators via ccxt REST (OHLCV candles needed)."""

from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Optional

import ccxt
import pandas as pd

from backend import config

logger = logging.getLogger(__name__)


class IndicatorService:
    """Fetch technical indicators (RSI, MACD, EMA) from OHLCV candles.

    Uses CCXT to fetch OHLCV candles (50 most recent) and computes
    indicator arrays locally via pandas.
    """

    def __init__(self, lookback: int = 1000) -> None:
        self._lookback = lookback
        # RSI parameters come from config (length + source), e.g. length=14, source=close
        self._rsi_params: Dict[str, Any] = dict(config.INDICATOR_PARAMS.get('rsi', {}))
        self._rsi_length: int = int(self._rsi_params.get('length', 14))
        self._rsi_source: str = str(self._rsi_params.get('source', 'close')).strip().lower()
        # Wiederverwendbare ccxt-Instanzen (pro Service-Instanz, die die App
        # genau einmal erzeugt): jede neue ccxt-Instanz lädt sonst komplett die
        # Marktliste (~2-3s pro Request statt ~0,3s).
        self._binance = None
        self._bybit = None

    def _get_binance(self):
        if self._binance is None:
            self._binance = ccxt.binance({
                'enableRateLimit': True,
                'timeout': 20000,
                'options': {'defaultType': 'spot'},
            })
        return self._binance

    def _get_bybit(self):
        if self._bybit is None:
            self._bybit = ccxt.bybit({
                'enableRateLimit': True,
                'timeout': 20000,
            })
        return self._bybit

    @staticmethod
    def _normalize_coin(coin: str) -> Optional[str]:
        """Normalize coin symbol to BTC/USDT format."""
        symbol = coin.strip().upper()
        if symbol.endswith('/USDT'):
            return symbol
        if not symbol.endswith('USDT'):
            return symbol + 'USDT'
        return symbol[:-4] + '/USDT'

    @staticmethod
    def _format_symbol_for_response(symbol: str) -> str:
        """Format symbol for API response (BTCUSDT -> BTC/USDT)."""
        if '/' in symbol:
            return symbol
        if symbol.endswith("USDT") and len(symbol) > 4:
            return symbol[:-4] + "/" + symbol[-4:]
        return symbol

    @staticmethod
    def _normalize_timeframe(tf: str) -> str:
        """Normalize timeframe string."""
        tf_lower = tf.strip().lower()
        mapping = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"}
        return mapping.get(tf_lower, "1h")

    def get_indicators(self, coin: str, timeframe: str = "1h") -> Optional[Dict[str, Any]]:
        """Return historical indicator values and the latest MACD/EMA values.

        Returns dict with arrays for rsi, macd, signal, hist, ema, plus metadata.
        """
        try:
            symbol = self._normalize_coin(coin)
            if symbol is None:
                return None

            tf = self._normalize_timeframe(timeframe)

            # Fetch the chart's complete available history (cached exchange instances).
            exchange = self._get_binance()
            try:
                raw = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=self._lookback)
            except Exception:
                # Retry with bybit as fallback
                bybit = self._get_bybit()
                raw = bybit.fetch_ohlcv(symbol, timeframe=timeframe, limit=self._lookback)

            if len(raw) < self._rsi_length + 1:
                return None

            raw = self._normalize_ohlcv(raw)
            if len(raw) < self._rsi_length + 1:
                return None

            # Compute indicators — RSI uses the configured length + source
            source = self._rsi_source
            closes = self._extract_source_series(raw, source)
            df = pd.DataFrame({"close": closes})

            # Compute indicators
            rsi_by_index = self._compute_rsi_values(df["close"], period=self._rsi_length)
            rsi_data = [
                {"timestamp": int(candle[0]), "value": round(rsi_by_index[index], 2)}
                for index, candle in enumerate(raw)
                if rsi_by_index[index] is not None
            ]
            rsi_vals = [point["value"] for point in rsi_data]
            macd_vals, signal_vals, hist_vals = self._compute_macd(df["close"])
            ema_vals = self._compute_ema(df["close"])

            return {
                "rsi": rsi_vals,
                "rsi_data": rsi_data,
                "period": self._rsi_length,
                "indicator": "RSI",
                "macd": macd_vals,
                "signal": signal_vals,
                "hist": hist_vals,
                "ema": ema_vals,
                "timeframe": tf,
                "symbol": self._format_symbol_for_response(symbol),
            }

        except Exception as e:
            logger.warning(f"Failed to get indicators for {coin}/{timeframe}: {e}")
            return None

    @staticmethod
    def _extract_source_series(raw: List[List[float]], source: str = "close") -> List[float]:
        """Extract the price series for the configured RSI source from OHLCV candles.

        OHLCV column order: [timestamp, open, high, low, close, volume].
        Default source is 'close' (TradingView default for RSI).
        """
        source_map = {
            "open": 1,
            "high": 2,
            "low": 3,
            "close": 4,
        }
        idx = source_map.get(source, 4)
        return [float(c[idx]) for c in raw]

    @staticmethod
    def _normalize_ohlcv(raw: List[List[float]]) -> List[List[float]]:
        """Remove invalid rows, sort chronologically, and deduplicate timestamps."""
        normalized: Dict[int, List[float]] = {}
        for candle in raw:
            if not isinstance(candle, (list, tuple)) or len(candle) < 6:
                continue
            try:
                timestamp = int(candle[0])
                values = [float(value) for value in candle[:6]]
            except (TypeError, ValueError, OverflowError):
                continue
            if timestamp <= 0 or not all(math.isfinite(value) for value in values[1:]):
                continue
            normalized[timestamp] = [timestamp, *values[1:]]
        return [normalized[timestamp] for timestamp in sorted(normalized)]

    @staticmethod
    def _compute_rsi_values(closes: pd.Series, period: int = 14) -> List[Optional[float]]:
        """Compute RSI using Wilder smoothing, one value per input candle."""
        values = closes.tolist()
        rsi_values: List[Optional[float]] = [None] * len(values)
        if len(values) < period + 1:
            return rsi_values

        gains: List[float] = []
        losses: List[float] = []
        for previous, current in zip(values, values[1:]):
            if not math.isfinite(previous) or not math.isfinite(current):
                gains.append(0.0)
                losses.append(0.0)
                continue
            change = current - previous
            gains.append(max(change, 0.0))
            losses.append(max(-change, 0.0))

        avg_gain = sum(gains[:period]) / period
        avg_loss = sum(losses[:period]) / period

        def calculate(gain: float, loss: float) -> float:
            if loss == 0:
                return 100.0 if gain > 0 else 50.0
            if gain == 0:
                return 0.0
            rs = gain / loss
            return 100.0 - (100.0 / (1.0 + rs))

        rsi_values[period] = calculate(avg_gain, avg_loss)
        for index in range(period + 1, len(values)):
            gain = gains[index - 1]
            loss = losses[index - 1]
            avg_gain = ((avg_gain * (period - 1)) + gain) / period
            avg_loss = ((avg_loss * (period - 1)) + loss) / period
            rsi_values[index] = calculate(avg_gain, avg_loss)

        return rsi_values

    @staticmethod
    def _compute_rsi(closes: pd.Series, period: int = 14) -> List[float]:
        """Compute RSI using Wilder's smoothing."""
        values = IndicatorService._compute_rsi_values(closes, period)
        return [value for value in values if value is not None]

    @staticmethod
    def _compute_macd(
        closes: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
    ) -> tuple[List[float], List[float], List[float]]:
        """Compute MACD: (macd_line, signal_line, histogram)."""
        fast_ema = closes.ewm(span=fast, adjust=False).mean()
        slow_ema = closes.ewm(span=slow, adjust=False).mean()
        macd_line = fast_ema - slow_ema
        signal_line = macd_line.ewm(span=signal, adjust=False).mean()
        histogram = macd_line - signal_line
        return (
            macd_line.dropna().tolist()[-20:],
            signal_line.dropna().tolist()[-20:],
            histogram.dropna().tolist()[-20:],
        )

    @staticmethod
    def _compute_ema(closes: pd.Series, period: int = 20) -> List[float]:
        """Compute EMA."""
        ema = closes.ewm(span=period, adjust=False).mean()
        return ema.dropna().tolist()[-20:]
