from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from math import isclose, isfinite

import pandas as pd

from investment_tracker.fx import MAX_LOOKBACK, FxError, daily_eur_rates, get_currency
from investment_tracker.market import MarketDataError, current_market
from investment_tracker.models import Transaction
from investment_tracker.performance import SymbolHistory, income_by_day, lookback, money_put_in

# Benchmark slug -> (display name, EUR/GBP-listed UCITS ETF ticker with deep
# yfinance history). Using tradeable funds rather than raw index tickers
# since MSCI World/ACWI don't have reliable free index tickers on yfinance.
BENCHMARK_TICKERS: dict[str, tuple[str, str]] = {
    "sp500": ("S&P 500", "CSPX.L"),
    "msci_world": ("MSCI World", "SWDA.L"),
    "msci_acwi": ("MSCI ACWI", "SSAC.L"),
    "eurostoxx50": ("Euro Stoxx 50", "EXW1.DE"),
}


class HistoryUnavailable(ValueError):
    """A controlled diagnostic suitable for the local report."""


class _BenchmarkUnavailable(HistoryUnavailable):
    """A matched investment cannot be represented without inventing a value."""


@dataclass(frozen=True)
class HistoryData:
    """daily holds portfolio totals and matched benchmark values by calendar day.

    benchmark_prices holds adjusted EUR closes carried over market closures, starting
    the day before the first trade. sessions lists days with a close for a held symbol.
    """

    daily: pd.DataFrame
    asset_values: pd.DataFrame
    by_symbol: SymbolHistory
    benchmark_prices: pd.DataFrame
    sessions: pd.DatetimeIndex
    notices: tuple[str, ...] = ()  # provider prices that were left out


def build_portfolio_history(
    transactions_by_symbol: dict[str, list[Transaction]],
    asset_class_by_symbol: dict[str, str],
    *,
    as_of: date,
    issues: list[str],
    current_quotes: dict[str, tuple[float | None, float | None]],
    income_by_symbol: dict[str, dict[date, float] | None],
) -> HistoryData:
    """Reconstruct daily values since the first transaction.

    as_of bounds both trades and market data, inclusively. current_quotes gives the
    frozen EUR price and EUR rate per holding, so the final day matches the holdings
    table. A benchmark failure leaves its series unavailable and adds a message to
    issues. Unusable portfolio history raises instead.
    """
    transactions_by_symbol = {
        symbol: [txn for txn in trades if _parse_trade_date(txn.trade_date) <= as_of]
        for symbol, trades in transactions_by_symbol.items()
    }
    first_date = _first_transaction_date(transactions_by_symbol)
    if first_date is None:
        raise HistoryUnavailable("no transaction history available to reconstruct")
    days = pd.date_range(first_date, as_of, freq="D")
    rates_by_currency: dict[str, pd.Series] = {}

    shares_by_symbol = _daily_shares_by_symbol(transactions_by_symbol, days)
    purchases, sales, sold_cost = _daily_flows(transactions_by_symbol, days)
    values, fx_gains = {}, {}
    sessions = pd.DatetimeIndex([])
    notices = []

    def note_errors(name: str, errors: pd.DatetimeIndex) -> None:
        notices.extend(
            f"Ignored a wrong price for {name} on {day.date()}. It jumped and came straight back the next "
            "trading day, so the previous close is used." for day in errors if day in days
        )

    for symbol, shares in shares_by_symbol.items():
        prices = pd.Series(float("nan"), index=days)
        rates = pd.Series(float("nan"), index=days)
        if shares.iloc[:-1].any():
            closed = _daily_prices_eur(symbol, days[:-1], rates_by_currency)
            prices.iloc[:-1] = closed.prices.to_numpy()
            rates.iloc[:-1] = closed.rates.to_numpy()
            note_errors(symbol, closed.errors[shares.reindex(closed.errors).fillna(0) > 0])
            sessions = sessions.union(closed.sessions[shares.reindex(closed.sessions).fillna(0) > 0])
        if shares.iloc[-1] > 0:
            price, rate = current_quotes.get(symbol, (None, None))
            prices.iloc[-1], rates.iloc[-1] = price or float("nan"), rate or float("nan")
        held = shares > 0
        missing = held & prices.isna()
        if missing.any():
            raise HistoryUnavailable(
                f"missing or stale close or FX for {symbol} on {missing.idxmax().date()}"
            )
        values[symbol] = (shares * prices).where(held, 0.0)
        # Yesterday's shares at today's price, for the part due to the rate alone.
        kept = shares.shift(1, fill_value=0.0).clip(upper=shares)
        fx_gains[symbol] = (kept * prices * (1 - rates.shift(1) / rates)).where(kept > 0, 0.0)

    by_symbol = SymbolHistory(
        values=pd.DataFrame(values, index=days),
        purchases=purchases,
        sales=sales,
        sold_cost=sold_cost,
        income=pd.DataFrame({
            symbol: income_by_day(income_by_symbol.get(symbol), days) for symbol in values
        }, index=days),
        fx_gains=pd.DataFrame(fx_gains, index=days),
    )
    asset_values = pd.DataFrame(index=days)
    for symbol in values:
        if shares_by_symbol[symbol].any():
            asset_class = asset_class_by_symbol.get(symbol, "Unknown")
            asset_values[asset_class] = asset_values.get(asset_class, 0.0) + values[symbol]

    net = purchases.sum(axis=1) - sales.sum(axis=1)
    daily = pd.DataFrame({
        "portfolio_value": by_symbol.values.sum(axis=1),
        "invested_capital": net.cumsum(),
        "money_in": money_put_in(purchases.sum(axis=1), sales.sum(axis=1)),
        "net_purchases": net,
    }, index=days)

    # Benchmarks use their own closing prices through the entire range.
    rates_by_currency = {}
    opened = lookback(days)
    benchmark_prices = pd.DataFrame(index=opened)
    for slug, (name, ticker) in BENCHMARK_TICKERS.items():
        daily[f"benchmark_{slug}"] = float("nan")
        benchmark_prices[slug] = float("nan")
        try:
            closed = _daily_prices_eur(ticker, opened, rates_by_currency, benchmark=True)
            closes = closed.prices
            note_errors(f"{name} ({ticker})", closed.errors)
            benchmark_prices[slug] = closes.ffill(limit=MAX_LOOKBACK.days)
            daily[f"benchmark_{slug}"] = _replicate_contribution_growth(net, closes)
        except _BenchmarkUnavailable as exc:
            reason = str(exc)
        except FxError:
            reason = "listing currency or historical FX unavailable"
        except Exception:
            reason = "price history unavailable"
        else:
            continue
        issues.append(f"{name} matched investment unavailable: {reason}.")

    return HistoryData(daily, asset_values, by_symbol, benchmark_prices, sessions, tuple(notices))


def _first_transaction_date(
    transactions_by_symbol: dict[str, list[Transaction]],
) -> date | None:
    earliest: date | None = None
    for transactions in transactions_by_symbol.values():
        for txn in transactions:
            txn_date = _parse_trade_date(txn.trade_date)
            if earliest is None or txn_date < earliest:
                earliest = txn_date
    return earliest


def _parse_trade_date(trade_date: str) -> date:
    return date(int(trade_date[:4]), int(trade_date[4:6]), int(trade_date[6:8]))


def _daily_shares_by_symbol(
    transactions_by_symbol: dict[str, list[Transaction]],
    date_index: pd.DatetimeIndex,
) -> dict[str, pd.Series]:
    result: dict[str, pd.Series] = {}
    for symbol, transactions in transactions_by_symbol.items():
        # Transactions are already expressed in split-adjusted shares.
        # Avoid phantom fractional holdings when a position closes.
        balances = {}
        running = Decimal(0)
        for txn in sorted(transactions, key=lambda t: t.trade_date):
            ts = pd.Timestamp(_parse_trade_date(txn.trade_date))
            if ts not in date_index:
                raise HistoryUnavailable(f"trade date outside valuation period for {symbol}")
            quantity = Decimal(str(txn.quantity))
            running += quantity if txn.txn_type == "BUY" else -quantity
            if running < 0:
                raise HistoryUnavailable(f"negative share count for {symbol} on {ts.date()}")
            balances[ts] = float(running)
        result[symbol] = pd.Series(balances, dtype=float).reindex(date_index).ffill().fillna(0.0)
    return result


@dataclass(frozen=True)
class _Prices:
    prices: pd.Series  # EUR per share by calendar day
    rates: pd.Series  # EUR per listing unit
    sessions: pd.DatetimeIndex
    errors: pd.DatetimeIndex  # days whose close was left out as a provider error


def _one_day_errors(closes: pd.Series) -> pd.DatetimeIndex:
    """Closes that jump over 10% and come straight back, as when a provider mixes up currencies.

    Both neighbours must agree with each other far better than with the close between them.
    """
    known = closes.dropna()
    before, after = known.shift(1), known.shift(-1)
    jump = pd.concat([(known / before - 1).abs(), (known / after - 1).abs()], axis=1).min(axis=1, skipna=False)
    return known.index[(jump > 0.10) & ((after / before - 1).abs() < jump / 4)]


def _daily_prices_eur(
    symbol: str,
    days: pd.DatetimeIndex,
    rates_by_currency: dict[str, pd.Series],
    *,
    benchmark: bool = False,
) -> _Prices:
    # Portfolio values use split-adjusted closes without dividend adjustments.
    # Benchmarks use adjusted closes and keep their trading-day gaps.
    try:
        closes = current_market().closes(
            symbol, days[0].date() - MAX_LOOKBACK, days[-1].date(), adjusted=benchmark
        )
    except MarketDataError as exc:
        raise HistoryUnavailable(str(exc)) from exc
    if closes.empty:
        raise HistoryUnavailable(f"no price history for {symbol}")
    closes = closes.where((closes > 0) & (closes < float("inf")))
    errors = _one_day_errors(closes)
    closes = closes.drop(errors)
    sessions = closes.dropna().index
    if benchmark:
        # Only the opening day may use an earlier close.
        opening = closes.reindex(days[:1], method="ffill", tolerance=MAX_LOOKBACK)
        closes = closes.reindex(days)
        closes.iloc[:1] = opening
    else:
        closes = closes.reindex(days, method="ffill", tolerance=MAX_LOOKBACK)

    currency = get_currency(symbol)
    if currency not in rates_by_currency:
        rates_by_currency[currency] = daily_eur_rates(currency, days)
    rates = rates_by_currency[currency]
    if benchmark and (closes.notna() & rates.isna()).any():
        raise FxError(f"Missing historical FX for benchmark {symbol}.")
    prices = closes * rates
    return _Prices(prices.where((prices > 0) & (prices < float("inf"))), rates, sessions, errors)


def _daily_flows(
    transactions_by_symbol: dict[str, list[Transaction]], days: pd.DatetimeIndex
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Purchases including fees, sale proceeds after fees, and the cost of what was sold."""
    purchases = pd.DataFrame(0.0, index=days, columns=list(transactions_by_symbol))
    sales, sold_cost = purchases.copy(), purchases.copy()
    for symbol, transactions in transactions_by_symbol.items():
        for txn in transactions:
            day = pd.Timestamp(_parse_trade_date(txn.trade_date))
            if txn.price_eur is None or txn.commission_eur is None:
                reason = txn.fx_issue or "Missing EUR price or commission."
                raise HistoryUnavailable(f"cash flow unavailable for {symbol} on {day.date()}: {reason}")
            amount = txn.quantity * txn.price_eur
            buying = txn.txn_type == "BUY"
            amount += txn.commission_eur if buying else -txn.commission_eur
            if not isfinite(amount):
                raise HistoryUnavailable(f"invalid EUR cash flow for {symbol} on {day.date()}")
            (purchases if buying else sales).loc[day, symbol] += amount
            if not buying:
                if txn.cost_eur is None:
                    raise HistoryUnavailable(f"cost of the shares sold unavailable for {symbol} on {day.date()}")
                sold_cost.loc[day, symbol] += txn.cost_eur
    return purchases, sales, sold_cost


def _replicate_contribution_growth(
    daily_delta: pd.Series, benchmark_price_eur: pd.Series
) -> pd.Series:
    """Invest each daily net flow at the next available close, including today.

    Gaps stay unvalued. Queued flows execute in date order so a later deposit
    cannot fund an earlier sale. No trades execute beyond the report cutoff.
    """
    prices = benchmark_price_eur.reindex(daily_delta.index)
    pending = []
    units = 0.0
    values = []
    for flow, price in zip(daily_delta, prices, strict=True):
        if flow:
            pending.append(flow)
        if pd.isna(price) or not 0 < price < float("inf"):
            values.append(float("nan"))
            continue
        for amount in pending:
            change = amount / price
            if not isfinite(change):
                raise _BenchmarkUnavailable("invalid matched investment size")
            if change < 0 and isclose(units, -change, rel_tol=1e-12):
                units = 0.0
            else:
                units += change
            if units < 0:
                raise _BenchmarkUnavailable("sale proceeds exceed the benchmark investment value")
        pending.clear()
        value = units * price
        if not isfinite(value):
            raise _BenchmarkUnavailable("invalid matched investment value")
        values.append(value)
    result = pd.Series(values, index=daily_delta.index, dtype=float)
    if result.isna().all():
        raise _BenchmarkUnavailable("no usable benchmark closes")
    return result
