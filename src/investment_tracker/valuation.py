"""Current holdings and cumulative EUR gains, independent of the output format."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from math import fsum

from investment_tracker.config import TaxConfig
from investment_tracker.models import EnrichedPosition, Transaction


@dataclass(frozen=True)
class Totals:
    market_value: float | None
    cost_basis: float | None
    realized_gain: float | None
    realized_gain_net: float | None
    estimated_dividends: float | None
    estimated_dividends_net: float | None
    unrealized_gain: float | None
    unrealized_gain_net: float | None
    total_gain: float | None
    stamp_duty: float | None  # None when not calculated, and then left out of total_gain_net
    total_gain_net: float | None
    liquidation_value_net: float | None

    @property
    def unrealized_pct(self) -> float | None:
        if self.unrealized_gain is None or not self.cost_basis:
            return None
        return self.unrealized_gain / self.cost_basis * 100

    @property
    def unrealized_net_pct(self) -> float | None:
        if self.unrealized_gain_net is None or not self.cost_basis:
            return None
        return self.unrealized_gain_net / self.cost_basis * 100


@dataclass(frozen=True)
class Valuation:
    as_of: datetime
    positions: list[EnrichedPosition]
    realized_by_symbol: dict[str, float | None]
    dividends_by_year: dict[str, dict[int, float] | None]
    taxes: TaxConfig
    totals: Totals
    issues: list[str]
    unassigned_symbols: tuple[str, ...]

    @property
    def status(self) -> str:
        holdings = [p for p in self.positions if not p.simulated]
        if holdings and all(p.market_value is None for p in holdings):
            return "failed"
        return "partial" if self.issues else "complete"

    @property
    def simulated(self) -> bool:
        return any(p.simulated for p in self.positions)


def _complete_sum(values: Iterable[float | None]) -> float | None:
    amounts = list(values)
    if None in amounts:
        return None
    return fsum(amount for amount in amounts if amount is not None)


def after_tax(gain, rate: float):
    """Tax is due on gains only. Accepts an amount, None, or a pandas object of amounts."""
    return None if gain is None else gain - gain * (gain > 0) * rate


def by_year(income: dict[date, float] | None) -> dict[int, float] | None:
    if income is None:
        return None
    totals: dict[int, float] = {}
    for day, amount in income.items():
        totals[day.year] = totals.get(day.year, 0.0) + amount
    return totals


def calculate_totals(
    positions: list[EnrichedPosition], realized: dict[str, float | None], income: dict[str, float | None],
    countries: dict[str, str | None], taxes: TaxConfig, stamp_duty: float | None = None,
) -> Totals:
    """Gains before and after tax. stamp_duty needs daily values, so it is None without history."""
    market = _complete_sum(p.market_value for p in positions)
    basis = _complete_sum(p.cost_basis_total for p in positions)
    unrealized = _complete_sum(p.gain_loss for p in positions)
    rate = taxes.capital_gains_tax_rate
    if taxes.offset_losses:
        unrealized_net = after_tax(unrealized, rate)
    else:
        unrealized_net = _complete_sum(after_tax(p.gain_loss, rate) for p in positions)
    liquidation = None
    if market is not None and unrealized is not None and unrealized_net is not None:
        liquidation = market - (unrealized - unrealized_net)

    # Realized gains and dividends belong to the full ledger, even after liquidation.
    sold = _complete_sum(realized.values())
    sold_net = _complete_sum(after_tax(gain, rate) for gain in realized.values())
    gross_income = _complete_sum(income.values())
    net_income = _complete_sum(
        None if amount is None else amount * taxes.dividend_share_kept(countries.get(symbol))
        for symbol, amount in income.items()
    )
    total_net = _complete_sum((sold_net, net_income, unrealized_net))
    if total_net is not None:
        total_net -= stamp_duty or 0.0
    return Totals(
        market_value=market,
        cost_basis=basis,
        realized_gain=sold,
        realized_gain_net=sold_net,
        estimated_dividends=gross_income,
        estimated_dividends_net=net_income,
        unrealized_gain=unrealized,
        unrealized_gain_net=unrealized_net,
        total_gain=_complete_sum((sold, gross_income, unrealized)),
        stamp_duty=stamp_duty,
        total_gain_net=total_net,
        liquidation_value_net=liquidation,
    )


def calculate_valuation(
    *,
    as_of: datetime,
    positions: list[EnrichedPosition],
    transactions: dict[str, list[Transaction]],
    realized: dict[str, float | None],
    dividends: dict[str, dict[date, float] | None],
    countries: dict[str, str | None],
    taxes: TaxConfig,
    unassigned_symbols: tuple[str, ...] = (),
    warnings: tuple[str, ...] = (),
) -> Valuation:
    issues = list(warnings)
    income = {}
    for symbol, trades in transactions.items():
        for trade in trades:
            if trade.fx_issue:
                issues.append(f"{symbol} {trade.trade_date}: {trade.fx_issue}")
        events = dividends[symbol]
        income[symbol] = fsum(events.values()) if events is not None else None
        if events is None:
            issues.append(f"{symbol}: estimated dividends unavailable.")

    for p in positions:
        if not p.simulated:
            p.dividends_received = income[p.symbol]
            p.realized_capital_gain = realized[p.symbol]
        issues.extend(f"{p.symbol}: {reason}" for reason in p.valuation_issues)
        if p.market_value is None and not p.valuation_issues:
            issues.append(f"{p.symbol}: market value unavailable.")

    totals = calculate_totals(positions, realized, income, countries, taxes)
    return Valuation(
        as_of, positions, realized, {symbol: by_year(d) for symbol, d in dividends.items()}, taxes, totals, issues, unassigned_symbols
    )
