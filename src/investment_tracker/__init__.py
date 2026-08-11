import argparse
import sys
from pathlib import Path

from investment_tracker.discovery import find_portfolio_csv
from investment_tracker.dividends import fetch_dividends_received
from investment_tracker.enrich import enrich_positions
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
    args = parser.parse_args()

    try:
        csv_path = args.file if args.file else find_portfolio_csv()
        if not csv_path.is_file():
            raise FileNotFoundError(f"File not found: {csv_path}")
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

    positions, transactions_by_symbol, realized_gain_by_symbol = load_positions_and_transactions(
        csv_path
    )
    if not positions:
        print("No open positions found in the portfolio file.", file=sys.stderr)
        sys.exit(1)

    for spec in args.simulate:
        try:
            symbol, amount = parse_simulation_spec(spec)
            positions.append(build_simulated_position(symbol, amount))
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)

    enriched = enrich_positions(positions)
    for position in enriched:
        position.dividends_received = (
            fetch_dividends_received(
                position.symbol, transactions_by_symbol.get(position.symbol, [])
            )
            * position.eur_conversion_rate
        )
        position.realized_capital_gain = realized_gain_by_symbol.get(position.symbol, 0.0)

    render_report(enriched, pdf_path=None if args.no_pdf else args.pdf)
