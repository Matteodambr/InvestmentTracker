import sys
from datetime import date, datetime

import pandas as pd
import yfinance as yf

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

_daily_fx_cache: dict[str, pd.Series] = {}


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

    date_index = pd.date_range(first_date, date.today(), freq="D")

    shares_by_symbol = _daily_shares_by_symbol(transactions_by_symbol, date_index)

    portfolio_value = pd.Series(0.0, index=date_index)
    asset_class_value = pd.DataFrame(0.0, index=date_index, columns=[])

    for symbol, shares in shares_by_symbol.items():
        if not shares.any():
            continue
        currency = _symbol_currency(symbol)
        prices = _daily_close_prices(symbol, first_date, date.today())
        if prices is None:
            continue
        fx = _daily_fx_rates(currency).reindex(date_index).ffill().bfill()
        prices_eur = prices.reindex(date_index).ffill().bfill() * fx
        symbol_value = shares * prices_eur
        portfolio_value = portfolio_value.add(symbol_value, fill_value=0.0)

        asset_class = asset_class_by_symbol.get(symbol, "Unknown")
        if asset_class not in asset_class_value.columns:
            asset_class_value[asset_class] = 0.0
        asset_class_value[asset_class] = asset_class_value[asset_class].add(
            symbol_value, fill_value=0.0
        )

    invested_capital, daily_delta = _invested_capital_series(
        transactions_by_symbol, date_index
    )

    history_df = pd.DataFrame(
        {"portfolio_value": portfolio_value, "invested_capital": invested_capital},
        index=date_index,
    )

    for slug, (_, ticker) in BENCHMARK_TICKERS.items():
        try:
            benchmark_prices_eur = _benchmark_prices_eur(ticker, first_date, date_index)
        except Exception as exc:
            print(
                f"Warning: could not fetch benchmark data for {ticker}: {exc}; "
                "skipping this benchmark",
                file=sys.stderr,
            )
            history_df[f"benchmark_{slug}"] = float("nan")
            continue
        if benchmark_prices_eur is None:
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
        events = sorted(
            (_parse_trade_date(t.trade_date), t.quantity, t.txn_type) for t in transactions
        )
        deltas = pd.Series(0.0, index=date_index)
        warned = False
        running = 0.0
        for txn_date, quantity, txn_type in events:
            ts = pd.Timestamp(txn_date)
            if ts not in deltas.index:
                continue
            signed = quantity if txn_type == "BUY" else -quantity
            deltas.loc[ts] += signed
            running += signed
            if running < 0 and not warned:
                print(
                    f"Warning: reconstructed share count for {symbol} went negative "
                    f"on {txn_date} (sells not matched by prior buys in this CSV); "
                    "historical chart figures for this symbol may be inaccurate",
                    file=sys.stderr,
                )
                warned = True
        result[symbol] = deltas.cumsum()
    return result


def _symbol_currency(symbol: str) -> str:
    from investment_tracker.fx import get_currency

    return get_currency(symbol)


def _daily_close_prices(symbol: str, start: date, end: date) -> pd.Series | None:
    try:
        hist = yf.Ticker(symbol).history(start=start, end=end + pd.Timedelta(days=1))
    except Exception as exc:
        print(f"Warning: could not fetch price history for {symbol}: {exc}", file=sys.stderr)
        return None
    if hist is None or hist.empty or "Close" not in hist:
        print(f"Warning: no price history available for {symbol}", file=sys.stderr)
        return None
    closes = hist["Close"]
    closes.index = pd.to_datetime(closes.index).tz_localize(None).normalize()
    return closes[~closes.index.duplicated(keep="last")]


def _daily_fx_rates(currency: str) -> pd.Series:
    if currency == "EUR":
        return pd.Series(1.0, index=pd.date_range("2000-01-01", date.today(), freq="D"))

    if currency in _daily_fx_cache:
        return _daily_fx_cache[currency]

    full_range = pd.date_range("2000-01-01", date.today(), freq="D")
    rate = pd.Series(1.0, index=full_range)
    try:
        hist = yf.Ticker(f"EUR{currency}=X").history(start="2000-01-01")
        if hist is not None and not hist.empty and "Close" in hist:
            closes = hist["Close"]
            closes.index = pd.to_datetime(closes.index).tz_localize(None).normalize()
            closes = closes[~closes.index.duplicated(keep="last")]
            rate = (1.0 / closes).reindex(full_range).ffill().bfill()
        else:
            print(
                f"Warning: no historical EUR/{currency} rate series available; "
                "treating as 1:1 for historical charts",
                file=sys.stderr,
            )
    except Exception as exc:
        print(
            f"Warning: could not fetch historical EUR/{currency} rate series: {exc}; "
            "treating as 1:1 for historical charts",
            file=sys.stderr,
        )

    _daily_fx_cache[currency] = rate
    return rate


def _invested_capital_series(
    transactions_by_symbol: dict[str, list[Transaction]],
    date_index: pd.DatetimeIndex,
) -> tuple[pd.Series, pd.Series]:
    """Returns (cumulative invested_capital, daily net cash-flow delta)."""
    daily_delta = pd.Series(0.0, index=date_index)
    for transactions in transactions_by_symbol.values():
        for txn in transactions:
            ts = pd.Timestamp(_parse_trade_date(txn.trade_date))
            if ts not in daily_delta.index:
                continue
            cash_flow = txn.quantity * txn.price_eur
            if txn.txn_type == "BUY":
                cash_flow += txn.commission_eur
            else:
                cash_flow = -(cash_flow - txn.commission_eur)
            daily_delta.loc[ts] += cash_flow
    return daily_delta.cumsum(), daily_delta


def _benchmark_prices_eur(
    ticker: str, first_date: date, date_index: pd.DatetimeIndex
) -> pd.Series | None:
    prices = _daily_close_prices(ticker, first_date, date.today())
    if prices is None:
        return None
    currency = _symbol_currency(ticker)
    fx = _daily_fx_rates(currency).reindex(date_index).ffill().bfill()
    # Benchmarks may start trading later than the portfolio (e.g. a fund
    # inception after the user's first transaction) or have gaps at the
    # start of the requested range; leave those as NaN rather than
    # forward/back-filling across a real absence of data, so the chart
    # honestly shows the benchmark line starting late.
    return prices.reindex(date_index) * fx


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
