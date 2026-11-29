from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Signal:
    symbol: str
    action: Literal["BUY", "NO_TRADE"]
    reason: str
    candle_close_time: int
    price: float
    atr: float | None


@dataclass(frozen=True)
class TradePlan:
    symbol: str
    quote_amount: float
    stop_distance: float
    reward_ratio: float = 2.0


@dataclass(frozen=True)
class Rejection:
    symbol: str
    reason: str


@dataclass(frozen=True)
class Position:
    id: int
    signal_id: int
    symbol: str
    mode: str
    state: str
    qty: float
    entry_price: float
    stop_price: float
    target_price: float
    exit_price: float | None = None
    pnl: float = 0.0
    opened_at: str = ""
    closed_at: str | None = None
    client_order_id: str = ""
    entry_order_id: str | None = None
    oco_order_id: str | None = None
    take_profit_order_id: str | None = None
    stop_loss_order_id: str | None = None
    close_reason: str | None = None
