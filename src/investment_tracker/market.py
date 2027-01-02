"""The only module that requests market data. Every response passes through the store.

A failed or unusable response never replaces stored data. The report then uses the
earlier data and says so.
"""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import yfinance as yf

from investment_tracker.config import RefreshConfig
from investment_tracker.store import Document, Store

_ACTIONS_MAX_AGE = timedelta(hours=12)
# Refetch a few sessions before the last stored close. Comparing them reveals a split
# or dividend that has rescaled the earlier closes.
_OVERLAP = timedelta(days=10)
_SAME_CLOSE = 1e-4
_INFO_FIELDS = (
    "symbol", "currency", "regularMarketPrice", "regularMarketTime", "exchangeTimezoneName",
    "exchange", "isin", "quoteType", "sector", "industry", "country", "longName", "shortName",
    "targetMeanPrice", "netExpenseRatio",
)


class MarketDataError(ValueError):
    """Stored data is no longer usable and could not be replaced."""


def positive_price(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return price if 0 < price < float("inf") else None


def market_time(value: object) -> datetime | None:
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


# Requests. Each raises or returns None when the provider fails.


def _request_info(symbol: str) -> dict | None:
    info = yf.Ticker(symbol).info
    if not isinstance(info, dict):
        return None
    return {key: info[key] for key in _INFO_FIELDS if info.get(key) is not None}


def _request_actions(symbol: str) -> dict | None:
    ticker = yf.Ticker(symbol)
    dividends, splits = ticker.dividends, ticker.splits
    # yfinance returns None after a failed request and an empty series for no events.
    if dividends is None or splits is None:
        return None
    # Some listings have a payout currency distinct from their quote currency.
    if isinstance(dividends, pd.Series):
        dividends = dividends.to_frame(name="Dividends")
    if "Dividends" not in dividends:
        return None
    payouts = []
    for timestamp, row in dividends.sort_index().iterrows():
        currency = row.get("currency")
        payouts.append([
            timestamp.date().isoformat(), float(row["Dividends"]),
            None if pd.isna(currency) or not currency else str(currency),
        ])
    return {
        "dividends": payouts,
        "splits": [[t.date().isoformat(), float(ratio)] for t, ratio in splits.items()],
    }


def _request_fund(symbol: str) -> dict | None:
    funds = yf.Ticker(symbol).funds_data
    sectors, holdings = funds.sector_weightings, funds.top_holdings
    top = []
    if holdings is not None:
        top = [[str(key), row.get("Holding Percent")] for key, row in holdings.iterrows()]
    return {
        "sector_weightings": sectors if isinstance(sectors, dict) else {},
        "top_holdings": [[key, None if pd.isna(weight) else float(weight)] for key, weight in top],
    }


def _request_closes(symbol: str, start: date, adjusted: bool) -> pd.Series:
    """Closes from start to now. A session still in progress is replaced by the next refresh."""
    hist = yf.Ticker(symbol).history(
        start=start, end=datetime.now(UTC).date() + timedelta(days=2), auto_adjust=adjusted
    )
    if hist is None or hist.empty or "Close" not in hist:
        return pd.Series(dtype=float)
    closes = pd.to_numeric(hist["Close"], errors="coerce").astype(float)
    closes.index = pd.to_datetime(closes.index).tz_localize(None).normalize()
    closes = closes[~closes.index.duplicated(keep="last")].sort_index()
    # Yahoo can list a session before publishing its close. Keep gaps in the past only.
    return closes.loc[: closes.last_valid_index()] if closes.notna().any() else closes.iloc[:0]


# Checks before a response replaces stored data.


def _usable_info(symbol: str, info: dict, _: Document | None) -> bool:
    return (
        str(info.get("symbol", symbol)).upper() == symbol
        and bool(info.get("currency"))
        and bool(info.get("quoteType"))
        and positive_price(info.get("regularMarketPrice")) is not None
        and market_time(info.get("regularMarketTime")) is not None
    )


def _keeps_sections(_: str, payload: dict, stored: Document | None) -> bool:
    """Reject a response that has lost an entire section present in the stored copy."""
    return stored is None or all(payload[key] or not stored.payload[key] for key in payload)


class MarketData:
    def __init__(self, store: Store | None = None, refresh: RefreshConfig | None = None):
        self.policy = refresh or RefreshConfig()
        self._store = store or Store()
        self._attempted: set[tuple[str, str]] = set()
        self._failed: set[tuple] = set()
        self._rejected: dict[tuple[str, str], dict] = {}
        self._close_requests: dict[tuple[str, bool], date] = {}
        self._unusable_closes: set[tuple[str, bool]] = set()
        self._quotes_requested = False
        self._served: dict[str, dict[str, datetime]] = {}
        self._notes: dict[str, None] = {}
        self._stale: dict[str, dict[str, datetime]] = {}

    def _due(self, fetched_at: datetime | None, max_age: timedelta) -> bool:
        if self.policy.mode == "offline":
            return False
        if fetched_at is None or self.policy.mode == "refresh":
            return True
        if self.policy.mode == "manual":
            return False
        return not timedelta(0) <= datetime.now(UTC) - fetched_at <= max_age

    def _document(
        self, kind: str, symbol: str, max_age: timedelta,
        request: Callable[[str], dict | None],
        usable: Callable[[str, dict, Document | None], bool],
    ) -> Document | None:
        """Request at most once per run, whatever the outcome."""
        key = (kind, symbol)
        stored = self._store.document(kind, symbol)
        if key in self._attempted or not self._due(stored and stored.fetched_at, max_age):
            return stored
        self._attempted.add(key)
        try:
            payload = request(symbol)
        except Exception:
            payload = None
        if payload is None or not usable(symbol, payload, stored):
            self._failed.add(key)
            if payload:
                self._rejected[key] = payload
            return stored
        fresh = Document(datetime.now(UTC), payload)
        self._store.save_document(kind, symbol, payload, fresh.fetched_at)
        if kind == "info" and not symbol.endswith("=X"):
            self._store.save_listing(symbol, payload, fresh.fetched_at)
            if stored and stored.payload.get("currency") != payload["currency"]:
                # Closes in the former currency or unit would be converted at the wrong rate.
                self._store.drop_closes(symbol)
                self._notes[f"{symbol}: listing currency or unit changed. Check earlier trades."] = None
        return fresh

    def _serve(self, label: str, key: tuple, symbol: str, fetched_at: datetime) -> None:
        self._served.setdefault(label, {})[symbol] = fetched_at
        if key in self._failed:
            self._stale.setdefault(label, {})[symbol] = fetched_at

    def _info(self, symbol: str, max_age: timedelta) -> Document | None:
        before = ("info", symbol) in self._attempted
        document = self._document("info", symbol, max_age, _request_info, _usable_info)
        if not before and ("info", symbol) in self._attempted:
            self._quotes_requested = True
        return document

    def quote(self, symbol: str) -> dict:
        """Current quote and metadata. An unusable first response is returned for diagnosis."""
        symbol = symbol.upper()
        document = self._info(symbol, self.policy.quotes_max_age)
        if document is None:
            return self._rejected.get(("info", symbol), {})
        self._serve("FX" if symbol.endswith("=X") else "quote", ("info", symbol), symbol, document.fetched_at)
        return document.payload

    def profile(self, symbol: str) -> dict:
        """Slow-changing metadata such as currency and country. Never use its price."""
        symbol = symbol.upper()
        document = self._info(symbol, self.policy.metadata_max_age)
        return self._rejected.get(("info", symbol), {}) if document is None else document.payload

    def quote_cutoff(self) -> datetime:
        """Now after any request. Otherwise when the stored quotes were collected.

        Reports built only from stored quotes therefore reproduce the same valuation.
        """
        times = [t for label in ("quote", "FX") for t in self._served.get(label, {}).values()]
        return datetime.now(UTC) if self._quotes_requested or not times else max(times)

    def _optional(self, kind: str, label: str, symbol: str, max_age: timedelta, request) -> dict | None:
        symbol = symbol.upper()
        document = self._document(kind, symbol, max_age, request, _keeps_sections)
        if document is None:
            return None
        self._serve(label, (kind, symbol), symbol, document.fetched_at)
        return document.payload

    def actions(self, symbol: str) -> dict | None:
        """Dividends and splits. None means unavailable, empty lists mean no events."""
        return self._optional("actions", "dividend and split", symbol, _ACTIONS_MAX_AGE, _request_actions)

    def fund(self, symbol: str) -> dict | None:
        return self._optional("fund", "fund metadata", symbol, self.policy.metadata_max_age, _request_fund)

    def closes(self, symbol: str, start: date, end: date, *, adjusted: bool = False) -> pd.Series:
        """Stored daily closes, extended or refreshed only where needed."""
        symbol = symbol.upper()
        key = (symbol, adjusted)
        series = self._store.close_series(symbol, adjusted)
        covered = series is not None and series.first_day <= start
        # Sessions that ended before the last request cannot change, apart from rescaling.
        settled = covered and end < series.fetched_at.date()
        tried = key in self._close_requests and self._close_requests[key] <= start
        if not settled and not tried and self._due(
            series.fetched_at if covered else None, self.policy.quotes_max_age
        ):
            self._close_requests[key] = start
            self._refresh_closes(symbol, adjusted, start)
            series = self._store.close_series(symbol, adjusted)
        if key in self._unusable_closes:
            raise MarketDataError(f"daily closes for {symbol} were rescaled and could not be reloaded")
        if series is not None and not settled:
            self._serve("daily price", ("closes", *key), symbol, series.fetched_at)
        return self._store.closes(symbol, adjusted, start, end)

    def _refresh_closes(self, symbol: str, adjusted: bool, start: date) -> None:
        key = (symbol, adjusted)
        failure = ("closes", *key)
        self._failed.discard(failure)
        series = self._store.close_series(symbol, adjusted)
        first_day = min(start, series.first_day) if series else start
        stored = self._store.closes(symbol, adjusted, first_day, date.max)
        rescaled = False

        def request(since: date) -> pd.Series:
            try:
                return _request_closes(symbol, since, adjusted)
            except Exception:
                return pd.Series(dtype=float)

        if series and first_day == series.first_day and not stored.empty:
            fresh = request(max(first_day, stored.index[-1].date() - _OVERLAP))
            if fresh.empty:
                self._failed.add(failure)
                return
            # The session in progress at the last request was provisional.
            final = stored[stored.index < pd.Timestamp(series.fetched_at.date())]
            both = pd.concat([final, fresh], axis=1, join="inner", keys=["stored", "fresh"]).dropna()
            if not both.empty and ((both["fresh"] / both["stored"] - 1).abs() < _SAME_CLOSE).all():
                self._store.save_closes(
                    symbol, adjusted, fresh, first_day=first_day,
                    fetched_at=datetime.now(UTC), replace=False,
                )
                return
            rescaled = not both.empty

        fresh = request(first_day)
        # A much shorter response is an incomplete download, not a correction.
        if fresh.empty or len(fresh) < 0.9 * len(stored):
            self._failed.add(failure)
            if rescaled:
                self._unusable_closes.add(key)
            return
        self._unusable_closes.discard(key)
        self._store.save_closes(
            symbol, adjusted, fresh, first_day=first_day, fetched_at=datetime.now(UTC), replace=True
        )

    def take_notes(self) -> list[str]:
        """Failed refreshes since the last call, for the section of the report that used them."""
        notes = list(self._notes)
        for label, symbols in self._stale.items():
            notes.append(
                f"{label[0].upper()}{label[1:]} refresh failed for {', '.join(symbols)}. "
                f"Using stored data from {min(symbols.values()):%Y-%m-%d %H:%M} UTC or later."
            )
        self._notes.clear()
        self._stale.clear()
        return notes

    def checked_at(self, label: str) -> datetime | None:
        """When the oldest data of this kind used in the report was fetched."""
        return min(self._served.get(label, {}).values(), default=None)


_session: ContextVar[MarketData | None] = ContextVar("market_session", default=None)


@contextmanager
def market_session(market: MarketData | None = None):
    """Share one source for a whole report, including when reports run concurrently."""
    token = _session.set(market or MarketData())
    try:
        yield
    finally:
        _session.reset(token)


def current_market() -> MarketData:
    return _session.get() or MarketData()
