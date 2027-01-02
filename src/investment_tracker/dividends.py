"""Estimate ordinary cash dividends from split-normalized trade quantities."""

import math
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal

import pandas as pd
import yfinance as yf

from investment_tracker.fx import eur_rate_on_date, get_currency, quote_unit
from investment_tracker.importer import Split
from investment_tracker.models import Transaction


def _check_splits(
    symbol: str, series: pd.Series, first_trade: date, applied: tuple[Split, ...]
) -> None:
    requested = {s.effective_date: s.ratio for s in applied if s.symbol == symbol}
    for timestamp, ratio in series.items():
        day = timestamp.date()
        if not first_trade < day <= date.today():
            continue
        if day not in requested:
            print(
                f"Warning: {symbol} split on {day} (factor {ratio:g}). "
                "Assuming the export already reflects it. Verify the lots before "
                "using --apply-split.",
                file=sys.stderr,
            )
        elif not math.isclose(float(requested[day]), float(ratio), rel_tol=1e-6):
            raise ValueError(f"{symbol}: split factor conflicts with market data on {day}.")


def fetch_dividend_estimates(
    symbol: str, transactions: list[Transaction], *, splits: tuple[Split, ...] = ()
) -> dict[int, float] | None:
    """Estimated gross EUR by ex-date year. None means unavailable, {} means no income."""
    if not transactions:
        return {}
    try:
        ticker = yf.Ticker(symbol)
        dividends = ticker.dividends
        split_history = ticker.splits
    except Exception as exc:
        print(f"Warning: cannot fetch corporate actions for {symbol}: {exc}", file=sys.stderr)
        return None

    trades = sorted(transactions, key=lambda t: t.trade_date)
    if split_history is not None:
        _check_splits(symbol, split_history, date.fromisoformat(trades[0].trade_date), splits)
    else:
        print(f"Warning: split history unavailable for {symbol}.", file=sys.stderr)

    if dividends is None:
        return None
    if dividends.empty:
        return {}
    # Some listings have a payout currency distinct from their quote currency.
    if isinstance(dividends, pd.Series):
        dividends = dividends.to_frame(name="Dividends")
    if "Dividends" not in dividends:
        return None

    by_year = defaultdict(Decimal)
    shares = Decimal(0)
    index = 0
    for timestamp, row in dividends.sort_index().iterrows():
        ex_date = timestamp.date()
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
        try:
            amount = float(row["Dividends"])
        except (ValueError, TypeError):
            return None
        if not math.isfinite(amount) or amount < 0:
            return None
        if not amount:
            continue
        currency = row.get("currency")
        if pd.isna(currency) or not currency:
            currency = get_currency(symbol)
            if quote_unit(currency)[1] != 1.0:
                # The payout may be in major units even when the price is in pence.
                print(f"Warning: ambiguous dividend units for {symbol}.", file=sys.stderr)
                return None
        rate = eur_rate_on_date(currency, day)
        by_year[ex_date.year] += shares * Decimal(str(amount)) * Decimal(str(rate))
    return {year: float(amount) for year, amount in by_year.items()}
