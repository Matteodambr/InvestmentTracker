import argparse
import sys
from pathlib import Path

from investment_tracker.config import load_tax_config
from investment_tracker.discovery import find_portfolio_csv
from investment_tracker.dividends import fetch_dividend_totals
from investment_tracker.enrich import enrich_positions
from investment_tracker.history import build_portfolio_history
from investment_tracker.portfolio import load_positions_and_transactions
from investment_tracker.report import render_report
from investment_tracker.simulate import build_simulated_position, parse_simulation_spec


def main(argv: list[str] | None = None) -> None:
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
    args = parser.parse_args(argv)

    tax_config = load_tax_config()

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
    dividends_by_symbol_by_year: dict[str, dict[int, float]] = {}
    for position in enriched:
        total, by_year = fetch_dividend_totals(
            position.symbol, transactions_by_symbol.get(position.symbol, [])
        )
        position.dividends_received = total * position.eur_conversion_rate
        position.realized_capital_gain = realized_gain_by_symbol.get(position.symbol, 0.0)
        if by_year:
            dividends_by_symbol_by_year[position.symbol] = {
                year: amount * position.eur_conversion_rate for year, amount in by_year.items()
            }

    history_df = None
    asset_class_history_df = None
    if not args.no_pdf:
        real_transactions = {
            symbol: txns
            for symbol, txns in transactions_by_symbol.items()
            if not any(p.simulated for p in enriched if p.symbol == symbol)
        }
        asset_class_by_symbol = {p.symbol: p.asset_class for p in enriched if not p.simulated}
        try:
            history_df, asset_class_history_df = build_portfolio_history(
                real_transactions, asset_class_by_symbol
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
    )
