"""Portfolio allocations from a single EUR valuation."""

from collections import defaultdict
from dataclasses import dataclass
from math import fsum, isfinite

from investment_tracker.models import EnrichedPosition


@dataclass(frozen=True)
class AllocationRow:
    category: str
    market_value_eur: float
    weight_pct: float


def fund_weight(value: object) -> float | None:
    """Accept only usable fractions of a fund's total assets."""
    if isinstance(value, bool):
        return None
    try:
        weight = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return weight if 0 < weight <= 1 else None


def _category(label: str) -> str:
    return label.strip() if isinstance(label, str) and label.strip() else "Unknown"


def _breakdown(position: EnrichedPosition, dimension: str) -> dict[str, float]:
    weights = getattr(position, f"{dimension}_weightings")
    if weights is None and position.asset_class not in {"ETF", "Mutual Fund"}:
        return {_category(getattr(position, dimension)): 1.0}

    # A fund's domicile and wrapper do not identify its underlying assets.
    shares = defaultdict(float)
    for label, raw in (weights or {}).items():
        weight = fund_weight(raw)
        if weight is not None:
            shares[_category(label)] += weight
    covered = fsum(shares.values())
    if covered > 1:
        # Contradictory weights cannot be assigned reliably to any category.
        return {"Unknown": 1.0}
    if covered < 1:
        shares["Unknown"] += 1 - covered
    return shares


def build_allocations(
    positions: list[EnrichedPosition], total_value: float | None,
) -> dict[str, list[AllocationRow]] | None:
    """Return no weights when the portfolio denominator is unavailable."""
    if total_value is None or not isfinite(total_value):
        return None
    if not positions:
        return {}
    if total_value <= 0:
        return None

    grouped = {
        key: defaultdict(float) for key in ("sector", "asset_class", "country", "currency")
    }
    for position in positions:
        value = position.market_value
        if value is None:
            return None
        grouped["asset_class"][_category(position.asset_class)] += value
        grouped["currency"][_category(position.currency)] += value
        for dimension in ("sector", "country"):
            for label, fraction in _breakdown(position, dimension).items():
                grouped[dimension][label] += value * fraction

    return {
        key: [
            AllocationRow(label, amount, amount / total_value * 100)
            for label, amount in sorted(values.items(), key=lambda item: (-item[1], item[0]))
        ]
        for key, values in grouped.items()
    }
