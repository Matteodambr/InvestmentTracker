"""Recurring charges embedded in funds: rates, estimated EUR cost and data coverage.

Fund prices already reflect these charges. The estimates are information only and are
never deducted from values, gains or returns. Trading, custody, tax, performance and
transaction costs are out of scope.
"""

import tomllib
from calendar import isleap
from dataclasses import dataclass
from datetime import date
from math import fsum, isfinite
from pathlib import Path

import pandas as pd

from investment_tracker.models import EnrichedPosition

FUND_CLASSES = {"ETF", "Mutual Fund"}
_RATE_FIELDS = {"symbol", "isin", "annual_pct", "rate_type", "effective_from", "source", "checked"}


@dataclass(frozen=True)
class FundRate:
    """An annual percentage. effective_from is None when the source gives no date."""

    symbol: str
    annual_pct: float
    rate_type: str
    source: str
    effective_from: date | None = None
    checked: date | None = None
    isin: str | None = None


@dataclass(frozen=True)
class FundCharge:
    symbol: str
    name: str | None
    rate: FundRate | None  # None means unknown
    value_eur: float | None
    annual_estimate_eur: float | None
    since_purchase_eur: float | None
    projected: bool  # earlier days use a rate without a known start date
    missing_days: int  # days held before the first known rate


@dataclass(frozen=True)
class ChargeSummary:
    status: str  # complete, partial, unavailable or not_applicable
    funds: tuple[FundCharge, ...]
    annual_estimate_eur: float | None  # funds with known rates only
    weighted_rate_pct: float | None  # over funds with known rates
    portfolio_rate_pct: float | None  # over the whole portfolio, only at full coverage
    coverage_pct: float | None
    since_purchase_eur: float | None
    missing_rates: tuple[str, ...]


def load_rates(home: Path) -> dict[str, list[FundRate]]:
    """Read dated rates from the private directory. Former rates stay in the file."""
    path = home / "fund_rates.toml"
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as f:
            entries = tomllib.load(f).get("rate", [])
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Could not read {path}: {exc}") from None
    rates: dict[str, list[FundRate]] = {}
    for number, entry in enumerate(entries if isinstance(entries, list) else [None], 1):
        problem = _entry_problem(entry)
        if problem:
            raise ValueError(f"{path}, rate {number}: {problem}.")
        rate = FundRate(
            symbol=entry["symbol"].strip().upper(), annual_pct=float(entry["annual_pct"]),
            rate_type=entry.get("rate_type", "TER"), source=entry["source"],
            effective_from=entry["effective_from"], checked=entry.get("checked"),
            isin=entry.get("isin"),
        )
        history = rates.setdefault(rate.symbol, [])
        if any(other.effective_from == rate.effective_from for other in history):
            raise ValueError(f"{path}, rate {number}: duplicate date for {rate.symbol}.")
        history.append(rate)
    return {
        symbol: sorted(history, key=lambda r: r.effective_from) for symbol, history in rates.items()
    }


def _entry_problem(entry: object) -> str | None:
    if not isinstance(entry, dict):
        return "expected a [[rate]] table"
    if unknown := set(entry) - _RATE_FIELDS:
        return f"unknown field {', '.join(sorted(unknown))}"
    for field in ("symbol", "source"):
        if not isinstance(entry.get(field), str) or not entry[field].strip():
            return f"{field} is required"
    if type(entry.get("effective_from")) is not date:
        return "effective_from needs a date such as 2024-01-31"
    if "checked" in entry and type(entry["checked"]) is not date:
        return "checked needs a date such as 2024-01-31"
    pct = entry.get("annual_pct")
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not 0 <= pct < 20:
        return "annual_pct needs a percentage such as 0.20"
    return None


def provider_rate(symbol: str, info: dict, checked: date | None) -> FundRate | None:
    """Yahoo's current figure, without an effective date or a link to the issuer's document."""
    pct = info.get("netExpenseRatio")
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not isfinite(pct) or not 0 < pct < 20:
        return None
    return FundRate(symbol, float(pct), "Provider expense ratio", "Yahoo Finance", checked=checked)


def _rate_on(rates: list[FundRate], day: date) -> FundRate | None:
    usable = [r for r in rates if r.effective_from is None or r.effective_from <= day]
    return usable[-1] if usable else None


def cost_by_day(values: pd.Series, rates: list[FundRate]) -> pd.Series:
    """EUR value × the rate effective that day ÷ days in its year. NaN without a rate."""
    pct = pd.Series(float("nan"), index=values.index)
    for rate in rates:
        since = values.index[0] if rate.effective_from is None else pd.Timestamp(rate.effective_from)
        pct.loc[pct.index >= since] = rate.annual_pct
    year_days = [366 if isleap(day.year) else 365 for day in values.index]
    # A day without holdings costs nothing, whether or not its rate is known.
    return (values * pct / 100 / year_days).where(values > 0, 0.0)


def calculate_charges(
    positions: list[EnrichedPosition], rates: dict[str, list[FundRate]], as_of: date,
    daily_values: pd.DataFrame | None, fund_symbols: set[str],
) -> ChargeSummary:
    """fund_symbols includes closed funds, which add to the cost since purchase only."""
    held = {p.symbol: p for p in positions if not p.simulated and p.asset_class in FUND_CLASSES}
    symbols = [*held, *sorted(fund_symbols - set(held))]
    if not symbols:
        return ChargeSummary("not_applicable", (), None, None, None, None, None, ())
    funds = []
    for symbol in symbols:
        history = rates.get(symbol, [])
        rate = _rate_on(history, as_of)
        position = held.get(symbol)
        value = position.market_value if position else 0.0
        past, missing = None, 0
        if daily_values is not None and symbol in daily_values:
            cost = cost_by_day(daily_values[symbol], history)
            missing = int(cost.isna().sum())
            past = float(cost.sum()) if history and not cost.isna().all() else None
        funds.append(FundCharge(
            symbol=symbol, name=position.name if position else None, rate=rate, value_eur=value,
            annual_estimate_eur=value * rate.annual_pct / 100 if rate and value is not None else None,
            since_purchase_eur=past,
            projected=bool(history) and history[0].effective_from is None, missing_days=missing,
        ))

    current = [f for f in funds if f.symbol in held]
    known = [f for f in current if f.annual_estimate_eur is not None]
    annual = fsum(f.annual_estimate_eur for f in known) if known else None
    known_value = fsum(f.value_eur for f in known)
    complete_values = all(f.value_eur is not None for f in current)
    fund_value = fsum(f.value_eur for f in current) if complete_values else None
    coverage = known_value / fund_value * 100 if fund_value else None
    portfolio = [p.market_value for p in positions if not p.simulated]
    full = len(known) == len(current) and annual is not None and None not in portfolio
    past = [f.since_purchase_eur for f in funds if f.since_purchase_eur is not None]
    missing_rates = tuple(f.symbol for f in funds if f.rate is None)
    gaps = missing_rates or not complete_values or any(f.missing_days for f in funds)
    if current and not known:
        status = "unavailable"
    else:
        status = "partial" if gaps else "complete"
    return ChargeSummary(
        status=status, funds=tuple(funds),
        annual_estimate_eur=annual,
        weighted_rate_pct=annual / known_value * 100 if annual is not None and known_value else None,
        portfolio_rate_pct=annual / fsum(portfolio) * 100 if full and fsum(portfolio) else None,
        coverage_pct=coverage,
        since_purchase_eur=fsum(past) if past else None,
        missing_rates=missing_rates,
    )
