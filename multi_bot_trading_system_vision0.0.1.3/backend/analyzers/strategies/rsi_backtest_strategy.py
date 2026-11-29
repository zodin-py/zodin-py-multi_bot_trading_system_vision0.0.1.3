"""Backtesting implementation of the Wilder RSI strategy."""

from __future__ import annotations

import pandas as pd
from backtesting import Strategy


class RsiBacktestStrategy(Strategy):
    backtest_id = "strategy.rsi"
    backtest_name = "RSI"
    backtest_description = "Adapter for the existing Wilder RSI analyzer"
    backtest_default_config = {
        "length": 14,
        "overbought": 70,
        "oversold": 30,
        "stop_loss_pct": 2.0,
        "take_profit_pct": 4.0,
    }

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
