import sys
from datetime import date, timedelta
from decimal import Decimal
from math import isfinite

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


def build_portfolio_history(
    transactions_by_symbol: dict[str, list[Transaction]],
    asset_class_by_symbol: dict[str, str],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Reconstruct daily portfolio value, invested capital, benchmark growth,
    and asset-class allocation since the first transaction.

    Returns (history_df, asset_class_history_df), both date-indexed daily
    DataFrames. history_df columns: portfolio_value, invested_capital,
    benchmark_<slug> for each entry in BENCHMARK_TICKERS. asset_class_history_df
    has one column per asset class (EUR market value on that date).

    Raises if there is no usable transaction history; callers should catch
    broadly and degrade to a report without historical charts.
    """
    first_date = _first_transaction_date(transactions_by_symbol)
    if first_date is None:
        raise ValueError("no transaction history available to reconstruct")

    today = date.today()
    if first_date > today:
        raise ValueError("transaction history starts in the future")
    date_index = pd.date_range(first_date, today, freq="D")
    rates_by_currency: dict[str, pd.Series] = {}

    shares_by_symbol = _daily_shares_by_symbol(transactions_by_symbol, date_index)
    invested_capital, daily_delta = _invested_capital_series(transactions_by_symbol, date_index)

    portfolio_value = pd.Series(0.0, index=date_index)
    asset_class_value = pd.DataFrame(0.0, index=date_index, columns=[])

    for symbol, shares in shares_by_symbol.items():
        if not shares.any():
            continue
        prices_eur = _daily_prices_eur(symbol, date_index, rates_by_currency)
        held = shares > 0
        missing = held & prices_eur.isna()
        if missing.any():
            raise ValueError(
                f"missing or stale close or FX for {symbol} on {missing.idxmax().date()}"
            )
        symbol_value = (shares * prices_eur).where(held, 0.0)
        portfolio_value += symbol_value

        asset_class = asset_class_by_symbol.get(symbol, "Unknown")
        if asset_class not in asset_class_value.columns:
            asset_class_value[asset_class] = 0.0
        asset_class_value[asset_class] += symbol_value

    history_df = pd.DataFrame(
        {"portfolio_value": portfolio_value, "invested_capital": invested_capital},
        index=date_index,
    )

    for slug, (_, ticker) in BENCHMARK_TICKERS.items():
        try:
            benchmark_prices_eur = _daily_prices_eur(
                ticker, date_index, rates_by_currency, benchmark=True
            )
        except Exception as exc:
            print(
                f"Warning: could not fetch benchmark data for {ticker}: {exc}; "
                "skipping this benchmark",
                file=sys.stderr,
            )
            history_df[f"benchmark_{slug}"] = float("nan")
            continue
        history_df[f"benchmark_{slug}"] = _replicate_contribution_growth(
            daily_delta, benchmark_prices_eur
        )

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
                raise ValueError(f"trade date outside valuation period for {symbol}")
            quantity = Decimal(str(txn.quantity))
            running += quantity if txn.txn_type == "BUY" else -quantity
            if running < 0:
                raise ValueError(f"negative share count for {symbol} on {ts.date()}")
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
        raise ValueError(f"no price history for {symbol}")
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
                raise ValueError(f"trade date outside valuation period for {symbol}")
            if txn.price_eur is None or txn.commission_eur is None:
                reason = txn.fx_issue or "Missing EUR price or commission."
                raise ValueError(f"cash flow unavailable for {symbol} on {ts.date()}: {reason}")
            cash_flow = txn.quantity * txn.price_eur
            if txn.txn_type == "BUY":
                cash_flow += txn.commission_eur
            else:
                cash_flow = -(cash_flow - txn.commission_eur)
            if not isfinite(cash_flow):
                raise ValueError(f"invalid EUR cash flow for {symbol} on {ts.date()}")
            daily_delta.loc[ts] += cash_flow
    return daily_delta.cumsum(), daily_delta


def _replicate_contribution_growth(
    daily_delta: pd.Series, benchmark_price_eur: pd.Series
) -> pd.Series:
    """Simulate investing each day's net contribution into the benchmark at
    that day's price, so the benchmark line reflects the same contribution
    timing as the real portfolio (money-weighted, not a plain rebased index).

    Contributions made before the benchmark has any price data (e.g. a fund
    inception after the user's first transaction) are queued and invested in
    a lump on the first day price data is available, rather than lost.
    """
    has_price = benchmark_price_eur.notna()
    first_valid_idx = has_price.idxmax() if has_price.any() else None

    effective_delta = daily_delta.copy()
    if first_valid_idx is not None and first_valid_idx != daily_delta.index[0]:
        pre_inception = daily_delta.loc[: first_valid_idx].iloc[:-1].sum()
        effective_delta.loc[: first_valid_idx] = 0.0
        effective_delta.loc[first_valid_idx] += pre_inception

    valid_price = benchmark_price_eur.where(benchmark_price_eur > 0)
    units_bought = (effective_delta / valid_price).where(has_price, 0.0)
    cumulative_units = units_bought.cumsum()
    value = cumulative_units * benchmark_price_eur
    return value.where(has_price)
