from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd
import yfinance as yf


class FxError(ValueError):
    """Listing units or an exchange rate could not be established."""


MAX_LOOKBACK = timedelta(days=5)
# Yahoo's unit codes are case-sensitive. GBP and GBp differ by a factor of 100.
_MINOR_UNITS = {"GBp": "GBP", "GBX": "GBP", "ZAc": "ZAR", "ILA": "ILS", "ILa": "ILS"}


@dataclass
class _FxCache:
    currencies: dict[str, str] = field(default_factory=dict)
    rates: dict[tuple[str, str], float] = field(default_factory=dict)


_cache: ContextVar[_FxCache | None] = ContextVar("report_fx", default=None)


@contextmanager
def report_fx_cache():
    """Keep conversions local to one build, including when reports run concurrently."""
    token = _cache.set(_FxCache())
    try:
        yield
    finally:
        _cache.reset(token)


def quote_unit(currency: str) -> tuple[str, float]:
    """Return the FX currency and the number of major units per quoted unit."""
    code = currency.strip() if isinstance(currency, str) else ""
    if code in _MINOR_UNITS:
        return _MINOR_UNITS[code], 0.01
    if len(code) != 3 or not code.isascii() or not code.isalpha() or code.upper() in {"NAN", "XXX"}:
        raise FxError("Missing or invalid listing currency.")
    return code.upper(), 1.0


def get_currency(symbol: str) -> str:
    currencies = (_cache.get() or _FxCache()).currencies
    if symbol not in currencies:
        try:
            currency = yf.Ticker(symbol).info.get("currency")
            quote_unit(currency)
        except Exception as exc:
            raise FxError(f"Could not determine listing currency for {symbol}.") from exc
        currencies[symbol] = currency.strip()
    return currencies[symbol]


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
    rates = (_cache.get() or _FxCache()).rates
    if key not in rates:
        try:
            if len(trade_date) != 8 or not trade_date.isdigit():
                raise ValueError
            day = date.fromisoformat(trade_date)
        except (TypeError, ValueError) as exc:
            raise FxError("Expected a valid FX date (YYYYMMDD).") from exc
        rate = float(daily_eur_rates(currency, pd.DatetimeIndex([day])).iloc[0])
        if not 0 < rate < float("inf"):
            raise FxError(f"No usable EUR conversion for {currency} as of {day}.")
        rates[key] = rate
    return rates[key]
