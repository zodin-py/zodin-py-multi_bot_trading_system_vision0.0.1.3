from backend import config
from backend.trading.models import Rejection, Signal, TradePlan


def build_plan(
    signal: Signal,
    equity: float,
    free_usdc: float,
    open_positions: int,
    symbol_already_open: bool = False,
    cooldown_active: bool = False,
) -> TradePlan | Rejection:
    if signal.action != "BUY":
        return Rejection(signal.symbol, signal.reason)
    if symbol_already_open:
        return Rejection(signal.symbol, "Positionslimit: Coin hat bereits eine offene Position")
    if cooldown_active:
        return Rejection(signal.symbol, "Cooldown: Stop-Loss-Pause für diesen Coin ist aktiv")
    if signal.atr is None or signal.atr <= 0 or signal.price <= 0:
        return Rejection(signal.symbol, "Risiko: ATR fehlt oder ist ungültig")

    stop_distance = 1.5 * signal.atr
    stop_pct = stop_distance / signal.price
    if stop_pct < 0.008:
        return Rejection(signal.symbol, "Risiko: Stop-Abstand liegt unter 0,8 %")
    if stop_pct > 0.05:
        return Rejection(signal.symbol, "Risiko: Stop-Abstand liegt über 5 %")

    max_positions = int(getattr(config.config, "MAX_OPEN_POSITIONS", 3))
    if open_positions >= max_positions:
        return Rejection(signal.symbol, "Positionslimit: maximale offene Positionen erreicht")

    risk_percent = float(getattr(config.config, "RISK_PER_TRADE_PERCENT", 0.5))
    max_position_percent = float(getattr(config.config, "MAX_POSITION_PERCENT", 20))
    risk_amount = equity * (risk_percent / 100)
    quote_amount = risk_amount / stop_pct
    quote_amount = min(
        quote_amount,
        equity * (max_position_percent / 100),
        free_usdc,
    )

    minimum_order = float(getattr(config.config, "BINANCE_MIN_NOTIONAL_USDC", 5.0))
    if quote_amount < minimum_order:
        return Rejection(signal.symbol, "Risiko: Betrag liegt unter der Mindestorder")

    return TradePlan(
        symbol=signal.symbol,
        quote_amount=round(quote_amount, 8),
        stop_distance=round(stop_distance, 8),
    )
