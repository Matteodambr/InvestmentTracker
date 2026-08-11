import sys

import yfinance as yf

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

    if amount <= 0:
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
    if price is None:
        raise ValueError(f"Could not fetch a current price for '{symbol}'")

    currency = info.get("currency") or "EUR"
    if currency != "EUR":
        eur_rate = _eur_conversion_rate(currency)
        price *= eur_rate

    quantity = amount_eur / price
    return Position(symbol=symbol, quantity=quantity, avg_cost_basis=price, simulated=True)


def _eur_conversion_rate(currency: str) -> float:
    try:
        fx = yf.Ticker(f"EUR{currency}=X")
        info = fx.info
        quote = info.get("currentPrice") or info.get("regularMarketPrice")
        if quote:
            return 1.0 / quote
        print(f"Warning: no EUR/{currency} rate available; treating as 1:1", file=sys.stderr)
    except Exception as exc:
        print(f"Warning: could not fetch EUR/{currency} rate: {exc}; treating as 1:1", file=sys.stderr)
    return 1.0
