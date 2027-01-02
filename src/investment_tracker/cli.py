import argparse
import sys
from pathlib import Path

from investment_tracker.config import load_tax_config
from investment_tracker.discovery import find_portfolio_csv
from investment_tracker.engine import build_report
from investment_tracker.importer import parse_split_spec
from investment_tracker.json_report import snapshot, write_snapshot
from investment_tracker.report import render_report
from investment_tracker.simulate import parse_simulation_spec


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
    if not args.no_pdf and args.pdf.suffix.lower() != ".pdf":
        raise ValueError("Choose a .pdf file for --pdf.")
    outputs = [path.resolve() for path in (args.json, None if args.no_pdf else args.pdf) if path]
    if csv_path.resolve() in outputs or len(outputs) != len(set(outputs)):
        raise ValueError("Choose distinct paths for the CSV, PDF and JSON files.")

    report = build_report(
        csv_path.read_bytes(),
        taxes=load_tax_config(),
        alias=args.portfolio_alias,
        splits=tuple(parse_split_spec(spec) for spec in args.apply_split),
        simulations=tuple(parse_simulation_spec(spec) for spec in args.simulate),
        include_history=not args.no_history and (bool(args.json) or not args.no_pdf),
    )
    if args.json:
        destination = write_snapshot(args.json, snapshot(report))
        print(f"Saved {report.status} JSON report to {destination}", file=sys.stderr)

    render_report(report, pdf_path=None if args.no_pdf or report.status == "failed" else args.pdf)
    if report.status == "failed":
        sys.exit("Error: no open holding could be valued. No PDF was written.")
