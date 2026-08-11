import sys
from datetime import date, timedelta

import yfinance as yf

_currency_cache: dict[str, str] = {}
_historical_rate_cache: dict[tuple[str, str], float] = {}


def get_currency(symbol: str) -> str:
    if symbol not in _currency_cache:
        try:
            info = yf.Ticker(symbol).info
            _currency_cache[symbol] = info.get("currency") or "EUR"
        except Exception as exc:
            print(f"Warning: could not fetch currency for {symbol}: {exc}", file=sys.stderr)
            _currency_cache[symbol] = "EUR"
    return _currency_cache[symbol]


def eur_rate_on_date(currency: str, trade_date: str) -> float:
    """Rate to multiply a `currency` amount by to get EUR, as of `trade_date` (YYYYMMDD)."""
    if currency == "EUR":
        return 1.0

    cache_key = (currency, trade_date)
    if cache_key in _historical_rate_cache:
        return _historical_rate_cache[cache_key]

    rate = 1.0
    try:
        day = date(int(trade_date[:4]), int(trade_date[4:6]), int(trade_date[6:8]))
        # Widen the window to cover weekends/holidays with no FX quote.
        start = day - timedelta(days=5)
        end = day + timedelta(days=1)
        hist = yf.Ticker(f"EUR{currency}=X").history(start=start, end=end)
        if not hist.empty:
            rate = 1.0 / float(hist["Close"].iloc[-1])
        else:
            print(
                f"Warning: no historical EUR/{currency} rate for {trade_date}; treating as 1:1",
                file=sys.stderr,
            )
    except Exception as exc:
        print(
            f"Warning: could not fetch historical EUR/{currency} rate for {trade_date}: {exc}; "
            "treating as 1:1",
            file=sys.stderr,
        )

    _historical_rate_cache[cache_key] = rate
    return rate
