"""Private, provisional snapshot export for the CLI."""

import json
from dataclasses import asdict
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile

from investment_tracker.importer import Split
from investment_tracker.valuation import Valuation


def snapshot(
    report: Valuation, *, checksum: str, read_at: datetime, generated_at: datetime,
    last_trade: str, splits: tuple[Split, ...],
) -> dict:
    totals = {
        key: round(value, 2) if value is not None else None
        for key, value in asdict(report.totals).items()
    }
    unavailable = [name for name, value in totals.items() if value is None]
    if report.totals.market_value is None:
        unavailable.extend(["weights", "allocations"])
    return {
        "format": "investment-tracker",
        "schema_version": "0.1",
        "tracker_version": version("investment-tracker"),
        "base_currency": "EUR",
        "input_sha256": checksum,
        "input_read_at": read_at.isoformat(),
        "exported_at": None,  # Yahoo quote times and filesystem modification time are not export times.
        "last_trade_date": last_trade,
        "valuation_at": report.as_of.isoformat(),
        "generated_at": generated_at.isoformat(),
        "simulated": report.simulated,
        "applied_splits": [
            {"symbol": s.symbol, "effective_date": s.effective_date.isoformat(), "ratio": str(s.ratio)}
            for s in splits
        ],
        "tax_assumptions": asdict(report.taxes),
        "quality": {
            "status": report.status,
            "issues": report.issues,
            "unavailable_metrics": unavailable,
            "unassigned_symbols": report.unassigned_symbols,
            "baseline_eligible": report.status == "complete" and not report.simulated,
        },
        "totals_eur": totals,
        "holdings": [
            {
                "symbol": p.symbol,
                "simulated": p.simulated,
                "quantity": p.quantity,
                "listing_currency": p.currency,
                "quote_at": p.quote_at.isoformat() if p.quote_at else None,
                "fx_at": p.fx_at.isoformat() if p.fx_at else None,
                "eur_per_quote_unit": p.eur_conversion_rate,
                "price_eur": p.current_price,
                "cost_basis_eur": p.cost_basis_total,
                "market_value_eur": p.market_value,
                "unrealized_gain_eur": p.gain_loss,
                "weight_pct": p.weight_pct(report.totals.market_value),
                "valuation_issues": p.valuation_issues,
            }
            for p in report.positions
        ],
        "realized_gain_eur_by_symbol": report.realized_by_symbol,
        "estimated_dividends_eur_by_symbol_and_year": report.dividends_by_year,
    }


def _contains_baseline(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
        if previous["format"] == "investment-tracker" and previous["schema_version"] == "0.1":
            return previous["quality"]["baseline_eligible"] is not False
    except (ValueError, KeyError, TypeError):
        pass
    raise ValueError("Choose a new JSON path. The destination is not a compatible tracker report.")


def write_snapshot(path: Path, data: dict) -> Path:
    """Replace only after successful serialization. Temporary files are owner-only."""
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)
    if _contains_baseline(path) and not data["quality"]["baseline_eligible"]:
        label = "simulation" if data["simulated"] else data["quality"]["status"]
        path = path.with_suffix(f".{label}.json")
        if _contains_baseline(path):
            raise ValueError(f"Preserved the previous report. Choose a new path for {label} output.")
    with NamedTemporaryFile(dir=path.parent, delete_on_close=False, mode="w", encoding="utf-8") as tmp:
        tmp.write(payload + "\n")
        tmp.close()
        Path(tmp.name).replace(path)
    return path
