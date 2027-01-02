"""Versioned private export of the shared report. No market data or rendering calls."""

import json
from dataclasses import asdict
from datetime import date, datetime
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd

from investment_tracker.charges import ChargeSummary
from investment_tracker.engine import History, PortfolioReport, REPORT_ZONE
from investment_tracker.history import BENCHMARK_TICKERS
from investment_tracker.store import Store

FORMAT = "investment-tracker"
SCHEMA_VERSION = "1.1"
_READABLE_VERSIONS = {"0.1", "1.0", SCHEMA_VERSION}
CALCULATION_VERSION = "1.2"


def _trade_day(day: str) -> str:
    return date.fromisoformat(day).isoformat()


def _number(value: float) -> float | None:
    return None if pd.isna(value) else float(value)


def _daily_records(history: History) -> list[dict] | None:
    if history.daily is None:
        return None
    rows = []
    for day, amounts, weights in zip(
        history.daily.itertuples(), history.data.asset_values.to_dict("records"),
        history.asset_weights.to_dict("records"), strict=True,
    ):
        rows.append({
            "date": day.Index.date().isoformat(),
            "holdings_eur": day.portfolio_value,
            "net_purchases_eur": day.net_purchases,
            "cumulative_net_purchases_eur": day.invested_capital,
            "asset_class_eur": amounts,
            "asset_class_weight_pct": {key: _number(v) for key, v in weights.items()},
            "matched_benchmark_eur": {
                key: _number(getattr(day, f"benchmark_{key}")) for key in BENCHMARK_TICKERS
            },
        })
    return rows


def _charges(summary: ChargeSummary) -> dict:
    data = asdict(summary)
    for fund in data["funds"]:
        if fund["rate"]:
            fund["rate"] = {
                key: value.isoformat() if isinstance(value, date) else value
                for key, value in fund["rate"].items()
            }
    return data


def snapshot(result: PortfolioReport) -> dict:
    report = result.valuation
    period = result.period
    performance = result.performance
    trades = sorted(
        ((symbol, trade) for symbol, group in result.transactions.items() for trade in group),
        key=lambda item: item[1].trade_date,
    )
    totals = {
        key: round(value, 2) if value is not None else None
        for key, value in asdict(report.totals).items()
    }
    unavailable = [name for name, value in totals.items() if value is None]
    if report.totals.market_value is None:
        unavailable.extend(["weights", "allocations"])
    if result.history.status == "unavailable":
        unavailable.append("history")
    if result.history.daily is not None:
        unavailable.extend(
            f"matched_benchmark_eur.{key}" for key in BENCHMARK_TICKERS
            if result.history.daily[f"benchmark_{key}"].isna().all()
        )
    return {
        "format": FORMAT,
        "schema_version": SCHEMA_VERSION,
        "calculation_version": CALCULATION_VERSION,
        "portfolio_alias": result.alias,
        "report_timezone": REPORT_ZONE.key,
        "tracker_version": version("investment-tracker"),
        "base_currency": "EUR",
        "input_sha256": result.checksum,
        "input_read_at": result.read_at.isoformat(),
        "exported_at": None,  # Yahoo quote times and filesystem modification time are not export times.
        "last_trade_date": _trade_day(trades[-1][1].trade_date),
        "valuation_at": report.as_of.isoformat(),
        "generated_at": result.generated_at.isoformat(),
        "data_freshness": {
            key: value.isoformat() if isinstance(value, datetime) else value
            for key, value in asdict(result.freshness).items()
        },
        "simulated": report.simulated,
        "applied_splits": [
            {"symbol": s.symbol, "effective_date": s.effective_date.isoformat(), "ratio": str(s.ratio),
             "detected": s in result.detected_splits}
            for s in result.splits
        ],
        "tax_assumptions": asdict(report.taxes),
        "quality": {
            "status": result.status,
            "valuation_status": report.status,
            "issues": result.issues,
            "unavailable_metrics": unavailable,
            "unassigned_symbols": report.unassigned_symbols,
            "baseline_eligible": result.baseline_eligible,
        },
        "totals_eur": totals,
        "unrealized_pct": report.totals.unrealized_pct,
        "unrealized_net_pct": report.totals.unrealized_net_pct,
        "holdings": [
            {
                "symbol": p.symbol,
                "instrument_id": p.isin or f"yahoo:{p.symbol}",
                "isin": p.isin,
                "exchange": p.exchange,
                "name": p.name,
                "asset_class": p.asset_class,
                "sector": p.sector,
                "country": p.country,
                "avg_cost_eur": p.position.avg_cost_basis,
                "target_eur": p.target_mean_price,
                "target_change_pct": p.target_change_pct,
                "unrealized_pct": p.gain_loss_pct,
                "estimated_dividends_eur": p.dividends_received,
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
        "allocations": None if result.allocations is None else {
            key: [asdict(row) for row in rows] for key, rows in result.allocations.items()
        },
        "transactions": [
            {
                "symbol": symbol, "trade_date": _trade_day(trade.trade_date),
                "type": trade.txn_type, "quantity": trade.quantity,
                "price_eur": trade.price_eur, "commission_eur": trade.commission_eur,
                "fx_issue": trade.fx_issue,
                "cost_eur": trade.cost_eur, "realized_gain_eur": trade.realized_gain_eur,
            }
            for symbol, trade in trades
        ],
        "period": None if period is None else {
            **asdict(period),
            "method": "holdings_change_less_net_purchases_plus_estimated_income",
            "time_weighted_return_pct": performance.ranges[-1].return_pct,
            # The export has no cash balances, deposits or withdrawals.
            "money_weighted_return_pct": None,
        },
        "history": {
            "status": result.history.status,
            "issues": result.history.issues,
            "basis": "real_trades_only",
            "end_value_source": "valuation_quotes",
            "benchmarks": {
                key: {"name": name, "listing": ticker}
                for key, (name, ticker) in BENCHMARK_TICKERS.items()
            },
            "daily": _daily_records(result.history),
        },
        "performance": None if performance is None else {
            "method": "time_weighted_daily_purchases_at_start_sales_and_income_at_end",
            "boundary": "holdings_only",
            "benchmark_basis": "adjusted_close_total_return_eur",
            "ranges": [asdict(row) for row in performance.ranges],
            "monthly": [asdict(row) for row in performance.monthly],
            "yearly": [asdict(row) for row in performance.yearly],
            "contributions": {
                key: [asdict(row) for row in rows] for key, rows in performance.contributions.items()
            },
        },
        "fund_charges": _charges(result.charges),
        "realized_gain_eur_by_symbol": report.realized_by_symbol,
        "estimated_dividends_eur_by_symbol_and_year": report.dividends_by_year,
    }


def _previous_report(path: Path, alias: str) -> dict | None:
    if not path.exists():
        return None
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
        if (
            previous["format"] == FORMAT
            and previous["schema_version"] in _READABLE_VERSIONS
            and previous.get("portfolio_alias", "default") == alias
            and isinstance(previous["quality"]["baseline_eligible"], bool)
            and isinstance(previous["simulated"], bool)
            and isinstance(previous.get("history", {}), dict)
        ):
            return previous
    except (ValueError, KeyError, TypeError):
        pass
    raise ValueError("Choose a new JSON path. The existing report must match the schema and alias.")


def _needs_separate_file(previous: dict | None, data: dict) -> bool:
    if previous is None:
        return False
    if data["simulated"] and not previous["simulated"]:
        return True
    if previous["quality"]["baseline_eligible"] and not data["quality"]["baseline_eligible"]:
        return True
    if data["quality"]["status"] == "failed" and previous["quality"].get("status") != "failed":
        return True
    return bool(previous.get("history", {}).get("daily")) and data["history"]["daily"] is None


def record_valuation(store: Store, data: dict) -> None:
    """Keep the best valuation of each day. Simulations and incomplete values stay out."""
    if data["simulated"] or data["quality"]["valuation_status"] != "complete":
        return
    alias = data["portfolio_alias"]
    day = datetime.fromisoformat(data["valuation_at"]).astimezone(REPORT_ZONE).date()
    if not _needs_separate_file(store.valuation(alias, day), data):
        store.save_valuation(alias, day, data)


def write_snapshot(path: Path, data: dict) -> Path:
    """Replace only after successful serialization. Temporary files are owner-only."""
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)
    alias = data["portfolio_alias"]
    if _needs_separate_file(_previous_report(path, alias), data):
        label = "simulation" if data["simulated"] else data["quality"]["status"]
        if label == "complete":
            label = "valuation"
        path = path.with_suffix(f".{label}.json")
        if _needs_separate_file(_previous_report(path, alias), data):
            raise ValueError(f"Preserved the previous report. Choose a new path for {label} output.")
    with NamedTemporaryFile(dir=path.parent, delete_on_close=False, mode="w", encoding="utf-8") as tmp:
        tmp.write(payload + "\n")
        tmp.close()
        Path(tmp.name).replace(path)
    return path
