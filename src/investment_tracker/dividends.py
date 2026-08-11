import sys
from collections import defaultdict
from datetime import date

import yfinance as yf

from investment_tracker.models import Transaction


def fetch_dividend_totals(
    symbol: str, transactions: list[Transaction]
) -> tuple[float, dict[int, float]]:
    """Total dividends received, and the same total broken down by the
    calendar year of each ex-dividend date. One fetch, one replay pass.
    """
    if not transactions:
        return 0.0, {}

    try:
        dividend_series = yf.Ticker(symbol).dividends
    except Exception as exc:
        print(f"Warning: could not fetch dividend history for {symbol}: {exc}", file=sys.stderr)
        return 0.0, {}

    if dividend_series is None or dividend_series.empty:
        return 0.0, {}

    events = sorted(
        (_parse_trade_date(t.trade_date), t.quantity, t.txn_type) for t in transactions
    )

    total_dividends = 0.0
    by_year: dict[int, float] = defaultdict(float)
    for ex_date, per_share_amount in dividend_series.items():
        ex_date = ex_date.date() if hasattr(ex_date, "date") else ex_date
        shares_held = 0.0
        for txn_date, txn_quantity, txn_type in events:
            if txn_date > ex_date:
                break
            if txn_type == "BUY":
                shares_held += txn_quantity
            elif txn_type == "SELL":
                shares_held -= txn_quantity

        if shares_held > 0:
            amount = shares_held * float(per_share_amount)
            total_dividends += amount
            by_year[ex_date.year] += amount

    return total_dividends, dict(by_year)


def _parse_trade_date(trade_date: str) -> date:
    return date(int(trade_date[:4]), int(trade_date[4:6]), int(trade_date[6:8]))
