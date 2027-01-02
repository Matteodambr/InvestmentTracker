from datetime import date, timedelta
from functools import cache

import pandas as pd
import yfinance as yf


class FxError(ValueError):
    """Listing units or an exchange rate could not be established."""


MAX_LOOKBACK = timedelta(days=5)
# Yahoo's unit codes are case-sensitive. GBP and GBp differ by a factor of 100.
_MINOR_UNITS = {"GBp": "GBP", "GBX": "GBP", "ZAc": "ZAR", "ILA": "ILS", "ILa": "ILS"}
_currency_cache: dict[str, str] = {}
_historical_rate_cache: dict[tuple[str, str], float] = {}


def quote_unit(currency: str) -> tuple[str, float]:
    """Return the FX currency and the number of major units per quoted unit."""
    code = currency.strip() if isinstance(currency, str) else ""
    if code in _MINOR_UNITS:
        return _MINOR_UNITS[code], 0.01
    if len(code) != 3 or not code.isascii() or not code.isalpha() or code.upper() in {"NAN", "XXX"}:
        raise FxError("Missing or invalid listing currency.")
    return code.upper(), 1.0


def get_currency(symbol: str) -> str:
    if symbol not in _currency_cache:
        try:
            currency = yf.Ticker(symbol).info.get("currency")
            quote_unit(currency)
        except Exception as exc:
            raise FxError(f"Could not determine listing currency for {symbol}.") from exc
        _currency_cache[symbol] = currency.strip()
    return _currency_cache[symbol]


@cache
def current_eur_rate(currency: str) -> float:
    """Spot EUR per quoted unit for this CLI invocation."""
    major, scale = quote_unit(currency)
    if major == "EUR":
        return scale
    try:
        info = yf.Ticker(f"EUR{major}=X").info
        quote = float(info.get("currentPrice") or info.get("regularMarketPrice"))
    except Exception as exc:
        raise FxError(f"Could not fetch current EUR/{major} rate.") from exc
    if not 0 < quote < float("inf"):
        raise FxError(f"Invalid current EUR/{major} rate.")
    return scale / quote


def daily_eur_rates(currency: str, days: pd.DatetimeIndex) -> pd.Series:
    """EUR per listing unit. Missing or stale days stay unavailable to the caller."""
    major, scale = quote_unit(currency)
    if major == "EUR":
        return pd.Series(scale, index=days)
    try:
        hist = yf.Ticker(f"EUR{major}=X").history(
            start=days[0].date() - MAX_LOOKBACK,
            end=days[-1].date() + timedelta(days=1),
        )
        if hist is None or hist.empty or "Close" not in hist:
            raise FxError(f"No historical EUR/{major} rates available.")
        closes = pd.to_numeric(hist["Close"], errors="coerce").astype(float)
        closes.index = pd.to_datetime(closes.index).tz_localize(None).normalize()
        closes = closes[~closes.index.duplicated(keep="last")].sort_index()
        # Carry over short market closures only. An explicit invalid close
        # invalidates that day until the next usable observation.
        rates = scale / closes.where(closes > 0)
        rates = rates.where((rates > 0) & (rates < float("inf")))
        return rates.reindex(days, method="ffill", tolerance=MAX_LOOKBACK)
    except FxError:
        raise
    except Exception as exc:
        raise FxError(f"Could not fetch historical EUR/{major} rates.") from exc


def eur_rate_on_date(currency: str, trade_date: str) -> float:
    """EUR per listing unit on or up to five calendar days before YYYYMMDD."""
    key = (currency, trade_date)
    if key not in _historical_rate_cache:
        try:
            if len(trade_date) != 8 or not trade_date.isdigit():
                raise ValueError
            day = date.fromisoformat(trade_date)
        except (TypeError, ValueError) as exc:
            raise FxError("Expected a valid FX date (YYYYMMDD).") from exc
        rate = float(daily_eur_rates(currency, pd.DatetimeIndex([day])).iloc[0])
        if not 0 < rate < float("inf"):
            raise FxError(f"No usable EUR conversion for {currency} as of {day}.")
        _historical_rate_cache[key] = rate
    return _historical_rate_cache[key]
