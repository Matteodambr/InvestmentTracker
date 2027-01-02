"""One report per import, with no dependency on terminal, browser or export code."""

import hashlib
import io
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pandas as pd

from investment_tracker.allocation import AllocationRow, build_allocations
from investment_tracker.config import TaxConfig
from investment_tracker.dividends import fetch_dividend_estimates
from investment_tracker.enrich import enrich_positions
from investment_tracker.fx import FxError, report_fx_cache
from investment_tracker.history import HistoryUnavailable, build_portfolio_history
from investment_tracker.importer import Split, parse_portfolio
from investment_tracker.models import Transaction
from investment_tracker.portfolio import build_positions_and_transactions
from investment_tracker.quotes import QuoteBook
from investment_tracker.simulate import build_simulated_position
from investment_tracker.valuation import Valuation, calculate_valuation

REPORT_ZONE = ZoneInfo("Europe/Rome")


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
class History:
    status: str
    issues: tuple[str, ...] = ()
    daily: pd.DataFrame | None = None
    asset_values: pd.DataFrame | None = None
    asset_weights: pd.DataFrame | None = None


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

    @property
    def status(self) -> str:
        if self.valuation.status == "failed":
            return "failed"
        if self.valuation.issues or self.history.issues:
            return "partial"
        return "complete"

    @property
    def baseline_eligible(self) -> bool:
        return self.status == "complete" and not self.valuation.simulated

    @property
    def issues(self) -> list[str]:
        return list(dict.fromkeys([*self.valuation.issues, *self.history.issues]))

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


def _history(transactions: dict[str, list[Transaction]], valuation: Valuation) -> History:
    issues = []
    holdings = [p for p in valuation.positions if not p.simulated]
    classes = {p.symbol: p.asset_class for p in holdings}
    prices = {p.symbol: p.current_price for p in holdings}
    day = valuation.as_of.astimezone(REPORT_ZONE).date()
    try:
        daily, assets = build_portfolio_history(
            transactions, classes, as_of=day, issues=issues, current_prices=prices
        )
    except (HistoryUnavailable, FxError) as exc:
        return History("unavailable", (f"History unavailable: {exc}",))
    except Exception:
        # Keep provider URLs, session details and exception payloads out of exports.
        return History("unavailable", ("History unavailable from the market data provider.",))

    weights = assets.div(daily["portfolio_value"].where(daily["portfolio_value"] > 0), axis=0) * 100
    return History("partial" if issues else "complete", tuple(issues), daily, assets, weights)


@report_fx_cache()
def build_report(
    raw: bytes,
    *,
    taxes: TaxConfig,
    alias: str = "default",
    splits: tuple[Split, ...] = (),
    simulations: tuple[tuple[str, float], ...] = (),
    include_history: bool = True,
) -> PortfolioReport:
    """Parse the original bytes once. Simulations never enter the transaction ledger."""
    if not alias.strip():
        raise ValueError("Portfolio alias cannot be blank.")
    read_at = datetime.now(UTC)
    with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline="") as source:
        portfolio = parse_portfolio(source, splits=splits)
    if not portfolio.trades:
        raise ValueError("No transactions found in the portfolio file.")

    positions, transactions, realized = build_positions_and_transactions(portfolio.trades)
    warnings = []
    dividends = {}
    for symbol, trades in transactions.items():
        try:
            dividends[symbol] = fetch_dividend_estimates(
                symbol, trades, splits=splits, warnings=warnings
            )
        except FxError as exc:
            warnings.append(f"{symbol}: {exc}")
            dividends[symbol] = None

    latest_splits = {
        s.symbol: s.effective_date for s in sorted(splits, key=lambda s: s.effective_date)
    }
    quotes = QuoteBook(read_at, latest_splits=latest_splits)
    quotes.prefetch([p.symbol for p in positions] + [symbol for symbol, _ in simulations])
    quotes.as_of = datetime.now(UTC)
    for symbol, amount in simulations:
        positions.append(build_simulated_position(symbol, amount, quotes=quotes))
    enriched = enrich_positions(positions, quotes=quotes)
    valuation = calculate_valuation(
        as_of=quotes.as_of,
        positions=enriched,
        transactions=transactions,
        realized=realized,
        dividends=dividends,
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
            history = _history(transactions, valuation)

    return PortfolioReport(
        alias=alias.strip(), checksum=hashlib.sha256(raw).hexdigest(),
        read_at=read_at, generated_at=datetime.now(UTC), splits=splits,
        transactions=transactions, valuation=valuation, allocations=allocations, history=history,
    )
