import argparse
import sys
from pathlib import Path

from investment_tracker.config import load_tax_config
from investment_tracker.discovery import find_portfolio_csv
from investment_tracker.dividends import fetch_dividend_estimates
from investment_tracker.enrich import enrich_positions
from investment_tracker.fx import FxError
from investment_tracker.history import build_portfolio_history
from investment_tracker.importer import parse_split_spec
from investment_tracker.portfolio import load_positions_and_transactions
from investment_tracker.report import render_report
from investment_tracker.simulate import build_simulated_position, parse_simulation_spec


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
    args = parser.parse_args()

    tax_config = load_tax_config()

    try:
        csv_path = args.file if args.file else find_portfolio_csv()
        if not csv_path.is_file():
            raise FileNotFoundError(f"File not found: {csv_path}")
        splits = tuple(parse_split_spec(spec) for spec in args.apply_split)
        positions, transactions_by_symbol, realized_gain_by_symbol = load_positions_and_transactions(
            csv_path, splits=splits
        )
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

    if not transactions_by_symbol:
        print("No transactions found in the portfolio file.", file=sys.stderr)
        sys.exit(1)

    for spec in args.simulate:
        try:
            symbol, amount = parse_simulation_spec(spec)
            positions.append(build_simulated_position(symbol, amount))
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)

    dividends_by_symbol_by_year: dict[str, dict[int, float] | None] = {}
    for symbol, trades in transactions_by_symbol.items():
        try:
            estimates = fetch_dividend_estimates(symbol, trades, splits=splits)
        except FxError as exc:
            print(f"Warning: {exc}", file=sys.stderr)
            estimates = None
        except ValueError as exc:
            sys.exit(f"Error: {exc}")
        if estimates is None:
            print(f"Warning: dividend estimate unavailable for {symbol}.", file=sys.stderr)
        dividends_by_symbol_by_year[symbol] = estimates

    try:
        enriched = enrich_positions(positions)
    except ValueError as exc:
        sys.exit(f"Error: {exc}")
    for position in enriched:
        if not position.simulated:
            by_year = dividends_by_symbol_by_year[position.symbol]
            position.dividends_received = sum(by_year.values()) if by_year is not None else None
            position.realized_capital_gain = realized_gain_by_symbol[position.symbol]

    history_df = None
    asset_class_history_df = None
    if not args.no_pdf:
        asset_class_by_symbol = {p.symbol: p.asset_class for p in enriched if not p.simulated}
        try:
            history_df, asset_class_history_df = build_portfolio_history(
                transactions_by_symbol, asset_class_by_symbol
            )
        except Exception as exc:
            print(f"Warning: could not build historical chart data: {exc}", file=sys.stderr)

    render_report(
        enriched,
        tax_config=tax_config,
        pdf_path=None if args.no_pdf else args.pdf,
        history_df=history_df,
        asset_class_history_df=asset_class_history_df,
        dividends_by_symbol_by_year=dividends_by_symbol_by_year,
        realized_gain_by_symbol=realized_gain_by_symbol,
    )
