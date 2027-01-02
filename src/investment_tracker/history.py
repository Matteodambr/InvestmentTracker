import sys
from datetime import date, timedelta
from decimal import Decimal
from math import isclose, isfinite

import pandas as pd
import yfinance as yf

from investment_tracker.fx import MAX_LOOKBACK, FxError, daily_eur_rates, get_currency
from investment_tracker.models import Transaction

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


def build_portfolio_history(
    transactions_by_symbol: dict[str, list[Transaction]],
    asset_class_by_symbol: dict[str, str],
    *,
    as_of: date | None = None,
    issues: list[str] | None = None,
    current_prices: dict[str, float | None] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Reconstruct daily portfolio value, invested capital, benchmark growth,
    and asset-class allocation since the first transaction.

    Returns (history_df, asset_class_history_df), both date-indexed daily
    DataFrames. history_df columns: portfolio_value, invested_capital,
    benchmark_<slug> for each entry in BENCHMARK_TICKERS. asset_class_history_df
    has one column per asset class (EUR market value on that date).

    An explicit as_of bounds both trades and market data, inclusively.
    If current_prices is supplied, use the same frozen prices as the holdings
    table for the final day. A benchmark failure leaves its series unavailable and adds a message
    to issues when supplied. Unusable portfolio history raises instead.
    """
    if as_of is not None:
        transactions_by_symbol = {
            symbol: [txn for txn in trades if _parse_trade_date(txn.trade_date) <= as_of]
            for symbol, trades in transactions_by_symbol.items()
        }
    first_date = _first_transaction_date(transactions_by_symbol)
    if first_date is None:
        raise HistoryUnavailable("no transaction history available to reconstruct")

    end = as_of or date.today()
    if first_date > end:
        raise HistoryUnavailable("transaction history starts in the future")
    date_index = pd.date_range(first_date, end, freq="D")
    rates_by_currency: dict[str, pd.Series] = {}

    shares_by_symbol = _daily_shares_by_symbol(transactions_by_symbol, date_index)
    invested_capital, daily_delta = _invested_capital_series(transactions_by_symbol, date_index)

    portfolio_value = pd.Series(0.0, index=date_index)
    asset_class_value = pd.DataFrame(0.0, index=date_index, columns=[])

    for symbol, shares in shares_by_symbol.items():
        if not shares.any():
            continue
        if current_prices is not None:
            previous = date_index[:-1]
            prices_eur = pd.Series(float("nan"), index=date_index)
            if shares.iloc[:-1].any():
                prices_eur.iloc[:-1] = _daily_prices_eur(
                    symbol, previous, rates_by_currency
                ).to_numpy()
            if shares.iloc[-1] > 0:
                prices_eur.iloc[-1] = current_prices.get(symbol) or float("nan")
        else:
            prices_eur = _daily_prices_eur(symbol, date_index, rates_by_currency)
        held = shares > 0
        missing = held & prices_eur.isna()
        if missing.any():
            raise HistoryUnavailable(
                f"missing or stale close or FX for {symbol} on {missing.idxmax().date()}"
            )
        symbol_value = (shares * prices_eur).where(held, 0.0)
        portfolio_value += symbol_value

        asset_class = asset_class_by_symbol.get(symbol, "Unknown")
        if asset_class not in asset_class_value.columns:
            asset_class_value[asset_class] = 0.0
        asset_class_value[asset_class] += symbol_value

    history_df = pd.DataFrame(
        {
            "portfolio_value": portfolio_value,
            "invested_capital": invested_capital,
            "net_purchases": daily_delta,
        },
        index=date_index,
    )

    # Benchmarks use their own closing prices through the entire range.
    if current_prices is not None:
        rates_by_currency.clear()
    for slug, (name, ticker) in BENCHMARK_TICKERS.items():
        column = f"benchmark_{slug}"
        try:
            benchmark_prices_eur = _daily_prices_eur(
                ticker, date_index, rates_by_currency, benchmark=True
            )
            history_df[column] = _replicate_contribution_growth(daily_delta, benchmark_prices_eur)
        except _BenchmarkUnavailable as exc:
            reason = str(exc)
        except FxError:
            reason = "listing currency or historical FX unavailable"
        except Exception:
            reason = "price history unavailable"
        else:
            continue
        history_df[column] = float("nan")
        message = f"{name} matched investment unavailable: {reason}."
        if issues is not None:
            issues.append(message)
        else:
            print(f"Warning: {message}", file=sys.stderr)

    return history_df, asset_class_value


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


def _daily_prices_eur(
    symbol: str,
    days: pd.DatetimeIndex,
    rates_by_currency: dict[str, pd.Series],
    *,
    benchmark: bool = False,
) -> pd.Series:
    # Portfolio values use split-adjusted closes without dividend adjustments.
    # Preserve the existing adjusted benchmark series and its trading-day gaps.
    hist = yf.Ticker(symbol).history(
        start=days[0].date() if benchmark else days[0].date() - MAX_LOOKBACK,
        end=days[-1].date() + timedelta(days=1),
        auto_adjust=benchmark,
    )
    if hist is None or hist.empty or "Close" not in hist:
        raise HistoryUnavailable(f"no price history for {symbol}")
    closes = pd.to_numeric(hist["Close"], errors="coerce").astype(float)
    closes.index = pd.to_datetime(closes.index).tz_localize(None).normalize()
    closes = closes[~closes.index.duplicated(keep="last")].sort_index()
    closes = closes.where((closes > 0) & (closes < float("inf")))
    if benchmark:
        closes = closes.reindex(days)
    else:
        closes = closes.reindex(days, method="ffill", tolerance=MAX_LOOKBACK)

    currency = get_currency(symbol)
    if currency not in rates_by_currency:
        rates_by_currency[currency] = daily_eur_rates(currency, days)
    rates = rates_by_currency[currency]
    if benchmark and (closes.notna() & rates.isna()).any():
        raise FxError(f"Missing historical FX for benchmark {symbol}.")
    prices = closes * rates
    return prices.where((prices > 0) & (prices < float("inf")))


def _invested_capital_series(
    transactions_by_symbol: dict[str, list[Transaction]],
    date_index: pd.DatetimeIndex,
) -> tuple[pd.Series, pd.Series]:
    """Returns (cumulative invested_capital, daily net cash-flow delta)."""
    daily_delta = pd.Series(0.0, index=date_index)
    for symbol, transactions in transactions_by_symbol.items():
        for txn in transactions:
            ts = pd.Timestamp(_parse_trade_date(txn.trade_date))
            if ts not in daily_delta.index:
                raise HistoryUnavailable(f"trade date outside valuation period for {symbol}")
            if txn.price_eur is None or txn.commission_eur is None:
                reason = txn.fx_issue or "Missing EUR price or commission."
                raise HistoryUnavailable(f"cash flow unavailable for {symbol} on {ts.date()}: {reason}")
            cash_flow = txn.quantity * txn.price_eur
            if txn.txn_type == "BUY":
                cash_flow += txn.commission_eur
            else:
                cash_flow = -(cash_flow - txn.commission_eur)
            if not isfinite(cash_flow):
                raise HistoryUnavailable(f"invalid EUR cash flow for {symbol} on {ts.date()}")
            daily_delta.loc[ts] += cash_flow
    return daily_delta.cumsum(), daily_delta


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
