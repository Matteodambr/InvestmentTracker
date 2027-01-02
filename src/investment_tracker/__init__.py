import argparse
import hashlib
import io
import sys
from datetime import UTC, datetime
from pathlib import Path

from investment_tracker.config import load_tax_config
from investment_tracker.discovery import find_portfolio_csv
from investment_tracker.dividends import fetch_dividend_estimates
from investment_tracker.enrich import enrich_positions
from investment_tracker.fx import FxError
from investment_tracker.history import build_portfolio_history
from investment_tracker.importer import parse_portfolio, parse_split_spec
from investment_tracker.json_report import snapshot, write_snapshot
from investment_tracker.portfolio import build_positions_and_transactions
from investment_tracker.quotes import QuoteBook
from investment_tracker.report import render_report
from investment_tracker.simulate import build_simulated_position, parse_simulation_spec
from investment_tracker.valuation import calculate_valuation


def main() -> None:
    parser = argparse.ArgumentParser(description="Show current positions and allocation from a Yahoo Finance portfolio export.")
    parser.add_argument(
        "--file",
        type=Path,
        default=None,
        help="Path to the portfolio CSV. If omitted, looks for a single CSV in ./data",
    )
    parser.add_argument(
        "--pdf",
        type=Path,
        default=Path("portfolio_report.pdf"),
        metavar="PATH",
        help="Path to save the PDF report to (default: portfolio_report.pdf). Requires Chrome/Chromium.",
    )
    parser.add_argument(
        "--no-pdf",
        action="store_true",
        help="Skip PDF export.",
    )
    parser.add_argument(
        "--simulate",
        action="append",
        default=[],
        metavar="SYMBOL:AMOUNT",
        help="Add a hypothetical purchase to the report without touching your real data, "
        "e.g. --simulate EUDF.DE:1500. Repeatable to simulate multiple buys at once.",
    )
    parser.add_argument(
        "--apply-split",
        action="append",
        default=[],
        metavar="SYMBOL:YYYYMMDD:RATIO",
        help="Adjust original trades before a split date by new shares per old share. "
        "Only for exports not already adjusted. Repeat for multiple splits.",
    )
    parser.add_argument(
        "--json", type=Path, metavar="PATH",
        help="Save a private JSON valuation. Combine with --no-pdf for headless use.",
    )
    args = parser.parse_args()
    try:
        _run(args)
    except (OSError, ValueError) as exc:
        sys.exit(f"Error: {exc}")


def _run(args: argparse.Namespace) -> None:
    csv_path = args.file or find_portfolio_csv()
    if not csv_path.is_file():
        raise FileNotFoundError(f"File not found: {csv_path}")
    if args.json and args.json.suffix.lower() != ".json":
        raise ValueError("Choose a .json file for --json.")
    outputs = [path.resolve() for path in (args.json, None if args.no_pdf else args.pdf) if path]
    if csv_path.resolve() in outputs or len(outputs) != len(set(outputs)):
        raise ValueError("Choose distinct paths for the CSV, PDF and JSON files.")

    tax_config = load_tax_config()
    splits = tuple(parse_split_spec(spec) for spec in args.apply_split)
    simulations = [parse_simulation_spec(spec) for spec in args.simulate]
    raw = csv_path.read_bytes()
    read_at = datetime.now(UTC)
    with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline="") as source:
        portfolio = parse_portfolio(source, splits=splits)
    if not portfolio.trades:
        raise ValueError("No transactions found in the portfolio file.")

    positions, transactions, realized = build_positions_and_transactions(portfolio.trades)
    warnings = []
    dividends = {}
    for symbol, trades in transactions.items():
        try:
            dividends[symbol] = fetch_dividend_estimates(
                symbol, trades, splits=splits, warnings=warnings
            )
        except FxError as exc:
            warnings.append(f"{symbol}: {exc}")
            dividends[symbol] = None

    latest_splits = {
        s.symbol: s.effective_date for s in sorted(splits, key=lambda s: s.effective_date)
    }
    quotes = QuoteBook(read_at, latest_splits=latest_splits)
    quotes.prefetch([p.symbol for p in positions] + [symbol for symbol, _ in simulations])
    quotes.as_of = datetime.now(UTC)
    for symbol, amount in simulations:
        positions.append(build_simulated_position(symbol, amount, quotes=quotes))
    enriched = enrich_positions(positions, quotes=quotes)
    report = calculate_valuation(
        as_of=quotes.as_of,
        positions=enriched,
        transactions=transactions,
        realized=realized,
        dividends=dividends,
        taxes=tax_config,
        unassigned_symbols=portfolio.unassigned_symbols,
        warnings=tuple(warnings),
    )
    if args.json:
        data = snapshot(
            report,
            checksum=hashlib.sha256(raw).hexdigest(),
            read_at=read_at,
            generated_at=datetime.now(UTC),
            last_trade=portfolio.trades[-1].trade_date.isoformat(),
            splits=splits,
        )
        destination = write_snapshot(args.json, data)
        print(f"Saved {report.status} JSON report to {destination}", file=sys.stderr)

    history_df = asset_class_history_df = None
    if not args.no_pdf and report.status != "failed":
        asset_classes = {p.symbol: p.asset_class for p in enriched if not p.simulated}
        try:
            history_df, asset_class_history_df = build_portfolio_history(transactions, asset_classes)
        except Exception as exc:
            print(f"Warning: could not build historical chart data: {exc}", file=sys.stderr)

    render_report(
        report,
        pdf_path=None if args.no_pdf or report.status == "failed" else args.pdf,
        history_df=history_df,
        asset_class_history_df=asset_class_history_df,
    )
    if report.status == "failed":
        sys.exit("Error: no open holding could be valued. No PDF was written.")
