import argparse
import hashlib
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from investment_tracker.charges import load_rates
from investment_tracker.config import (
    load_refresh_config, load_saved_splits, load_tax_config, load_update_check,
)
from investment_tracker.discovery import DEFAULT_DATA_DIR, find_portfolio_csv
from investment_tracker.engine import PortfolioReport, build_report
from investment_tracker.importer import parse_split_spec
from investment_tracker.intake import last_valid_export, receive_export
from investment_tracker.json_report import record_valuation, snapshot, write_snapshot
from investment_tracker.market import MarketData
from investment_tracker.report import render_report
from investment_tracker.simulate import parse_simulation_spec
from investment_tracker.store import Store, default_home


def main() -> None:
    parser = argparse.ArgumentParser(description="Open a dashboard for a Yahoo Finance portfolio export. "
        "Use --pdf, --terminal or --json for a report instead.")
    parser.add_argument(
        "--file",
        type=Path,
        default=None,
        help="Path to the portfolio CSV. If omitted, uses the latest one added to the dashboard or ./data",
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--pdf",
        type=Path,
        nargs="?",
        const=Path("portfolio_report.pdf"),
        metavar="PATH",
        help="Save a PDF report (portfolio_report.pdf unless a path is given). Requires Chrome/Chromium.",
    )
    output.add_argument(
        "--terminal", "--no-pdf",
        action="store_true",
        help="Print the report in the terminal only.",
    )
    parser.add_argument(
        "--simulate",
        action="append",
        default=[],
        metavar="SYMBOL:AMOUNT",
        help="Add a hypothetical purchase to the report without touching your real data, "
        "e.g. --simulate AAPL:500. Repeatable to simulate multiple buys at once.",
    )
    parser.add_argument(
        "--apply-split",
        action="append",
        default=[],
        metavar="SYMBOL:YYYYMMDD:RATIO",
        help="Settle a split that could not be detected: new shares per old share, "
        "or 1 to leave trades unchanged. Repeat for multiple splits.",
    )
    parser.add_argument(
        "--json", type=Path, metavar="PATH",
        help="Save a private JSON valuation and print the report.",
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
    # The dashboard is the default. The option stays so that earlier commands keep working.
    parser.add_argument("--dashboard", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, help="Local dashboard port. Defaults to the first free one from 8050.")
    parser.add_argument(
        "--no-browser", action="store_true", help="Start the dashboard without opening a browser."
    )
    args = parser.parse_args()
    report_only = bool(args.pdf or args.terminal or args.json)
    if args.dashboard and report_only:
        parser.error("--dashboard cannot be combined with --pdf, --terminal or --json")
    args.dashboard = not report_only
    try:
        _run(args)
    except (OSError, ValueError) as exc:
        sys.exit(f"Error: {exc}")
    except sqlite3.Error as exc:
        sys.exit(f"Error: cannot use the local store in {default_home()} ({exc}).")


def _run(args: argparse.Namespace) -> None:
    refresh = load_refresh_config(mode=args.refresh_mode)
    alias = args.portfolio_alias.strip()
    if args.dashboard:
        _dashboard(args, alias)
        return
    with closing(Store(default_home())) as store:
        _report(args, store, MarketData(store, refresh), alias)


def _find_input(args: argparse.Namespace, store: Store, alias: str) -> Path:
    try:
        path = args.file or _newer_upload(store, alias) or find_portfolio_csv()
        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")
    except FileNotFoundError as exc:
        raise type(exc)(f"{exc}{last_valid_export(store, alias)}") from None
    return path


def _newer_upload(store: Store, alias: str) -> Path | None:
    """The CSV added on the dashboard, unless a file was put in the data folder after it."""
    upload = store.last_upload(alias)
    if upload is None:
        return None
    path, added_at = upload
    stats = [file.stat() for file in DEFAULT_DATA_DIR.glob("*.csv")]
    # Moving a file into the folder keeps its modification time but updates st_ctime.
    if any(max(s.st_mtime, s.st_ctime) > added_at.timestamp() for s in stats):
        return None
    print(f"Using the CSV added on the dashboard on {added_at.astimezone():%Y-%m-%d %H:%M}.", file=sys.stderr)
    return path


def _build(
    args: argparse.Namespace, source: Path | bytes, store: Store, market: MarketData, alias: str,
    *, history: bool,
) -> tuple[PortfolioReport, dict]:
    """Read one export, calculate its report and keep its valuation."""
    splits = tuple(dict.fromkeys(
        parse_split_spec(spec) for spec in (*load_saved_splits(default_home(), alias), *args.apply_split)
    ))
    export = receive_export(source, store, market, alias=alias, splits=splits)
    report = build_report(
        export.raw,
        taxes=load_tax_config(),
        alias=alias,
        splits=splits,
        simulations=tuple(parse_simulation_spec(spec) for spec in args.simulate),
        include_history=history,
        market=market,
        received_at=export.first_received_at,
        fund_rates=load_rates(default_home()),
    )
    data = snapshot(report)
    record_valuation(store, data)
    return report, data


def _dashboard(args: argparse.Namespace, alias: str) -> None:
    # Dash takes about a second to import, so other commands do not load it.
    from investment_tracker.dashboard import serve
    from investment_tracker.updates import available_update

    def load(mode: str | None, upload: bytes | None = None) -> PortfolioReport:
        # Requests arrive on separate threads, and SQLite connections belong to one.
        with closing(Store(default_home())) as store:
            market = MarketData(store, load_refresh_config(mode=mode))
            source = upload if upload is not None else _find_input(args, store, alias)
            report, _ = _build(args, source, store, market, alias, history=not args.no_history)
            if report.status == "failed":
                raise ValueError("No open holding could be valued, so there is nothing to show.")
            if upload is not None:
                store.save_upload(alias, hashlib.sha256(upload).hexdigest())
                args.file = None  # Later refreshes follow the added CSV.
            return report

    update = None
    if load_update_check() and load_refresh_config(mode=args.refresh_mode).mode != "offline":
        with closing(Store(default_home())) as store:
            update = available_update(store)
    serve(load, update=update, initial_mode=args.refresh_mode, port=args.port, open_browser=not args.no_browser)


def _report(args: argparse.Namespace, store: Store, market: MarketData, alias: str) -> None:
    csv_path = _find_input(args, store, alias)
    if args.json and args.json.suffix.lower() != ".json":
        raise ValueError("Choose a .json file for --json.")
    if args.pdf and args.pdf.suffix.lower() != ".pdf":
        raise ValueError("Choose a .pdf file for --pdf.")
    outputs = [path.resolve() for path in (args.json, args.pdf) if path]
    if csv_path.resolve() in outputs or len(outputs) != len(set(outputs)):
        raise ValueError("Choose distinct paths for the CSV, PDF and JSON files.")

    report, data = _build(
        args, csv_path, store, market, alias,
        history=not args.no_history and bool(args.json or args.pdf),
    )
    if args.json:
        destination = write_snapshot(args.json, data)
        print(f"Saved {report.status} JSON report to {destination}", file=sys.stderr)

    render_report(report, pdf_path=None if report.status == "failed" else args.pdf)
    if report.status == "failed":
        sys.exit("Error: no open holding could be valued. No PDF was written.")
