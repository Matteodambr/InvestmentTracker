"""Estimate ordinary cash dividends from split-normalized trade quantities."""

import math
from collections import defaultdict
from datetime import date
from decimal import Decimal

import pandas as pd

from investment_tracker.fx import daily_eur_rates, eur_rate_on_date, get_currency, quote_unit
from investment_tracker.importer import Split
from investment_tracker.market import current_market
from investment_tracker.models import Transaction


def _share_units(
    symbol: str, trades: list[Transaction], split_day: date, splits: dict[date, float]
) -> str:
    """Identify the units of trades before a split: 'current', 'original' or 'unknown'.

    Yahoo closes use current share units. A price in original units differs from them
    by every later split. Small ratios are hard to tell from a normal daily range, so
    each trade must sit clearly nearer to one of the two.
    """
    earlier = [t for t in trades if date.fromisoformat(t.trade_date) < split_day]
    days = pd.DatetimeIndex([date.fromisoformat(t.trade_date) for t in earlier])
    try:
        closes = current_market().closes(symbol, days[0].date(), days[-1].date())
        rates = daily_eur_rates(get_currency(symbol), days)
    except ValueError:
        return "unknown"
    found = set()
    for day, rate, trade in zip(days, rates, earlier, strict=True):
        close = closes.get(day, float("nan")) * rate
        if not close > 0 or not trade.price_eur:
            return "unknown"
        shift = math.log(math.prod(r for d, r in splits.items() if d > day.date()))
        observed = math.log(trade.price_eur / close)
        if abs(observed) < 0.3 * abs(shift):
            found.add("current")
        elif abs(observed - shift) < 0.3 * abs(shift):
            found.add("original")
        else:
            return "unknown"
    return found.pop() if len(found) == 1 else "unknown"


def _check_splits(
    symbol: str, events: list[list], trades: list[Transaction], applied: tuple[Split, ...],
    warnings: list[str],
) -> None:
    requested = {s.effective_date: s.ratio for s in applied if s.symbol == symbol}
    first_trade = date.fromisoformat(trades[0].trade_date)
    splits = {
        day: ratio for raw_day, ratio in events
        if first_trade < (day := date.fromisoformat(raw_day)) <= date.today() and ratio > 0
    }
    for day, ratio in splits.items():
        if day in requested:
            if not math.isclose(float(requested[day]), ratio, rel_tol=1e-6):
                raise ValueError(f"{symbol}: split factor conflicts with market data on {day}.")
            continue
        units = _share_units(symbol, trades, day, splits)
        if units == "current":
            continue
        option = f"--apply-split {symbol}:{day:%Y%m%d}:{ratio:.10g}"
        if units == "original":
            warnings.append(
                f"{symbol} trades before the {day} split (factor {ratio:g}) use the original "
                f"share units. Daily history, income and any of those shares still held are misstated "
                f"until you add {option}."
            )
        else:
            warnings.append(
                f"{symbol} split on {day} (factor {ratio:g}). Recorded prices do not show "
                f"whether the export reflects it. Check the lots before using {option}."
            )


def fetch_dividend_estimates(
    symbol: str, transactions: list[Transaction], *, splits: tuple[Split, ...] = (),
    warnings: list[str],
) -> dict[int, float] | None:
    """Estimated gross EUR by ex-date year. None means unavailable, {} means no income."""
    if not transactions:
        return {}
    actions = current_market().actions(symbol)
    if actions is None:
        warnings.append(f"Dividend and split history unavailable for {symbol}.")
        return None

    trades = sorted(transactions, key=lambda t: t.trade_date)
    _check_splits(symbol, actions["splits"], trades, splits, warnings)

    by_year = defaultdict(Decimal)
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
        by_year[ex_date.year] += shares * Decimal(str(amount)) * Decimal(str(rate))
    return {year: float(amount) for year, amount in by_year.items()}
