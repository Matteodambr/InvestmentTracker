import sys

import yfinance as yf

from investment_tracker.allocation import fund_weight
from investment_tracker.models import EnrichedPosition, Position
from investment_tracker.quotes import QuoteBook, positive_price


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


def enrich_positions(positions: list[Position], *, quotes: QuoteBook) -> list[EnrichedPosition]:
    enriched: list[EnrichedPosition] = []

    for position in positions:
        quote = quotes.value(position.symbol, position.listing_currency)
        info = quotes.info(position.symbol)
        target = positive_price(info.get("targetMeanPrice"))
        target_mean_price = None
        if target is not None and quote.eur_rate is not None:
            target_mean_price = positive_price(target * quote.eur_rate)

        quote_type = info.get("quoteType", "")
        asset_class = _ASSET_CLASS_LABELS.get(quote_type, quote_type or "Unknown")

        sector = info.get("sector") or "Unknown"
        sector_weightings = None
        country_weightings = None
        if quote_type in _FUND_QUOTE_TYPES and quote.price_eur is not None:
            ticker = yf.Ticker(position.symbol)
            sector_weightings = _fetch_fund_sector_weightings(ticker, position.symbol)
            sector = "Unknown"
            country_weightings = _fetch_fund_country_weightings(ticker, position.symbol, quotes)

        enriched.append(
            EnrichedPosition(
                position=position,
                current_price=quote.price_eur,
                sector=sector,
                industry=info.get("industry") or "Unknown",
                asset_class=asset_class,
                sector_weightings=sector_weightings,
                country_weightings=country_weightings,
                country=info.get("country") or "Unknown",
                currency=quote.currency or "Unknown",
                exchange=info.get("exchange") or None,
                isin=info.get("isin") or None,
                name=info.get("longName") or info.get("shortName"),
                eur_conversion_rate=quote.eur_rate,
                quote_at=quote.quote_at,
                fx_at=quote.fx_at,
                valuation_issues=quote.issues,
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

    if not isinstance(raw_weightings, dict):
        return {}
    return {
        _SECTOR_LABELS.get(key, key): weight
        for key, raw in raw_weightings.items()
        if (weight := fund_weight(raw)) is not None
    }


def _fetch_fund_country_weightings(
    ticker: yf.Ticker, symbol: str, quotes: QuoteBook
) -> dict[str, float]:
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

    if top_holdings is None:
        return {}
    weightings: dict[str, float] = {}
    for holding_symbol, row in top_holdings.iterrows():
        weight = fund_weight(row.get("Holding Percent"))
        if weight is None:
            continue
        country = quotes.info(holding_symbol).get("country")
        if not isinstance(country, str) or not country.strip():
            continue
        weightings[country] = weightings.get(country, 0.0) + weight
    return weightings
