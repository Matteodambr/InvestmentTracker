import sys

import yfinance as yf

from investment_tracker.models import EnrichedPosition, Position

_eur_rate_cache: dict[str, float] = {}
_holding_country_cache: dict[str, str | None] = {}


def _eur_conversion_rate(currency: str) -> float:
    """Rate to multiply a price in `currency` by to get EUR."""
    if currency == "EUR":
        return 1.0
    if currency in _eur_rate_cache:
        return _eur_rate_cache[currency]

    rate = 1.0
    try:
        fx = yf.Ticker(f"EUR{currency}=X")
        info = fx.info
        quote = info.get("currentPrice") or info.get("regularMarketPrice")
        if quote:
            rate = 1.0 / quote
        else:
            print(f"Warning: no EUR/{currency} rate available; treating as 1:1", file=sys.stderr)
    except Exception as exc:
        print(f"Warning: could not fetch EUR/{currency} rate: {exc}; treating as 1:1", file=sys.stderr)

    _eur_rate_cache[currency] = rate
    return rate

_ASSET_CLASS_LABELS = {
    "EQUITY": "Equity",
    "ETF": "ETF",
    "MUTUALFUND": "Mutual Fund",
    "CRYPTOCURRENCY": "Crypto",
    "INDEX": "Index",
    "CURRENCY": "Currency",
}

_FUND_QUOTE_TYPES = {"ETF", "MUTUALFUND"}

# yfinance's fund sector_weightings uses snake_case keys; map to the same
# labels used for individual-equity `sector` values for consistent grouping.
_SECTOR_LABELS = {
    "realestate": "Real Estate",
    "consumer_cyclical": "Consumer Cyclical",
    "basic_materials": "Basic Materials",
    "consumer_defensive": "Consumer Defensive",
    "technology": "Technology",
    "communication_services": "Communication Services",
    "financial_services": "Financial Services",
    "utilities": "Utilities",
    "industrials": "Industrials",
    "energy": "Energy",
    "healthcare": "Healthcare",
}

_NON_EQUITY_SECTOR_LABEL = "Fixed Income / Other"


def enrich_positions(positions: list[Position]) -> list[EnrichedPosition]:
    enriched: list[EnrichedPosition] = []

    for position in positions:
        ticker = yf.Ticker(position.symbol)
        try:
            info = ticker.info
        except Exception as exc:
            print(f"Warning: could not fetch data for {position.symbol}: {exc}", file=sys.stderr)
            info = {}

        current_price = (
            info.get("postMarketPrice")
            or info.get("preMarketPrice")
            or info.get("currentPrice")
            or info.get("regularMarketPrice")
            or info.get("navPrice")
        )
        if current_price is None:
            print(f"Warning: no current price available for {position.symbol}", file=sys.stderr)

        currency = info.get("currency") or "EUR"
        eur_rate = _eur_conversion_rate(currency)
        if eur_rate != 1.0 and current_price is not None:
            current_price *= eur_rate

        target_mean_price = info.get("targetMeanPrice")
        if target_mean_price is not None:
            target_mean_price *= eur_rate

        quote_type = info.get("quoteType", "")
        asset_class = _ASSET_CLASS_LABELS.get(quote_type, quote_type or "Unknown")

        sector = info.get("sector") or "Unknown"
        sector_weightings = None
        country_weightings = None
        if quote_type in _FUND_QUOTE_TYPES:
            sector_weightings = _fetch_fund_sector_weightings(ticker, position.symbol)
            sector = "Diversified Fund"
            country_weightings = _fetch_fund_country_weightings(ticker, position.symbol)

        enriched.append(
            EnrichedPosition(
                position=position,
                current_price=current_price,
                sector=sector,
                industry=info.get("industry") or "Unknown",
                asset_class=asset_class,
                sector_weightings=sector_weightings,
                country_weightings=country_weightings,
                country=info.get("country") or "Unknown",
                currency=currency,
                name=info.get("longName") or info.get("shortName"),
                eur_conversion_rate=eur_rate,
                target_mean_price=target_mean_price,
            )
        )

    return enriched


def _fetch_fund_sector_weightings(ticker: yf.Ticker, symbol: str) -> dict[str, float]:
    try:
        raw_weightings = ticker.funds_data.sector_weightings
    except Exception as exc:
        print(f"Warning: could not fetch sector breakdown for {symbol}: {exc}", file=sys.stderr)
        return {}

    weightings = {
        _SECTOR_LABELS.get(key, key): weight
        for key, weight in raw_weightings.items()
        if weight
    }

    equity_weight = sum(weightings.values())
    if equity_weight < 1.0:
        weightings[_NON_EQUITY_SECTOR_LABEL] = weightings.get(_NON_EQUITY_SECTOR_LABEL, 0.0) + (
            1.0 - equity_weight
        )

    return weightings


def _holding_country(symbol: str) -> str | None:
    """Country of a single stock, looked up once per symbol and cached.

    The same large-cap names (AAPL, MSFT, NVDA, ...) recur across many funds'
    top holdings, so caching avoids redundant network calls.
    """
    if symbol in _holding_country_cache:
        return _holding_country_cache[symbol]

    country = None
    try:
        country = yf.Ticker(symbol).info.get("country")
    except Exception as exc:
        print(f"Warning: could not fetch country for holding {symbol}: {exc}", file=sys.stderr)

    _holding_country_cache[symbol] = country
    return country


def _fetch_fund_country_weightings(ticker: yf.Ticker, symbol: str) -> dict[str, float]:
    """Approximate a fund's geographic exposure from its top holdings.

    yfinance only exposes the ~10 largest constituents, not the full holdings
    list, so most of a broad index fund's weight (the long tail of smaller
    holdings) is left as "Unknown" rather than guessed at.
    """
    try:
        top_holdings = ticker.funds_data.top_holdings
    except Exception as exc:
        print(f"Warning: could not fetch top holdings for {symbol}: {exc}", file=sys.stderr)
        return {}

    weightings: dict[str, float] = {}
    for holding_symbol, row in top_holdings.iterrows():
        weight = row.get("Holding Percent")
        if not weight:
            continue
        country = _holding_country(holding_symbol) or "Unknown"
        weightings[country] = weightings.get(country, 0.0) + weight

    known_weight = sum(weightings.values())
    if known_weight < 1.0:
        weightings["Unknown"] = weightings.get("Unknown", 0.0) + (1.0 - known_weight)

    return weightings
