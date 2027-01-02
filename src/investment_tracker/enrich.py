import sys

from investment_tracker.allocation import fund_weight
from investment_tracker.market import current_market, positive_price
from investment_tracker.models import EnrichedPosition, Position
from investment_tracker.quotes import QuoteBook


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


def asset_class(info: dict) -> str:
    quote_type = info.get("quoteType", "")
    return _ASSET_CLASS_LABELS.get(quote_type, quote_type or "Unknown")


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

        sector = info.get("sector") or "Unknown"
        sector_weightings = None
        country_weightings = None
        if quote_type in _FUND_QUOTE_TYPES and quote.price_eur is not None:
            fund = current_market().fund(position.symbol)
            if fund is None:
                print(f"Warning: could not fetch fund breakdown for {position.symbol}", file=sys.stderr)
                fund = {"sector_weightings": {}, "top_holdings": []}
            sector_weightings = _sector_weightings(fund["sector_weightings"])
            sector = "Unknown"
            country_weightings = _country_weightings(fund["top_holdings"])

        enriched.append(
            EnrichedPosition(
                position=position,
                current_price=quote.price_eur,
                sector=sector,
                industry=info.get("industry") or "Unknown",
                asset_class=asset_class(info),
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


def _sector_weightings(raw_weightings: dict[str, object]) -> dict[str, float]:
    return {
        _SECTOR_LABELS.get(key, key): weight
        for key, raw in raw_weightings.items()
        if (weight := fund_weight(raw)) is not None
    }


def _country_weightings(top_holdings: list[list]) -> dict[str, float]:
    """Approximate a fund's geographic exposure from its top holdings.

    yfinance only exposes the ~10 largest constituents, not the full holdings
    list, so most of a broad index fund's weight (the long tail of smaller
    holdings) is left as "Unknown" rather than guessed at.
    """
    weightings: dict[str, float] = {}
    for symbol, raw in top_holdings:
        weight = fund_weight(raw)
        if weight is None:
            continue
        profile = current_market().profile(symbol)
        country = profile.get("country")
        if str(profile.get("symbol", symbol)).upper() != symbol.upper():
            continue
        if not isinstance(country, str) or not country.strip():
            continue
        weightings[country] = weightings.get(country, 0.0) + weight
    return weightings
