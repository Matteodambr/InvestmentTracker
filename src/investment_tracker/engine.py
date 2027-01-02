"""One report per import, with no dependency on terminal, browser or export code."""

import hashlib
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from functools import cached_property
from zoneinfo import ZoneInfo

import pandas as pd

from investment_tracker.charges import (
    FUND_CLASSES, ChargeSummary, FundRate, calculate_charges, provider_rate,
)
from investment_tracker.allocation import AllocationRow, build_allocations
from investment_tracker.config import TaxConfig
from investment_tracker.dividends import fetch_dividend_estimates
from investment_tracker.enrich import asset_class, enrich_positions
from investment_tracker.fx import FxError
from investment_tracker.history import HistoryData, HistoryUnavailable, build_portfolio_history
from investment_tracker.importer import Split
from investment_tracker.market import MarketData, current_market, market_session
from investment_tracker.models import Transaction
from investment_tracker.performance import (
    Contribution, PeriodResult, contributions, daily_frame, period_results, range_results,
    range_start, stamp_duty,
)
from investment_tracker.portfolio import build_positions_and_transactions
from investment_tracker.quotes import QuoteBook
from investment_tracker.simulate import build_simulated_position
from investment_tracker.splits import adjust_portfolio
from investment_tracker.valuation import Totals, Valuation, calculate_totals, calculate_valuation

REPORT_ZONE = ZoneInfo("Europe/Rome")


@dataclass(frozen=True)
class Instrument:
    """Metadata for every traded symbol, including closed positions."""

    name: str | None
    asset_class: str
    currency: str
    country: str | None


@dataclass(frozen=True)
class Period:
    start_date: str
    end_date: str
    start_value_eur: float
    end_value_eur: float
    net_purchases_eur: float
    estimated_income_eur: float | None
    gain_eur: float | None


@dataclass(frozen=True)
class Performance:
    frame: pd.DataFrame
    ranges: list[PeriodResult]
    monthly: list[PeriodResult]
    yearly: list[PeriodResult]
    contributions: dict[str, list[Contribution]]


@dataclass(frozen=True)
class History:
    status: str
    issues: tuple[str, ...] = ()
    data: HistoryData | None = None
    asset_weights: pd.DataFrame | None = None

    @property
    def daily(self) -> pd.DataFrame | None:
        return None if self.data is None else self.data.daily


@dataclass(frozen=True)
class Freshness:
    """Oldest data of each kind in the report. None where the report used none.

    Market times come from the provider. Checked times record successful requests.
    """

    mode: str
    export_received_at: datetime | None
    quotes_at: datetime | None
    quotes_checked_at: datetime | None
    fx_at: datetime | None
    fx_checked_at: datetime | None
    daily_prices_checked_at: datetime | None
    dividends_checked_at: datetime | None
    fund_metadata_checked_at: datetime | None


@dataclass(frozen=True)
class PortfolioReport:
    alias: str
    checksum: str
    read_at: datetime
    generated_at: datetime
    splits: tuple[Split, ...]
    transactions: dict[str, list[Transaction]]
    valuation: Valuation
    allocations: dict[str, list[AllocationRow]] | None
    history: History
    freshness: Freshness
    charges: ChargeSummary
    rates: dict[str, list[FundRate]]
    instruments: dict[str, Instrument]
    detected_splits: tuple[Split, ...]
    notices: tuple[str, ...]  # automatic adjustments, which do not affect quality

    @property
    def status(self) -> str:
        if self.valuation.status == "failed":
            return "failed"
        if self.valuation.issues or self.history.issues:
            return "partial"
        return "complete"

    @property
    def baseline_eligible(self) -> bool:
        """A hypothetical benchmark can fail without affecting the real portfolio."""
        return (
            self.valuation.status == "complete"
            and self.history.status != "unavailable"
            and not self.valuation.simulated
        )

    @property
    def issues(self) -> list[str]:
        return list(dict.fromkeys([*self.valuation.issues, *self.history.issues]))

    @cached_property
    def performance(self) -> Performance | None:
        """Time-weighted results for the whole portfolio, before any simulated purchases."""
        data = self.history.data
        if data is None:
            return None
        frame = daily_frame(data.by_symbol)
        ranges = range_results(frame, data.benchmark_prices, data.sessions)
        year = range_start("YTD", frame, data.sessions)
        everything = range_start("All", frame, data.sessions)
        end = frame.index[-1]
        return Performance(
            frame=frame, ranges=ranges,
            monthly=period_results(frame, data.benchmark_prices, "Monthly"),
            yearly=period_results(frame, data.benchmark_prices, "Yearly"),
            contributions={
                "YTD": contributions(data.by_symbol, year, end),
                "All": contributions(data.by_symbol, everything, end),
            },
        )

    @property
    def period(self) -> Period | None:
        """Inception through last daily valuation, before any simulated purchases."""
        daily = self.history.daily
        if daily is None or daily.empty:
            return None
        closing = float(daily["portfolio_value"].iloc[-1])
        net = float(daily["invested_capital"].iloc[-1])
        income = self.valuation.totals.estimated_dividends
        return Period(
            start_date=daily.index[0].date().isoformat(),
            end_date=daily.index[-1].date().isoformat(),
            start_value_eur=0.0,
            end_value_eur=closing,
            net_purchases_eur=net,
            estimated_income_eur=income,
            gain_eur=closing - net + income if income is not None else None,
        )


def _history(
    transactions: dict[str, list[Transaction]], valuation: Valuation,
    dividends: dict[str, dict[date, float] | None], instruments: dict[str, Instrument],
) -> History:
    issues = []
    holdings = [p for p in valuation.positions if not p.simulated]
    classes = {symbol: item.asset_class for symbol, item in instruments.items()}
    quotes = {p.symbol: (p.current_price, p.eur_conversion_rate) for p in holdings}
    day = valuation.as_of.astimezone(REPORT_ZONE).date()
    try:
        data = build_portfolio_history(
            transactions, classes, as_of=day, issues=issues, current_quotes=quotes,
            income_by_symbol=dividends,
        )
    except (HistoryUnavailable, FxError) as exc:
        return History("unavailable", (f"History unavailable: {exc}", *current_market().take_notes()))
    except Exception as exc:
        # Keep provider URLs, session details and exception payloads out of exports.
        return History("unavailable", (f"History unavailable ({type(exc).__name__} while reading market data).",))

    issues.extend(current_market().take_notes())
    total = data.daily["portfolio_value"]
    weights = data.asset_values.div(total.where(total > 0), axis=0) * 100
    return History("partial" if issues else "complete", tuple(issues), data, weights)


def _charges(
    market: MarketData, valuation: Valuation, instruments: dict[str, Instrument],
    history: History, own_rates: dict[str, list[FundRate]],
) -> tuple[ChargeSummary, dict[str, list[FundRate]]]:
    """A rate recorded by the user takes precedence over the provider's undated figure."""
    day = valuation.as_of.astimezone(REPORT_ZONE).date()
    funds = {symbol for symbol, item in instruments.items() if item.asset_class in FUND_CLASSES}
    rates = {}
    for symbol in funds:
        provider = provider_rate(symbol, market.profile(symbol), day)
        rates[symbol] = own_rates.get(symbol) or ([provider] if provider else [])
    values = history.data.by_symbol.values if history.data else None
    return calculate_charges(valuation.positions, rates, day, values, funds), rates


def totals_for(
    valuation: Valuation, instruments: dict[str, Instrument], history: History, symbols: list[str]
) -> Totals:
    """Totals of some instruments, with stamp duty when their daily values are known."""
    duty = None
    if history.data is not None:
        duty = stamp_duty(history.data.by_symbol.values[symbols], valuation.taxes.stamp_duty_rate)
    everything = len(symbols) == len(instruments)
    years = {symbol: valuation.dividends_by_year[symbol] for symbol in symbols}
    return calculate_totals(
        [p for p in valuation.positions if (everything if p.simulated else p.symbol in symbols)],
        {symbol: valuation.realized_by_symbol[symbol] for symbol in symbols},
        {symbol: None if income is None else sum(income.values()) for symbol, income in years.items()},
        {symbol: instruments[symbol].country for symbol in symbols}, valuation.taxes, duty,
    )


def _freshness(market: MarketData, valuation: Valuation, received_at: datetime | None) -> Freshness:
    def oldest(times) -> datetime | None:
        return min((t for t in times if t is not None), default=None)

    return Freshness(
        mode=market.policy.mode,
        export_received_at=received_at,
        quotes_at=oldest(p.quote_at for p in valuation.positions),
        quotes_checked_at=market.checked_at("quote"),
        fx_at=oldest(p.fx_at for p in valuation.positions),
        fx_checked_at=market.checked_at("FX"),
        daily_prices_checked_at=market.checked_at("daily price"),
        dividends_checked_at=market.checked_at("dividend and split"),
        fund_metadata_checked_at=market.checked_at("fund metadata"),
    )


def build_report(
    raw: bytes,
    *,
    taxes: TaxConfig,
    alias: str = "default",
    splits: tuple[Split, ...] = (),
    simulations: tuple[tuple[str, float], ...] = (),
    include_history: bool = True,
    market: MarketData | None = None,
    received_at: datetime | None = None,
    fund_rates: dict[str, list[FundRate]] | None = None,
) -> PortfolioReport:
    """Parse the original bytes once. Simulations never enter the transaction ledger.

    Without a market source, the report requests everything and stores nothing.
    """
    with market_session(market):
        return _build(
            raw, taxes, alias, splits, simulations, include_history, received_at,
            fund_rates or {},
        )


def _build(
    raw: bytes, taxes: TaxConfig, alias: str, splits: tuple[Split, ...],
    simulations: tuple[tuple[str, float], ...], include_history: bool,
    received_at: datetime | None, own_rates: dict[str, list[FundRate]],
) -> PortfolioReport:
    market = current_market()
    if not alias.strip():
        raise ValueError("Portfolio alias cannot be blank.")
    read_at = datetime.now(UTC)
    adjusted = adjust_portfolio(raw, splits)
    portfolio, splits = adjusted.portfolio, adjusted.applied

    positions, transactions, realized = build_positions_and_transactions(portfolio.trades)
    warnings = list(adjusted.warnings)
    dividends = {}
    for symbol, trades in transactions.items():
        try:
            dividends[symbol] = fetch_dividend_estimates(
                symbol, trades, warnings=warnings
            )
        except FxError as exc:
            warnings.append(f"{symbol}: {exc}")
            dividends[symbol] = None

    latest_splits = {
        s.symbol: s.effective_date for s in sorted(splits, key=lambda s: s.effective_date)
    }
    quotes = QuoteBook(read_at, latest_splits=latest_splits)
    quotes.prefetch([p.symbol for p in positions] + [symbol for symbol, _ in simulations])
    quotes.as_of = market.quote_cutoff()
    if portfolio.trades[-1].trade_date > quotes.as_of.astimezone(REPORT_ZONE).date():
        raise ValueError(
            f"Stored quotes from {quotes.as_of:%Y-%m-%d} predate the latest trade. "
            "Run again with --refresh."
        )
    for symbol, amount in simulations:
        positions.append(build_simulated_position(symbol, amount, quotes=quotes))
    enriched = enrich_positions(positions, quotes=quotes)
    warnings.extend(market.take_notes())
    instruments = {}
    for symbol in transactions:
        profile = market.profile(symbol)
        instruments[symbol] = Instrument(
            profile.get("longName") or profile.get("shortName"), asset_class(profile),
            profile.get("currency") or "Unknown", profile.get("country"),
        )
    valuation = calculate_valuation(
        as_of=quotes.as_of,
        positions=enriched,
        transactions=transactions,
        realized=realized,
        dividends=dividends,
        countries={symbol: item.country for symbol, item in instruments.items()},
        taxes=taxes,
        unassigned_symbols=portfolio.unassigned_symbols,
        warnings=tuple(warnings),
    )
    allocations = build_allocations(valuation.positions, valuation.totals.market_value)
    history = History("not_requested")
    if include_history:
        if valuation.status == "failed":
            history = History("unavailable", ("History skipped because valuation failed.",))
        else:
            history = _history(transactions, valuation, dividends, instruments)
    if history.data is not None:
        valuation = replace(valuation, totals=totals_for(valuation, instruments, history, list(instruments)))

    charges, rates = _charges(market, valuation, instruments, history, own_rates)
    return PortfolioReport(
        alias=alias.strip(), checksum=hashlib.sha256(raw).hexdigest(),
        read_at=read_at, generated_at=datetime.now(UTC), splits=splits,
        transactions=transactions, valuation=valuation, allocations=allocations, history=history,
        freshness=_freshness(market, valuation, received_at),
        charges=charges, rates=rates, instruments=instruments,
        detected_splits=adjusted.detected, notices=(*adjusted.notices, *(history.data.notices if history.data else ())),
    )
