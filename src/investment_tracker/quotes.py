"""One regular-session quote and FX snapshot per report."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yfinance as yf

from investment_tracker.fx import MAX_LOOKBACK, FxError, quote_unit


@dataclass(frozen=True)
class Quote:
    currency: str | None
    quote_at: datetime | None
    fx_at: datetime | None = None
    price_eur: float | None = None
    eur_rate: float | None = None
    issues: tuple[str, ...] = ()


def positive_price(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return price if 0 < price < float("inf") else None


def _market_time(value: object) -> datetime | None:
    """Yahoo normally supplies epoch seconds. Never assume a local time zone."""
    try:
        if isinstance(value, str) and not value.isdigit():
            value = datetime.fromisoformat(value)
        if isinstance(value, datetime):
            return value.astimezone(UTC) if value.utcoffset() is not None else None
        if not isinstance(value, bool):
            return datetime.fromtimestamp(float(value), UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return None


class QuoteBook:
    def __init__(self, as_of: datetime, *, latest_splits: dict[str, date] | None = None):
        if as_of.utcoffset() is None:
            raise ValueError("A timezone-aware quotation cutoff is required.")
        self.as_of = as_of.astimezone(UTC)
        self._latest_splits = latest_splits or {}
        self._info: dict[str, dict] = {}

    def info(self, symbol: str) -> dict:
        """Cache failed requests too, so simulations and holdings cannot disagree."""
        if not isinstance(symbol, str) or not symbol:
            return {}
        key = symbol.upper()
        if key not in self._info:
            try:
                info = yf.Ticker(key).info
            except Exception:
                info = {}
            if not isinstance(info, dict):
                info = {}
            if str(info.get("symbol", key)).upper() != key:
                # Retain evidence of the mismatch, never another listing's metadata.
                info = {"symbol": info["symbol"]}
            self._info[key] = dict(info)
        return self._info[key]

    def prefetch(self, symbols: Iterable[str]) -> None:
        """Collect observations before the caller sets the final report cutoff."""
        for symbol in symbols:
            info = self.info(symbol)
            try:
                major, _ = quote_unit(info.get("currency"))
            except FxError:
                continue
            if major != "EUR":
                self.info(f"EUR{major}=X")

    def _regular_price(
        self, symbol: str, label: str
    ) -> tuple[float | None, datetime | None, str | None]:
        info = self.info(symbol)
        if not info:
            return None, None, f"{label} unavailable"
        if str(info.get("symbol", symbol)).upper() != symbol.upper():
            return None, None, f"{label} ticker mismatch"
        at = _market_time(info.get("regularMarketTime"))
        if at is None:
            return None, None, f"{label} timestamp missing or invalid"
        if at > self.as_of:
            return None, at, f"{label} timestamp after cutoff"
        if self.as_of.date() - at.date() > MAX_LOOKBACK:
            return None, at, f"{label} older than {MAX_LOOKBACK.days} days"
        price = positive_price(info.get("regularMarketPrice"))
        if price is None:
            return None, at, f"{label} missing or invalid"
        return price, at, None

    def value(self, symbol: str, listing_currency: str | None = None) -> Quote:
        price, at, issue = self._regular_price(symbol, "Quote")
        if issue:
            return Quote(listing_currency, at, issues=(issue,))

        info = self.info(symbol)
        split_date = self._latest_splits.get(symbol.upper())
        if split_date is not None:
            try:
                zone = ZoneInfo(info.get("exchangeTimezoneName") or "UTC")
            except (TypeError, ValueError, ZoneInfoNotFoundError):
                return Quote(listing_currency, at, issues=("Split timezone unavailable",))
            if at.astimezone(zone).date() < split_date:
                return Quote(listing_currency, at, issues=("Quote predates split",))
        currency = info.get("currency")
        try:
            major, scale = quote_unit(currency)
            if listing_currency is not None and quote_unit(listing_currency) != (major, scale):
                return Quote(listing_currency, at, issues=("Listing currency or unit mismatch",))
        except FxError:
            return Quote(listing_currency, at, issues=("Currency missing or invalid",))

        rate = scale
        fx_at = None
        if major != "EUR":
            pair = f"EUR{major}=X"
            spot, fx_at, issue = self._regular_price(pair, "FX rate")
            if issue:
                return Quote(currency, at, fx_at, issues=(issue,))
            if self.info(pair).get("currency") != major:
                return Quote(currency, at, fx_at, issues=("FX currency missing or inconsistent",))
            rate = scale / spot
        converted = positive_price(price * rate)
        if converted is None:
            return Quote(currency, at, fx_at, issues=("EUR conversion invalid",))
        return Quote(currency.strip(), at, fx_at, converted, rate)
