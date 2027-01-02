import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd
import plotly.graph_objects as go
from rich.console import Console
from rich.table import Table

from investment_tracker import charts
from investment_tracker.allocation import AllocationRow
from investment_tracker.charges import ChargeSummary
from investment_tracker.engine import Freshness, PortfolioReport, REPORT_ZONE
from investment_tracker.history import BENCHMARK_TICKERS
from investment_tracker.performance import PeriodResult
from investment_tracker.valuation import Valuation

_CHROME_CANDIDATES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
)

_PDF_STYLES = """
<style>
@page { size: A4 landscape; margin: 0.4in; }
* { print-color-adjust: exact; -webkit-print-color-adjust: exact; }
body { margin: 0; }
pre { margin: 0; font-size: 11px; line-height: 1.3; break-inside: avoid; }
.summary-tables {
    display: flex;
    gap: 24px;
    margin-top: 12px;
    break-inside: avoid;
}
.allocation-tables {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    column-gap: 16px;
    margin-top: 12px;
}
.allocation-column pre + pre { margin-top: 8px; }
.chart-page {
    break-before: page;
    break-inside: avoid;
    width: 275mm;
}
</style>
"""

_PDF_TABLE_FRAGMENT = (
    '<pre style="font-family:Menlo,DejaVu Sans Mono,Consolas,monospace">'
    "<code>{code}</code></pre>"
)


def _fmt_money(value: float | None) -> str:
    return "n/a" if value is None else f"€{value:,.2f}"


def _fmt_pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.2f}%"


def _gain_loss_style(value: float | None) -> str:
    if value is None:
        return "dim"
    if value > 0:
        return "green"
    if value < 0:
        return "red"
    return "white"


_SYMBOL_COLUMN_WIDTH = 40


def _fmt_symbol(symbol: str, name: str | None) -> str:
    if not name:
        return symbol
    available = _SYMBOL_COLUMN_WIDTH - len(symbol) - 3  # " (" + ")"
    if available < 4:
        return symbol
    if len(name) > available:
        name = name[: available - 1].rstrip() + "…"
    return f"{symbol} ({name})"


def freshness_line(data: Freshness) -> str:
    parts = [
        f"{label} {at.astimezone(REPORT_ZONE):%Y-%m-%d %H:%M}"
        for label, at in (
            ("export received", data.export_received_at), ("quotes", data.quotes_at),
            ("FX", data.fx_at), ("fund data checked", data.fund_metadata_checked_at),
        ) if at is not None
    ]
    return " · ".join([f"Oldest data ({data.mode})", *parts])


def render_report(result: PortfolioReport, pdf_path: Path | None = None) -> None:
    report = result.valuation
    console = Console(record=pdf_path is not None, width=200 if pdf_path is not None else None)
    cutoff = report.as_of.astimezone(REPORT_ZONE)
    console.print(f"EUR valuation · {cutoff:%Y-%m-%d %H:%M %Z} · {result.status.upper()}")
    console.print(freshness_line(result.freshness), style="dim", markup=False)
    if report.unassigned_symbols:
        console.print(f"Excluded {len(report.unassigned_symbols)} symbol row(s) without a transaction.")
    for notice in result.notices:
        console.print(notice, markup=False)
    for issue in result.issues:
        console.print(f"Warning: {issue}", style="yellow", markup=False)
    if report.totals.market_value is None:
        console.print("Market value, weights and allocations unavailable due to incomplete pricing.")
    _render_positions_table(console, report)
    if report.simulated:
        console.print("[yellow]† Simulated purchase. The original transaction history is unchanged.[/yellow]")


    html = console.export_html(inline_styles=True) if pdf_path is not None else None

    def print_table(table: Table) -> str:
        """Show a table and return its fragment for the PDF layout."""
        console.print()
        console.print(table)
        if html is None:
            return ""
        return console.export_html(inline_styles=True, code_format=_PDF_TABLE_FRAGMENT)

    summaries = []
    if result.performance is not None:
        summaries.append(print_table(_performance_table(result.performance.ranges)))
    if result.charges.funds:
        summaries.append(print_table(_charges_table(result.charges)))
    allocation_html = []
    for key, title in (
        ("sector", "Sector Allocation"), ("asset_class", "Asset Class Allocation"),
        ("country", "Geographic Allocation"), ("currency", "Currency Allocation"),
    ):
        if not result.allocations:
            break
        allocation_html.append(print_table(_build_allocation_table(result.allocations[key], title)))

    if pdf_path is not None and html is not None:
        chart_income = None
        if report.totals.estimated_dividends is not None:
            chart_income = {k: v for k, v in report.dividends_by_year.items() if v}
        figures = _build_figures(result.history.daily, result.history.asset_weights, chart_income)
        sections = f'<section class="summary-tables">{"".join(summaries)}</section>'
        if allocation_html:
            sector, asset_class, geographic, currency = allocation_html
            sections += (
                '<section class="allocation-tables">'
                f'{sector}{geographic}'
                f'<div class="allocation-column">{asset_class}{currency}</div>'
                "</section>"
            )
        sections += charts.chart_pages_html(figures)
        html = html.replace("</body>", sections + "</body>", 1)
        _export_pdf(html, pdf_path)


def _build_figures(
    history_df: pd.DataFrame | None,
    asset_weights: pd.DataFrame | None,
    dividends_by_symbol_by_year: dict[str, dict[int, float]] | None,
) -> list[go.Figure]:
    figures: list[go.Figure] = []
    if history_df is not None and not history_df.empty:
        figures.append(charts.build_portfolio_value_chart(history_df))
    if asset_weights is not None and not asset_weights.empty:
        figures.append(charts.build_asset_allocation_over_time_chart(asset_weights))
    if dividends_by_symbol_by_year and any(dividends_by_symbol_by_year.values()):
        figures.append(charts.build_dividend_income_chart(dividends_by_symbol_by_year))
    return figures


def _export_pdf(html: str, pdf_path: Path) -> None:
    chrome = next((c for c in _CHROME_CANDIDATES if shutil.which(c)), None)
    if chrome is None:
        print(
            "Warning: could not find a Chrome/Chromium binary to export the PDF; "
            "install one of "
            + ", ".join(_CHROME_CANDIDATES)
            + " and try again.",
            file=sys.stderr,
        )
        return

    html = html.replace("</head>", _PDF_STYLES + "</head>", 1)

    with tempfile.NamedTemporaryFile(suffix=".html", mode="w", delete=False) as tmp:
        tmp.write(html)
        html_path = tmp.name

    try:
        result = subprocess.run(
            [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--no-pdf-header-footer",
                f"--print-to-pdf={pdf_path}",
                Path(html_path).as_uri(),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            print(f"Warning: PDF export failed: {result.stderr.strip()}", file=sys.stderr)
        else:
            print(f"Saved PDF report to {pdf_path}", file=sys.stderr)
    finally:
        Path(html_path).unlink(missing_ok=True)


def _render_positions_table(console: Console, report: Valuation) -> None:
    totals = report.totals
    positions = report.positions
    tax_config = report.taxes
    total_value = totals.market_value
    table = Table(title="Positions")
    table.add_column("Symbol", max_width=_SYMBOL_COLUMN_WIDTH, no_wrap=True)
    table.add_column("Quantity", justify="right")
    table.add_column("Avg Cost", justify="right")
    table.add_column("Price", justify="right")
    table.add_column("1Y Target", justify="right")
    table.add_column("Market Value", justify="right")
    table.add_column("Gain/Loss", justify="right")
    table.add_column("Gain/Loss %", justify="right")
    table.add_column("Est. dividends", justify="right")
    table.add_column("Weight", justify="right")

    for p in sorted(positions, key=lambda p: p.market_value or 0, reverse=True):
        style = _gain_loss_style(p.gain_loss)
        weight = p.weight_pct(total_value)
        if p.target_mean_price is None or p.current_price is None:
            target_text = "-"
        else:
            target_style = _gain_loss_style(p.target_mean_price - p.current_price)
            target_pct = p.target_change_pct
            target_text = (
                f"[{target_style}]{_fmt_money(p.target_mean_price)} "
                f"({_fmt_pct(target_pct)})[/{target_style}]"
            )
        symbol_text = _fmt_symbol(p.symbol, p.name)
        if p.simulated:
            symbol_text = f"[yellow]{symbol_text} †[/yellow]"
        table.add_row(
            symbol_text,
            f"{p.quantity:,.4f}".rstrip("0").rstrip("."),
            _fmt_money(p.position.avg_cost_basis),
            _fmt_money(p.current_price) if p.current_price is not None else "n/a",
            target_text,
            _fmt_money(p.market_value),
            f"[{style}]{_fmt_money(p.gain_loss)}[/{style}]",
            f"[{style}]{_fmt_pct(p.gain_loss_pct)}[/{style}]",
            _fmt_money(p.dividends_received) if p.dividends_received is not None else "n/a",
            f"{weight:.2f}%" if weight is not None else "n/a",
        )

    table.add_section()
    _add_summary_row(table, "Estimated dividends", dividends=totals.estimated_dividends, income_row=True)
    _add_summary_row(
        table,
        "Estimated net (after tax)",
        dividends=totals.estimated_dividends_net,
        income_row=True,
    )
    table.add_section()
    _add_summary_row(table, "Realized (capital gain)", gain_loss=totals.realized_gain)
    _add_summary_row(
        table,
        f"Realized net ({tax_config.capital_gains_tax_rate:.0%} tax)",
        gain_loss=totals.realized_gain_net,
    )
    table.add_section()
    _add_summary_row(
        table, "Unrealized (capital gain)", gain_loss=totals.unrealized_gain,
        gain_loss_pct=totals.unrealized_pct,
    )
    _add_summary_row(
        table,
        f"Unrealized net ({tax_config.capital_gains_tax_rate:.0%} tax)",
        market_value=totals.liquidation_value_net,
        market_value_suffix=" [blue]*[/blue]",
        gain_loss=totals.unrealized_gain_net,
        gain_loss_pct=totals.unrealized_net_pct,
        market_value_style="blue",
        show_market_value=True,
    )
    table.add_section()
    _add_summary_row(
        table, "Total (realized + unrealized)",
        market_value=total_value, gain_loss=totals.total_gain, show_market_value=True,
    )
    if totals.stamp_duty:
        _add_summary_row(
            table, f"Stamp duty ({tax_config.stamp_duty_rate:.1%} a year)", gain_loss=-totals.stamp_duty)
    _add_summary_row(
        table,
        "Total net (before stamp duty)" if totals.stamp_duty is None and tax_config.stamp_duty_rate
        else "Total net (after tax)",
        gain_loss=totals.total_gain_net,
    )

    table.caption = (
        "[bold blue]* Estimated liquidation value. Market value includes open holdings only. "
        "Gains include closed positions. Dividend estimates use ex-date holdings and FX.[/bold blue]"
    )
    table.caption_justify = "left"
    console.print(table)


def _add_summary_row(
    table: Table,
    label: str,
    market_value: float | None = None,
    market_value_suffix: str = "",
    gain_loss: float | None = None,
    gain_loss_pct: float | None = None,
    dividends: float | None = None,
    market_value_style: str = "",
    income_row: bool = False,
    show_market_value: bool = False,
) -> None:
    gain_loss_style = _gain_loss_style(gain_loss) if gain_loss is not None else "white"
    dividends_style = _gain_loss_style(dividends) if dividends is not None else "white"
    table.add_row(
        f"[bold]{label}[/bold]",
        "",
        "",
        "",
        "",
        f"[bold {market_value_style}]{_fmt_money(market_value)}[/bold {market_value_style}]"
        f"{market_value_suffix}"
        if market_value is not None
        else ("n/a" if show_market_value else ""),
        f"[bold {gain_loss_style}]{_fmt_money(gain_loss)}[/bold {gain_loss_style}]"
        if gain_loss is not None
        else ("" if income_row else "n/a"),
        f"[bold {gain_loss_style}]{_fmt_pct(gain_loss_pct)}[/bold {gain_loss_style}]"
        if gain_loss is not None
        else "",
        f"[bold {dividends_style}]{_fmt_money(dividends)}[/bold {dividends_style}]"
        if dividends is not None
        else ("n/a" if income_row else ""),
        "",
    )


def _performance_table(rows: list[PeriodResult]) -> Table:
    table = Table(title="Performance (holdings only)")
    table.add_column("Period")
    table.add_column("Gain", justify="right", no_wrap=True)
    table.add_column("Return on your money", justify="right")
    for name, _ in BENCHMARK_TICKERS.values():
        table.add_column(name, justify="right")
    for row in rows:
        style = _gain_loss_style(row.gain_eur)
        table.add_row(
            row.label, f"[{style}]{_fmt_money(row.gain_eur)}[/{style}]",
            f"[{style}]{_fmt_pct(row.money_return_pct)}[/{style}]",
            *(_fmt_pct(row.benchmark_money_return_pct.get(key)) for key in BENCHMARK_TICKERS),
        )
    table.caption = "The other columns show the return if you had put the same money into that fund on the same days."
    return table


def _charges_table(charges: ChargeSummary) -> Table:
    table = Table(title="Recurring ETF charges (already included in the values above)")
    for column in ("ETF", "Annual rate", "Source"):
        table.add_column(column, justify="right" if column == "Annual rate" else "left")
    table.add_column("Estimate per year", justify="right")
    table.add_column("Since purchase", justify="right")
    for fund in charges.funds:
        rate = fund.rate
        since = _fmt_money(fund.since_purchase_eur)
        if fund.projected and fund.since_purchase_eur is not None:
            since += " ~"
        elif fund.missing_days and fund.since_purchase_eur is not None:
            since += " (part)"
        table.add_row(
            fund.symbol, "Unknown" if rate is None else f"{rate.annual_pct:.2f}%",
            "" if rate is None else urlsplit(rate.source).netloc or rate.source, _fmt_money(fund.annual_estimate_eur), since,
        )
    table.add_section()
    table.add_row(
        "ETFs with known rates",
        "n/a" if charges.weighted_rate_pct is None else f"{charges.weighted_rate_pct:.2f}%",
        "" if charges.coverage_pct is None else f"{charges.coverage_pct:.1f}% of ETF value",
        _fmt_money(charges.annual_estimate_eur), _fmt_money(charges.since_purchase_eur),
    )
    if any(fund.projected for fund in charges.funds):
        table.caption = "~ Uses today's rate for the whole period, as the source gives no start date."
    return table


def _build_allocation_table(rows: list[AllocationRow], title: str) -> Table:
    table = Table(title=title)
    table.add_column("Category")
    table.add_column("Market Value", justify="right")
    table.add_column("Weight", justify="right")
    for row in rows:
        table.add_row(row.category, _fmt_money(row.market_value_eur), f"{row.weight_pct:.2f}%")
    return table
