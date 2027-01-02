import math

from investment_tracker.models import Position
from investment_tracker.quotes import QuoteBook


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


def build_simulated_position(symbol: str, amount_eur: float, *, quotes: QuoteBook) -> Position:
    """Build a hypothetical Position by spending `amount_eur` on `symbol` at its current price."""
    if not math.isfinite(amount_eur) or amount_eur <= 0:
        raise ValueError("Simulation amount must be finite and positive.")
    quote = quotes.value(symbol)
    if quote.price_eur is None:
        raise ValueError(f"Cannot simulate purchase: {', '.join(quote.issues)}.")
    quantity = amount_eur / quote.price_eur
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError("Simulation quantity is outside the supported range.")
    return Position(
        symbol=symbol,
        quantity=quantity,
        avg_cost_basis=quote.price_eur,
        simulated=True,
        listing_currency=quote.currency,
    )
