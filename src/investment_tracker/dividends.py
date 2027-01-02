"""Estimate ordinary cash dividends from split-normalized trade quantities."""

import math
from collections import defaultdict
from datetime import date
from decimal import Decimal

from investment_tracker.fx import eur_rate_on_date, get_currency, quote_unit
from investment_tracker.market import current_market
from investment_tracker.models import Transaction


def fetch_dividend_estimates(
    symbol: str, transactions: list[Transaction], *, warnings: list[str],
) -> dict[date, float] | None:
    """Estimated gross EUR by ex-date. None means unavailable, {} means no income."""
    if not transactions:
        return {}
    actions = current_market().actions(symbol)
    if actions is None:
        warnings.append(f"Dividend and split history unavailable for {symbol}.")
        return None

    trades = sorted(transactions, key=lambda t: t.trade_date)

    by_date = defaultdict(Decimal)
    shares = Decimal(0)
    index = 0
    for raw_day, amount, currency in actions["dividends"]:
        ex_date = date.fromisoformat(raw_day)
        if ex_date > date.today():
            continue
        day = ex_date.strftime("%Y%m%d")
        # Ordinary cash dividends belong to holders before ex-date trading.
        while index < len(trades) and trades[index].trade_date < day:
            trade = trades[index]
            delta = Decimal(str(trade.quantity))
            shares += delta if trade.txn_type == "BUY" else -delta
            index += 1
        if shares <= 0:
            continue
        if not math.isfinite(amount) or amount < 0:
            return None
        if not amount:
            continue
        if not currency:
            currency = get_currency(symbol)
            if quote_unit(currency)[1] != 1.0:
                # The payout may be in major units even when the price is in pence.
                warnings.append(f"Ambiguous dividend units for {symbol}.")
                return None
        rate = eur_rate_on_date(currency, day)
        by_date[ex_date] += shares * Decimal(str(amount)) * Decimal(str(rate))
    return {day: float(amount) for day, amount in by_date.items()}
