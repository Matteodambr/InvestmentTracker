import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from rich.console import Console
from rich.table import Table

from investment_tracker import charts
from investment_tracker.config import TaxConfig
from investment_tracker.models import EnrichedPosition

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


def _fmt_money(value: float) -> str:
    return f"€{value:,.2f}"


def _fmt_pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.2f}%"


def _gain_loss_style(value: float) -> str:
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


def render_report(
    positions: list[EnrichedPosition],
    tax_config: TaxConfig | None = None,
    pdf_path: Path | None = None,
    history_df: pd.DataFrame | None = None,
    asset_class_history_df: pd.DataFrame | None = None,
    dividends_by_symbol_by_year: dict[str, dict[int, float]] | None = None,
) -> None:
    tax_config = tax_config or TaxConfig()
    console = Console(record=pdf_path is not None, width=200 if pdf_path is not None else None)
    has_simulated = any(p.simulated for p in positions)
    total_value = sum(p.market_value for p in positions)
    total_cost = sum(p.cost_basis_total for p in positions)

    # Realized: cash already collected (dividends) or locked in (partial sells
    # of positions still held). Unrealized: paper gains on positions still
    # held (price appreciation on shares not yet sold).
    realized_dividends = sum(p.dividends_received for p in positions)
    realized_dividends_net = sum(
        p.dividends_net_of_tax(tax_config.dividends_tax_rate) for p in positions
    )
    realized_capital_gain = sum(p.realized_capital_gain for p in positions)
    realized_capital_gain_net = sum(
        p.realized_capital_gain_net_of_tax(tax_config.capital_gains_tax_rate) for p in positions
    )
    # With offset_losses enabled (Italian "minusvalenze"), losses on some
    # positions offset gains on others, so unrealized tax is computed on the
    # net gain/loss across the whole portfolio rather than per position.
    unrealized = sum(p.gain_loss for p in positions)
    if tax_config.offset_losses:
        unrealized_net = (
            unrealized * (1 - tax_config.capital_gains_tax_rate) if unrealized > 0 else unrealized
        )
    else:
        unrealized_net = sum(
            p.gain_loss * (1 - tax_config.capital_gains_tax_rate) if p.gain_loss > 0 else p.gain_loss
            for p in positions
        )

    total_return = realized_dividends + realized_capital_gain + unrealized
    total_return_net = realized_dividends_net + realized_capital_gain_net + unrealized_net

    realized_capital_gain_pct = (realized_capital_gain / total_cost * 100) if total_cost else None
    realized_capital_gain_net_pct = (
        (realized_capital_gain_net / total_cost * 100) if total_cost else None
    )
    unrealized_pct = (unrealized / total_cost * 100) if total_cost else None
    unrealized_net_pct = (unrealized_net / total_cost * 100) if total_cost else None
    total_return_pct = (total_return / total_cost * 100) if total_cost else None
    total_return_net_pct = (total_return_net / total_cost * 100) if total_cost else None

    _render_positions_table(
        console,
        positions,
        total_value,
        tax_config,
        realized_dividends,
        realized_dividends_net,
        realized_capital_gain,
        realized_capital_gain_net,
        realized_capital_gain_pct,
        realized_capital_gain_net_pct,
        unrealized,
        unrealized_net,
        unrealized_pct,
        unrealized_net_pct,
        total_return,
        total_return_net,
        total_return_pct,
        total_return_net_pct,
    )
    if has_simulated:
        console.print(
            "[yellow]† Simulated position from --simulate: not a real holding, added only to "
            "preview its effect on this report.[/yellow]"
        )
    html = console.export_html(inline_styles=True) if pdf_path is not None else None
    allocation_tables = (
        _build_sector_allocation_table(positions, total_value),
        _build_allocation_table(positions, total_value, "asset_class", "Asset Class Allocation"),
        _build_allocation_table(
            positions,
            total_value,
            "country",
            "Geographic Allocation",
            weightings_attr="country_weightings",
        ),
        _build_allocation_table(positions, total_value, "currency", "Currency Allocation"),
    )
    allocation_html = []
    for table in allocation_tables:
        console.print()
        console.print(table)
        if html is not None:
            allocation_html.append(
                console.export_html(inline_styles=True, code_format=_PDF_TABLE_FRAGMENT)
            )

    if pdf_path is not None and html is not None:
        figures = _build_figures(history_df, asset_class_history_df, dividends_by_symbol_by_year)
        sector, asset_class, geographic, currency = allocation_html
        sections = (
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
    asset_class_history_df: pd.DataFrame | None,
    dividends_by_symbol_by_year: dict[str, dict[int, float]] | None,
) -> list[go.Figure]:
    figures: list[go.Figure] = []
    if history_df is not None and not history_df.empty:
        figures.append(charts.build_portfolio_value_chart(history_df))
    if asset_class_history_df is not None and not asset_class_history_df.empty:
        figures.append(charts.build_asset_allocation_over_time_chart(asset_class_history_df))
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


def _render_positions_table(
    console: Console,
    positions: list[EnrichedPosition],
    total_value: float,
    tax_config: TaxConfig,
    realized_dividends: float,
    realized_dividends_net: float,
    realized_capital_gain: float,
    realized_capital_gain_net: float,
    realized_capital_gain_pct: float | None,
    realized_capital_gain_net_pct: float | None,
    unrealized: float,
    unrealized_net: float,
    unrealized_pct: float | None,
    unrealized_net_pct: float | None,
    total_return: float,
    total_return_net: float,
    total_return_pct: float | None,
    total_return_net_pct: float | None,
) -> None:
    table = Table(title="Positions")
    table.add_column("Symbol", max_width=_SYMBOL_COLUMN_WIDTH, no_wrap=True)
    table.add_column("Quantity", justify="right")
    table.add_column("Avg Cost", justify="right")
    table.add_column("Price", justify="right")
    table.add_column("1Y Target", justify="right")
    table.add_column("Market Value", justify="right")
    table.add_column("Gain/Loss", justify="right")
    table.add_column("Gain/Loss %", justify="right")
    table.add_column("Dividends", justify="right")
    table.add_column("Weight", justify="right")

    for p in sorted(positions, key=lambda p: p.market_value, reverse=True):
        style = _gain_loss_style(p.gain_loss)
        if p.target_mean_price is None or p.current_price is None:
            target_text = "-"
        else:
            target_style = _gain_loss_style(p.target_mean_price - p.current_price)
            target_pct = (
                (p.target_mean_price - p.current_price) / p.current_price * 100
                if p.current_price
                else None
            )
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
            _fmt_money(p.dividends_received) if p.dividends_received else "-",
            f"{p.weight_pct(total_value):.2f}%",
        )

    table.add_section()
    _add_summary_row(table, "Realized (dividends)", dividends=realized_dividends)
    _add_summary_row(
        table,
        f"Realized net ({tax_config.dividends_tax_rate:.0%} tax)",
        dividends=realized_dividends_net,
    )
    table.add_section()
    _add_summary_row(
        table,
        "Realized (capital gain)",
        gain_loss=realized_capital_gain,
        gain_loss_pct=realized_capital_gain_pct,
    )
    _add_summary_row(
        table,
        f"Realized net ({tax_config.capital_gains_tax_rate:.0%} tax)",
        gain_loss=realized_capital_gain_net,
        gain_loss_pct=realized_capital_gain_net_pct,
    )
    table.add_section()
    _add_summary_row(
        table, "Unrealized (capital gain)", gain_loss=unrealized, gain_loss_pct=unrealized_pct
    )
    _add_summary_row(
        table,
        f"Unrealized net ({tax_config.capital_gains_tax_rate:.0%} tax)",
        market_value=total_value - (unrealized - unrealized_net),
        market_value_suffix=" [blue]*[/blue]",
        gain_loss=unrealized_net,
        gain_loss_pct=unrealized_net_pct,
        market_value_style="blue",
    )
    table.add_section()
    _add_summary_row(
        table,
        "Total (realized + unrealized)",
        market_value=total_value + realized_dividends + realized_capital_gain,
        gain_loss=total_return,
        gain_loss_pct=total_return_pct,
    )
    _add_summary_row(
        table,
        "Total net (after tax)",
        market_value=(total_value - (unrealized - unrealized_net))
        + realized_dividends_net
        + realized_capital_gain_net,
        gain_loss=total_return_net,
        gain_loss_pct=total_return_net_pct,
    )

    table.caption = (
        "[bold blue]* Money received if everything were sold in this moment "
        f"(current market value minus {tax_config.capital_gains_tax_rate:.0%} tax on capital "
        "gain).[/bold blue]"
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
        else "",
        f"[bold {gain_loss_style}]{_fmt_money(gain_loss)}[/bold {gain_loss_style}]"
        if gain_loss is not None
        else "",
        f"[bold {gain_loss_style}]{_fmt_pct(gain_loss_pct)}[/bold {gain_loss_style}]"
        if gain_loss is not None
        else "",
        f"[bold {dividends_style}]{_fmt_money(dividends)}[/bold {dividends_style}]"
        if dividends is not None
        else "",
        "",
    )


def _build_sector_allocation_table(
    positions: list[EnrichedPosition], total_value: float
) -> Table:
    grouped: dict[str, float] = defaultdict(float)
    for p in positions:
        if p.sector_weightings:
            for sector, weight in p.sector_weightings.items():
                grouped[sector] += p.market_value * weight
        else:
            grouped[p.sector] += p.market_value

    table = Table(title="Sector Allocation")
    table.add_column("Category")
    table.add_column("Market Value", justify="right")
    table.add_column("Weight", justify="right")

    for category, value in sorted(grouped.items(), key=lambda item: item[1], reverse=True):
        weight = (value / total_value * 100) if total_value else 0.0
        table.add_row(category, _fmt_money(value), f"{weight:.2f}%")

    return table


def _build_allocation_table(
    positions: list[EnrichedPosition],
    total_value: float,
    group_attr: str,
    title: str,
    weightings_attr: str | None = None,
) -> Table:
    grouped: dict[str, float] = defaultdict(float)
    for p in positions:
        weightings = getattr(p, weightings_attr, None) if weightings_attr else None
        if weightings:
            for category, weight in weightings.items():
                grouped[category] += p.market_value * weight
        else:
            grouped[getattr(p, group_attr)] += p.market_value

    table = Table(title=title)
    table.add_column("Category")
    table.add_column("Market Value", justify="right")
    table.add_column("Weight", justify="right")

    for category, value in sorted(grouped.items(), key=lambda item: item[1], reverse=True):
        weight = (value / total_value * 100) if total_value else 0.0
        table.add_row(category, _fmt_money(value), f"{weight:.2f}%")

    return table
