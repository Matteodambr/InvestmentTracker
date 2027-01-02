"""Bring trades to current share units, using recorded prices to detect unadjusted splits.

Yahoo closes always use current share units. A trade price that still uses older units
differs from the close of its day by every split the export does not reflect.
"""

import io
import math
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from investment_tracker.importer import (
    PortfolioImport, PortfolioImportError, Split, Trade, apply_splits, check_balances, read_portfolio,
)
from investment_tracker.market import current_market

# A price must lie within this share of the smallest split, on a log scale.
_TOLERANCE = 0.3
# Below 5-for-4, a normal trading day can look like a split.
_SMALLEST = math.log(1.25) - 1e-9
_LOOKBACK = timedelta(days=5)


@dataclass(frozen=True)
class AdjustedPortfolio:
    portfolio: PortfolioImport
    applied: tuple[Split, ...]  # confirmed by the user or detected
    detected: tuple[Split, ...]
    notices: tuple[str, ...]  # what was adjusted automatically
    warnings: tuple[str, ...]  # splits that need the user's decision


def _plain_ratio(ratio: float) -> Fraction | None:
    """Return 10-for-1, 3-for-2 or 1-for-20, but not 1.281, which suggests a spin-off."""
    flipped = ratio < 1
    simple = Fraction(1 / ratio if flipped else ratio).limit_denominator(4)
    if not math.isclose(float(simple), 1 / ratio if flipped else ratio, rel_tol=1e-4):
        return None
    return 1 / simple if flipped else simple


def _remaining_splits(symbol: str, trades: list[Trade], given: dict[date, Decimal]) -> dict[date, float]:
    """Listed splits after the first trade that the user has not already settled."""
    actions = current_market().actions(symbol)
    remaining = {}
    for raw_day, ratio in actions["splits"] if actions else []:
        day = date.fromisoformat(raw_day)
        if not trades[0].trade_date < day <= date.today() or not 0 < ratio < math.inf or ratio == 1:
            continue
        if day not in given:
            remaining[day] = ratio
        elif given[day] != 1 and not math.isclose(float(given[day]), ratio, rel_tol=1e-6):
            raise PortfolioImportError(f"{symbol}: split factor conflicts with market data on {day}.")
    return dict(sorted(remaining.items()))


def _missing_splits(symbol: str, trades: list[Trade], splits: dict[date, float]) -> list[date] | None:
    """Splits the export does not reflect, or None if its prices do not settle it."""
    try:
        closes = current_market().closes(symbol, trades[0].trade_date - _LOOKBACK, date.today()).dropna()
    except ValueError:
        return None
    closes = {timestamp.date(): close for timestamp, close in closes.items() if close > 0}

    latest, ratio = list(splits.items())[-1]
    before = [close for day, close in closes.items() if day < latest]
    after = [close for day, close in closes.items() if day >= latest]
    if not before or not after:
        return None
    size = abs(math.log(ratio))
    if size >= _SMALLEST and abs(math.log(before[-1] / after[0] / ratio)) < _TOLERANCE * size:
        return None  # Yahoo has listed the split but not rescaled earlier closes yet.

    shifts = []
    for trade in trades:
        if trade.trade_date >= latest:
            continue
        recent = [day for day in closes if trade.trade_date - _LOOKBACK <= day <= trade.trade_date]
        if not recent:
            return None
        shifts.append((trade.trade_date, math.log(float(trade.price) / closes[max(recent)])))

    # An export reflects every split up to some date, so only the later ones can be missing.
    limit = _TOLERANCE * min(abs(math.log(r)) for r in splits.values())
    days = list(splits)
    matches = []
    for first in range(len(days) + 1):
        missing = days[first:]
        if all(
            abs(shift - sum(math.log(splits[d]) for d in missing if d > traded)) < limit
            for traded, shift in shifts
        ):
            matches.append(missing)
    return matches[0] if len(matches) == 1 else None


def _ratio_label(ratio: Fraction) -> str:
    return f"{ratio.numerator}-for-{ratio.denominator}"


def _review(symbol: str, trades: list[Trade], splits: dict[date, float]) -> tuple[list[Split], list[str], list[str]]:
    missing = _missing_splits(symbol, trades, splits)
    if missing == []:
        return [], [], []
    ratios = {day: _plain_ratio(splits[day]) for day in (splits if missing is None else missing)}
    clear = all(r is not None and abs(math.log(r)) >= _SMALLEST for r in ratios.values())
    if missing is not None and clear:
        found = [
            Split(symbol, day, Decimal(r.numerator) / Decimal(r.denominator)) for day, r in ratios.items()
        ]
        notices = []
        for day, ratio in ratios.items():
            count = sum(t.trade_date < day for t in trades)
            notices.append(
                f"{symbol}: applied the {_ratio_label(ratio)} split of {day} to {count} earlier "
                f"trade{'s' if count > 1 else ''} recorded in the old share units."
            )
        return found, notices, []

    warnings = []
    for day, ratio in ratios.items():
        listed = f"{symbol}: Yahoo lists a split on {day} (factor {splits[day]:g})"
        option = f"--apply-split {symbol}:{day:%Y%m%d}"
        if ratio is None:
            warnings.append(
                f"{listed}. This can be a spin-off, which leaves the number of shares unchanged. "
                f"Nothing was adjusted. Use {option}:1 to confirm that."
            )
        else:
            warnings.append(
                f"{listed}. Recorded prices do not show whether the export reflects it, so nothing was "
                f"adjusted. Use {option}:{splits[day]:.10g} to apply it, or {option}:1 if it is reflected."
            )
    return [], [], warnings


def adjust_portfolio(raw: bytes, given: tuple[Split, ...] = ()) -> AdjustedPortfolio:
    """Validate an export and bring it to current share units.

    A split supplied by the user settles its date. A ratio of 1 means no adjustment.
    """
    with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline="") as source:
        portfolio = read_portfolio(source)
    if not portfolio.trades:
        raise PortfolioImportError("No transactions found in the portfolio file.")
    portfolio = apply_splits(portfolio, given)

    by_symbol: dict[str, list[Trade]] = {}
    for trade in portfolio.trades:
        by_symbol.setdefault(trade.symbol, []).append(trade)
    detected, notices, warnings = [], [], []
    for symbol, trades in by_symbol.items():
        settled = {s.effective_date: s.ratio for s in given if s.symbol == symbol}
        remaining = _remaining_splits(symbol, trades, settled)
        if remaining:
            for total, part in zip((detected, notices, warnings), _review(symbol, trades, remaining), strict=True):
                total.extend(part)
    portfolio = apply_splits(portfolio, tuple(detected))
    try:
        check_balances(portfolio)
    except PortfolioImportError as exc:
        # An undecided split can be the reason that a sale looks too large.
        raise PortfolioImportError(" ".join([str(exc), *warnings])) from None
    applied = (*(s for s in given if s.ratio != 1), *detected)
    return AdjustedPortfolio(portfolio, applied, tuple(detected), tuple(notices), tuple(warnings))
