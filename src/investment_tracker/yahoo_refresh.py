import argparse
import csv
import math
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from investment_tracker import main as run_report
from investment_tracker.portfolio import PORTFOLIO_COLUMNS

DEFAULT_EXPORT = Path("data/yahoo-refresh/portfolio.csv")
EXPORT_LABEL = re.compile(r"^(?:download|export)\b", re.IGNORECASE)


def _validate_export(path: Path) -> None:
    has_transaction = False
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, strict=True)
        if missing := PORTFOLIO_COLUMNS.difference(rows.fieldnames or ()):
            raise ValueError(f"CSV is missing required columns: {', '.join(sorted(missing))}")
        if len(set(rows.fieldnames)) != len(rows.fieldnames):
            raise ValueError("CSV has duplicate column names")
        for row in rows:
            if None in row or any(row[column] is None for column in PORTFOLIO_COLUMNS):
                raise ValueError(f"CSV row {rows.line_num} has the wrong number of fields")
            transaction_type = row["Transaction Type"].strip().upper()
            if not transaction_type:
                continue
            try:
                trade_date = row["Trade Date"].strip()
                if len(trade_date) != 8 or not row["Symbol"].strip():
                    raise ValueError
                datetime.strptime(trade_date, "%Y%m%d")
                amounts = (
                    float(row["Quantity"]),
                    float(row["Purchase Price"]),
                    float(row["Commission"].strip() or "0"),
                )
                if not all(math.isfinite(amount) for amount in amounts):
                    raise ValueError
            except ValueError:
                raise ValueError(f"CSV row {rows.line_num} has an invalid transaction") from None
            has_transaction |= transaction_type in {"BUY", "SELL"}
    if not has_transaction:
        raise ValueError("CSV has no buy or sell transactions")


def _update_export(page, output: Path, selector: str | None) -> None:
    controls = (
        page.locator(selector)
        if selector
        else page.get_by_role("button", name=EXPORT_LABEL)
        .or_(page.get_by_role("link", name=EXPORT_LABEL))
        .or_(page.get_by_title(EXPORT_LABEL))
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".download-", dir=output.parent) as temp_dir:
        pending = Path(temp_dir) / "portfolio.csv"
        with page.expect_download(timeout=20_000) as download:
            controls.click(timeout=15_000)
        download.value.save_as(pending)
        _validate_export(pending)
        pending.chmod(0o600)
        pending.replace(output)


def main() -> None:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    parser = argparse.ArgumentParser(description="Download a Yahoo Finance portfolio CSV and run the report.")
    parser.add_argument("--portfolio-url", default=os.environ.get("YAHOO_FINANCE_PORTFOLIO_URL"))
    parser.add_argument(
        "--browser", choices=("chromium", "chrome"), default="chromium",
        help="Use Playwright Chromium or installed Google Chrome",
    )
    parser.add_argument("--profile", type=Path, help="Dedicated browser user data directory")
    parser.add_argument("--output", type=Path, default=DEFAULT_EXPORT, help="Path for the latest validated CSV")
    parser.add_argument("--sign-in", action="store_true", help="Open the browser for interactive Yahoo sign-in")
    parser.add_argument("--headed", action="store_true", help="Show the browser during the refresh")
    parser.add_argument("--export-selector", help="CSS selector for the Yahoo export control")
    parser.add_argument("--no-pdf", action="store_true", help="Print the report without exporting a PDF")
    args = parser.parse_args()

    profile_name = "yahoo-chrome" if args.browser == "chrome" else "yahoo-browser"
    profile = (args.profile or data_home / "investment-tracker" / profile_name).expanduser().resolve()
    # Chrome needs the same OS credential store when launched manually and by Playwright.
    ignored_args = ["--password-store=basic", "--use-mock-keychain"] if args.browser == "chrome" else None

    url = urlsplit(args.portfolio_url or "")
    host = url.hostname or ""
    if url.scheme != "https" or not (host == "finance.yahoo.com" or host.endswith(".finance.yahoo.com")):
        parser.error("set --portfolio-url or YAHOO_FINANCE_PORTFOLIO_URL to an HTTPS Yahoo Finance portfolio URL")

    try:
        from playwright.sync_api import Error as BrowserError, sync_playwright
    except ModuleNotFoundError:
        parser.exit(1, "Install the Yahoo refresh extra with uv sync --extra yahoo.\n")

    try:
        profile.mkdir(parents=True, mode=0o700, exist_ok=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch_persistent_context(
                profile,
                channel=args.browser,
                headless=not (args.sign_in or args.headed),
                accept_downloads=True,
                ignore_default_args=ignored_args,
            )
            try:
                page = browser.pages[0] if browser.pages else browser.new_page()
                response = page.goto(args.portfolio_url, wait_until="domcontentloaded", timeout=30_000)
                if args.sign_in:
                    input("Sign in to Yahoo in the browser, then press Enter here to save the session. ")
                    return
                signed_out = page.get_by_role("link", name="Sign in to get started", exact=True)
                if (
                    urlsplit(page.url).hostname in {"login.yahoo.com", "consent.yahoo.com"}
                    or signed_out.is_visible()
                ):
                    raise ValueError("Yahoo requires sign-in or consent. Sign in again with the same browser profile.")
                if response is not None and response.status >= 400:
                    raise ValueError(f"Yahoo returned HTTP {response.status} for the portfolio page")
                _update_export(page, args.output, args.export_selector)
            finally:
                browser.close()
    except (OSError, EOFError, ValueError, csv.Error, BrowserError) as exc:
        detail = str(exc).partition("\n")[0]
        print(f"Yahoo Finance refresh failed: {detail}", file=sys.stderr)
        if isinstance(exc, BrowserError):
            print("Use --headed to inspect the page, or --sign-in if Yahoo asks you to sign in.", file=sys.stderr)
        raise SystemExit(1) from None

    print(f"Downloaded Yahoo Finance portfolio to {args.output}.", file=sys.stderr)
    report_args = ["--file", str(args.output)]
    if args.no_pdf:
        report_args.append("--no-pdf")
    run_report(report_args)
