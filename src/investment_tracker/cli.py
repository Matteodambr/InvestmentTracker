import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from investment_tracker.charges import load_rates
from investment_tracker.config import load_refresh_config, load_saved_splits, load_tax_config
from investment_tracker.discovery import find_portfolio_csv
from investment_tracker.engine import build_report
from investment_tracker.importer import parse_split_spec
from investment_tracker.intake import last_valid_export, receive_export
from investment_tracker.json_report import record_valuation, snapshot, write_snapshot
from investment_tracker.market import MarketData
from investment_tracker.report import render_report
from investment_tracker.simulate import parse_simulation_spec
from investment_tracker.store import Store, default_home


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
    parser.add_argument(
        "--portfolio-alias", default="default", metavar="NAME",
        help="Local report identifier. Defaults to 'default'.",
    )
    parser.add_argument(
        "--no-history", action="store_true",
        help="Skip daily history and benchmark requests for a shorter JSON or PDF report.",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--refresh", action="store_const", dest="refresh_mode", const="refresh",
        help="Request current market data now, whatever the age of the stored copy.",
    )
    source.add_argument(
        "--offline", action="store_const", dest="refresh_mode", const="offline",
        help="Use stored market data only, valued at the time it was collected.",
    )
    args = parser.parse_args()
    try:
        _run(args)
    except (OSError, ValueError) as exc:
        sys.exit(f"Error: {exc}")
    except sqlite3.Error as exc:
        sys.exit(f"Error: cannot use the local store in {default_home()} ({exc}).")


def _run(args: argparse.Namespace) -> None:
    refresh = load_refresh_config(mode=args.refresh_mode)
    alias = args.portfolio_alias.strip()
    with closing(Store(default_home())) as store:
        _report(args, store, MarketData(store, refresh), alias)


def _find_input(args: argparse.Namespace, store: Store, alias: str) -> Path:
    try:
        path = args.file or find_portfolio_csv()
        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"{exc}{last_valid_export(store, alias)}") from None
    return path


def _report(args: argparse.Namespace, store: Store, market: MarketData, alias: str) -> None:
    csv_path = _find_input(args, store, alias)
    if args.json and args.json.suffix.lower() != ".json":
        raise ValueError("Choose a .json file for --json.")
    if not args.no_pdf and args.pdf.suffix.lower() != ".pdf":
        raise ValueError("Choose a .pdf file for --pdf.")
    outputs = [path.resolve() for path in (args.json, None if args.no_pdf else args.pdf) if path]
    if csv_path.resolve() in outputs or len(outputs) != len(set(outputs)):
        raise ValueError("Choose distinct paths for the CSV, PDF and JSON files.")

    specs = (*load_saved_splits(default_home(), alias), *args.apply_split)
    splits = tuple(dict.fromkeys(parse_split_spec(spec) for spec in specs))
    export = receive_export(csv_path, store, alias=alias, splits=splits)
    report = build_report(
        export.raw,
        taxes=load_tax_config(),
        alias=alias,
        splits=splits,
        simulations=tuple(parse_simulation_spec(spec) for spec in args.simulate),
        include_history=not args.no_history and (bool(args.json) or not args.no_pdf),
        market=market,
        received_at=export.first_received_at,
        fund_rates=load_rates(default_home()),
    )
    data = snapshot(report)
    record_valuation(store, data)
    if args.json:
        destination = write_snapshot(args.json, data)
        print(f"Saved {report.status} JSON report to {destination}", file=sys.stderr)

    render_report(report, pdf_path=None if args.no_pdf or report.status == "failed" else args.pdf)
    if report.status == "failed":
        sys.exit("Error: no open holding could be valued. No PDF was written.")
