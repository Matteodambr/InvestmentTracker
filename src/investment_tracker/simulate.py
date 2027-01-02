import math

import yfinance as yf

from investment_tracker.fx import current_eur_rate
from investment_tracker.models import Position

_CURRENT_PRICE_FIELDS = (
    "postMarketPrice",
    "preMarketPrice",
    "currentPrice",
    "regularMarketPrice",
    "navPrice",
)


def parse_simulation_spec(spec: str) -> tuple[str, float]:
    """Parse a `SYMBOL:AMOUNT` spec, e.g. "EUDF.DE:1500"."""
    if ":" not in spec:
        raise ValueError(f"Invalid --simulate value '{spec}', expected SYMBOL:AMOUNT (e.g. EUDF.DE:1500)")

    symbol, _, amount_str = spec.partition(":")
    symbol = symbol.strip()
    if not symbol:
        raise ValueError(f"Invalid --simulate value '{spec}': missing symbol")

    try:
        amount = float(amount_str.strip())
    except ValueError:
        raise ValueError(f"Invalid --simulate value '{spec}': '{amount_str}' is not a number") from None

    if not math.isfinite(amount) or amount <= 0:
        raise ValueError(f"Invalid --simulate value '{spec}': amount must be positive")

    return symbol, amount


def build_simulated_position(symbol: str, amount_eur: float) -> Position:
    """Build a hypothetical Position by spending `amount_eur` on `symbol` at its current price."""
    ticker = yf.Ticker(symbol)
    try:
        info = ticker.info
    except Exception as exc:
        raise ValueError(f"Could not fetch data for '{symbol}': {exc}") from exc

    price = next((info.get(field) for field in _CURRENT_PRICE_FIELDS if info.get(field)), None)
    if price is None or not math.isfinite(price) or price <= 0:
        raise ValueError(f"Could not fetch a current price for '{symbol}'")

    price *= current_eur_rate(info.get("currency"))
    quantity = amount_eur / price
    return Position(symbol=symbol, quantity=quantity, avg_cost_basis=price, simulated=True)
