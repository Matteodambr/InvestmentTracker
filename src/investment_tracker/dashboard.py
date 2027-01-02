"""Local interactive view of one calculated report. Filters never request market data."""

import base64
import logging
import socket
import sys
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from importlib.metadata import version

import pandas as pd
import plotly.graph_objects as go
from dash import Dash, Input, Output, State, ctx, dash_table, dcc, html, no_update
from dash.dash_table.Format import Format, Group, Scheme, Sign
from flask import abort, request
from werkzeug.serving import make_server

from investment_tracker import performance as perf
from investment_tracker.allocation import build_allocations
from investment_tracker.charges import FUND_CLASSES, FundCharge, calculate_charges, cost_by_day
from investment_tracker.discovery import NoPortfolioError
from investment_tracker.engine import REPORT_ZONE, PortfolioReport, totals_for
from investment_tracker.history import BENCHMARK_TICKERS
from investment_tracker.models import Transaction
from investment_tracker.report import freshness_line
from investment_tracker.updates import release_url
from investment_tracker.valuation import after_tax

_PORTFOLIO, _BENCHMARK, _CONTEXT = "#1764ae", "#c06020", "#62758a"
_GAIN, _LOSS = "#1a7340", "#b3261e"
_INK, _MUTED, _LINE, _NEUTRAL = "#172b40", "#506277", "#dce4ec", "#eef1f4"
_FIRST_PORT = 8050
_TABS = ("Overview", "Holdings", "Performance", "Realised gains", "Allocation", "Dividends", "ETF charges")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
# Zooming into one period also shows it in smaller steps.
_FINER = {"Yearly": "Monthly", "Quarterly": "Weekly", "Monthly": "Daily", "Weekly": "Daily", "Daily": "Daily"}
# Explanations behind the question marks, by the title they belong to.
_HINTS = {
    "Holdings value": "What your open positions are worth now, at the latest prices, in euros.",
    "Holdings after tax": "About what would reach your bank account if you sold everything now: the value of your "
    "holdings minus the tax on their gain. Selling fees are not included. Dividends and earlier sales are not "
    "counted, because you have already received that money.",
    "Money put in": "New money you added in the selected range. When you sell, that money is assumed to pay for "
    "your next purchases, so it is not counted twice and this never goes below zero.",
    "Gain": "How much your investments have earned in the selected range: price changes on what you hold, "
    "profit or loss on what you sold, and dividends. This is before tax.",
    "Gain after tax": "What is left of the gain in the selected range after all taxes, if you sold everything at "
    "the end of it. The panel below shows how it is worked out. Your bank may calculate some taxes differently.",
    "What you keep after tax": "Realised gain is final: you have sold, and the tax on it is due. Unrealised gain is "
    "still on paper: it changes with prices, and its tax is due only when you sell. Together with dividends and "
    "stamp duty they make up your gain after tax. You can change every rate in config.toml.",
    "Change in unrealised gain": "How much the gain on what you still own has changed in the selected range, after "
    "the tax you would pay if you sold. When you sell at a profit, that profit moves to the realised gain, so this "
    "can be negative even if you lost nothing.",
    "Dividends": "Estimated cash dividends in the selected range, after tax.",
    "Stamp duty": "A yearly tax on the value of your holdings, usually taken from your cash account.",
    "Return on your money": "Your gain divided by the money you put in during the range plus what your holdings "
    "were worth at its start. This is the best answer to \"how much have I made?\"",
    "Compared with": "How much more or less you have gained than if you had put the same money into this fund on "
    "the same days. The fund's dividends are included. When you sell and wait to buy again, the comparison stays "
    "invested.",
    "Value and money put in": "While all your money is invested, the gap between the lines is your gain, apart "
    "from dividends. After a sale, the value drops until you buy again, because your CSV does not show cash. The "
    "money you put in stays the same.",
    "Unrealised gain": "Profit or loss on what you still own, after the tax you would pay if you sold. It becomes "
    "real only when you sell.",
    "Realised gain": "Profit or loss on what you have already sold, after tax. Later price changes no longer affect "
    "it.",
    "Realised and unrealised gain over time": "Both after tax, counted from the start of the selected range. When "
    "you sell at a profit, the realised line rises and the unrealised line falls.",
    "Realised gain by period": "Profit or loss after tax on what you sold in each period.",
    "Sales": "Cost is the average price you paid for the shares, with fees. Proceeds are after fees. Tax is counted "
    "on each instrument's sales together, so a loss gives back tax counted on its earlier gains.",
    "Sold positions": "Instruments you no longer own. Their result is final.",
    "Your gain": "Your total gain in euros, next to what you would have gained by putting the same money into the "
    "benchmark fund on the same days. Where your line is higher, your choices did better than the fund.",
    "Return by period": "Your gain in each period divided by the money you had in, next to the same money in the "
    "benchmark fund.",
    "Gain by period": "Euros earned in each period, without the money you added, next to the same money in the "
    "benchmark fund.",
    "Monthly returns, %": "Your gain in each month divided by the money you had in. Blue is a gain, orange is a "
    "loss.",
    "Period results": "Opening and closing value are what you held at each end. Bought and sold are your trades. "
    "Gain is the change in value that did not come from trades, plus dividends. Return is that gain divided by "
    "the opening value plus new money. The benchmark column is the same money in that fund, and Gap is the "
    "difference in percentage points.",
    "Contribution by instrument": "Where your gain came from. Price and trading is the change in price, with "
    "recorded fees. Exchange rates is the effect of other currencies moving against the euro.",
    "Top five positions": "The higher this is, the more your result depends on a few holdings.",
    "Sector": "The companies inside your ETFs are counted in their own sectors.",
    "Country": "For ETFs, this uses only their largest holdings. The rest is shown as Unknown.",
    "Listing currency": "The currency a security is traded in. It is not the currency of the companies inside it.",
    "Country identified": "How much of your value could be assigned to a country. Yahoo lists only each ETF's "
    "largest holdings.",
    "Dividends in this range": "Cash dividends of the shares you held, counted from the day the share starts "
    "trading without the dividend. The money usually arrives days or weeks later. Your CSV does not list "
    "payments, so your bank's amounts can differ slightly.",
    "Yield on current value": "Dividends of the last 12 months, before tax, divided by what your whole selection "
    "is worth now, including holdings that pay none.",
    "Dividend calendar, €": "Cash dividends before tax, by month. ETFs that reinvest their dividends pay you "
    "nothing, so they do not appear.",
    "Estimated per year": "What your ETFs will charge over a year at today's value and rates. It is already taken "
    "out of their price, so you never pay it separately.",
    "Average rate": "The yearly charge of your ETFs, weighted by how much you hold of each.",
    "Gain from these ETFs": "Price changes and dividends since you first bought them, including what you sold. "
    "The charges are already taken out, so this is what is left for you.",
    "ETFs": "Charges % of gain is the part of each ETF's growth that went to charges. It shows the cost in "
    "proportion, but not whether to keep an ETF: the gain comes mostly from the market. For that, compare its "
    "annual rate with other ETFs that follow the same index. It is empty when an ETF has not gained.",
    "Open holdings": "Green is worth more than you paid, red is worth less. Dividends are not included in this. "
    "Unrealised is what you still own, realised is what you have already sold.",
    "Coverage": "How much of your ETF value has a known charge. Below 100%, the amounts here are too low.",
    "Resolution": "The size of each step in charts and tables, for example one bar per month.",
    "Benchmark": "A well-known index fund to compare your results with.",
}
_GRAPH = {"displaylogo": False, "modeBarButtonsToRemove": ["select2d", "lasso2d"]}


@dataclass(frozen=True)
class Selection:
    """One set of filters, applied identically by every panel."""

    report: PortfolioReport
    symbols: list[str]  # traded symbols, including closed positions
    filtered: bool
    frame: pd.DataFrame | None
    start: pd.Timestamp | None
    end: pd.Timestamp | None
    resolution: str
    benchmark: str
    unit: str

    @property
    def positions(self) -> list:
        return [
            p for p in self.report.valuation.positions
            if (p.symbol in self.symbols if not p.simulated else not self.filtered)
        ]

    @property
    def value(self) -> float | None:
        amounts = [p.market_value for p in self.positions]
        return None if None in amounts else sum(amounts)

    @property
    def result(self) -> perf.PeriodResult | None:
        if self.frame is None:
            return None
        return perf.measure(
            self.frame, self.report.history.data.benchmark_prices, self.start, self.end, label="Range"
        )

    @property
    def from_first_purchase(self) -> bool:
        return self.frame is None or self.start < self.frame.index[0]

    @cached_property
    def parts(self) -> perf.GainParts | None:
        if self.frame is None:
            return None
        taxes, items = self.report.valuation.taxes, self.report.instruments
        return perf.gain_parts(
            self.report.history.data.by_symbol.select(self.symbols), taxes,
            {x: taxes.dividend_share_kept(items[x].country) for x in self.symbols},
        )

    @cached_property
    def gains(self) -> tuple[dict, dict]:
        """Parts of the gain before and after tax. Without history, since the first purchase."""
        if self.parts is not None:
            return self.parts.change(self.start, self.end)
        t = totals_for(self.report.valuation, self.report.instruments, self.report.history, self.symbols)
        return (
            dict(realized=t.realized_gain, unrealized=t.unrealized_gain, dividends=t.estimated_dividends,
                 stamp_duty=0.0, total=t.total_gain),
            dict(realized=t.realized_gain_net, unrealized=t.unrealized_gain_net,
                 dividends=t.estimated_dividends_net, stamp_duty=None, total=t.total_gain_net),
        )

    @property
    def benchmark_name(self) -> str:
        return BENCHMARK_TICKERS[self.benchmark][0]

    def periods(self, resolution: str | None = None) -> list[perf.PeriodResult]:
        return perf.period_results(
            self.frame, self.report.history.data.benchmark_prices, resolution or self.resolution,
            self.start, self.end,
        )


def _money(value: float | None, decimals: int = 2) -> str:
    return "n/a" if value is None else f"{'-' if value < 0 else ''}€{abs(value):,.{decimals}f}"


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.2f}%"


def _hint(title: str, key: str = "") -> list:
    """The title, with a question mark that explains it on hover, focus or tap."""
    text = _HINTS.get(key or title)
    if text is None:
        return [title]
    return [
        title, " ",
        html.Button("?", type="button", className="hint", **{"aria-label": f"{title}: {text}"}),
        html.Span(text, className="tip", **{"aria-hidden": "true"}),
    ]


def _tile(label: str, value: str, note: str | list = "", hint: str = "") -> html.Div:
    return html.Div([
        html.Div(_hint(label, hint), className="muted"), html.Div(value, className="value"),
        html.Div(note, className="muted"),
    ], className="tile panel")


def _panel(title: str, *children, note: str = "", hint: str = "") -> html.Section:
    return html.Section(
        [html.H2(_hint(title, hint)), *children, *([html.Div(note, className="muted")] if note else [])],
        className="panel",
    )


def _figure(unit: str, height: int = 340) -> go.Figure:
    fig = go.Figure()
    fig.update_layout(
        template="none", height=height, margin=dict(l=70, r=20, t=36, b=40),
        paper_bgcolor="white", plot_bgcolor="white", font=dict(color=_MUTED, size=13),
        legend=dict(orientation="h", x=0, y=1.12), hovermode="x unified", bargap=0.35,
        xaxis=dict(showgrid=False, linecolor=_LINE, automargin=True),
        yaxis=dict(
            gridcolor=_LINE, zerolinecolor=_CONTEXT, automargin=True,
            **(dict(tickprefix="€", tickformat=",.0f") if unit == "€"
               else dict(ticksuffix="%")),
        ),
    )
    return fig


def _hover(values, unit: str) -> list[str]:
    """Tooltip text formatted here, because plotly.js 3.7 ignores formats in unified hover."""
    return [
        "n/a" if value is None or pd.isna(value) else _money(value) if unit == "€" else _pct(value)
        for value in values
    ]


def _line(x, y, name: str, color: str, unit: str, **line) -> go.Scatter:
    return go.Scatter(
        x=x, y=y, name=name, mode="lines", line=dict(color=color, width=2, **line),
        customdata=_hover(y, unit), hovertemplate=f"%{{customdata}}<extra>{name}</extra>",
    )


def _graph(figure: go.Figure, **kwargs) -> dcc.Graph:
    return dcc.Graph(figure=figure, config=_GRAPH, **kwargs)


def _column(name: str, key: str, kind: str = "text", decimals: int = 2) -> dict:
    column = {"name": name, "id": key}
    if kind == "text":
        return column
    number = Format(precision=decimals, scheme=Scheme.fixed, group=Group.yes)
    if kind == "signed":
        number = number.sign(Sign.positive)
    return {**column, "type": "numeric", "format": number}


def _table(columns: list[dict], rows: list[dict], *, page: int = 0, **kwargs) -> dash_table.DataTable:
    numeric = [{"if": {"column_id": c["id"]}, "textAlign": "right"} for c in columns if "type" in c]
    return dash_table.DataTable(
        columns=columns, data=rows, sort_action="native",
        **(dict(page_size=page) if page else dict(page_action="none")),
        style_table={"overflowX": "auto"},
        style_cell={
            "fontFamily": "Helvetica, Arial, sans-serif", "fontSize": 13, "textAlign": "left", "padding": "6px 10px",
            "color": _INK, "border": "none", "borderBottom": f"1px solid {_LINE}",
            "maxWidth": 280, "overflow": "hidden", "textOverflow": "ellipsis",
        },
        style_header={"fontWeight": 600, "backgroundColor": "white", "color": _MUTED},
        style_cell_conditional=numeric, **kwargs,
    )


def _no_history(s: Selection) -> html.Div:
    reason = " ".join(s.report.history.issues) or "This report was started with --no-history."
    return _panel("History unavailable", html.P(reason))


# Views


def _overview(s: Selection) -> list:
    value_label = "Filtered subtotal" if s.filtered else "Holdings value"
    valued = s.report.valuation.as_of.astimezone(REPORT_ZONE)
    count = sum(not p.simulated for p in s.positions)
    tiles = [_tile(
        value_label, _money(s.value),
        f"{count} position{'' if count == 1 else 's'}, valued {valued:%Y-%m-%d %H:%M}", "Holdings value",
    ), _tile(
        "Holdings after tax",
        _money(totals_for(
            s.report.valuation, s.report.instruments, s.report.history, s.symbols).liquidation_value_net),
        "What you would receive if you sold now",
    )]
    children = [_gain_split(s)]
    if s.frame is not None:
        result = s.result
        other = result.benchmark_gain_eur(s.benchmark)
        gap = None if other is None or result.gain_eur is None else result.gain_eur - other
        waiting = result.money_in_eur - result.net_purchases_eur
        tiles += [
            _tile("Money put in", _money(result.money_in_eur),
                  f"{_money(waiting)} from sales not reinvested" if waiting >= 0.005 else "New money only"),
            _tile("Gain", _money(result.gain_eur), "Before tax"),
            _tile("Gain after tax", _money(s.gains[1]["total"]), _if_sold(s)),
            _tile("Return on your money", _pct(result.money_return_pct),
                  f"{s.start + pd.Timedelta(days=1):%Y-%m-%d} to {result.end_date}"),
            _tile(f"Compared with {s.benchmark_name}", ("+" if gap and gap > 0 else "") + _money(gap),
                  f"Same money there: {_pct(result.benchmark_money_return_pct[s.benchmark])}",
                  "Compared with"),
        ]
        shown = s.frame.loc[s.start : s.end]
        money_in = perf.money_put_in(s.frame["purchases"], s.frame["sales"]).loc[s.start : s.end]
        fig = _figure("€", 380)
        fig.add_trace(_line(shown.index, shown["values"], "Holdings value", _PORTFOLIO, "€"))
        fig.add_trace(_line(money_in.index, money_in, "Money put in", _CONTEXT, "€", dash="dash"))
        children.append(_panel(
            "Value and money put in", _graph(fig),
        ))
    return [html.Div(tiles, className="tiles"), *children]


def _if_sold(s: Selection) -> str:
    """When the tax on open positions is assumed to be due."""
    if s.frame is None or s.end == s.frame.index[-1]:
        return "If you sold today"
    return f"If you sold on {s.end:%Y-%m-%d}"


def _before(amount: float | None) -> str:
    return f"{_money(amount)} before tax"


def _gain_tiles(s: Selection) -> list[html.Div]:
    """Realised and unrealised gain, always worded and ordered the same way."""
    before, after = s.gains
    return [
        _tile("Realised gain", _money(after["realized"]),
              ["From what you sold", html.Br(), _before(before["realized"])]),
        _tile("Unrealised gain" if s.from_first_purchase else "Change in unrealised gain",
              _money(after["unrealized"]),
              [f"On what you still own. {_if_sold(s)}", html.Br(), _before(before["unrealized"])]),
    ]


def _gain_split(s: Selection) -> html.Section:
    taxes = s.report.valuation.taxes
    before, after = s.gains
    duty = after["stamp_duty"]
    realized, unrealized = _gain_tiles(s)

    def sign(text: str) -> html.Div:
        return html.Div(text, className="sign")

    boxes = [
        realized, sign("+"), unrealized, sign("+"),
        _tile("Dividends", _money(after["dividends"]), _before(before["dividends"])),
        *([] if duty is None else [sign("−"), _tile("Stamp duty", _money(abs(duty)))]),
        sign("="), _tile("Gain after tax", _money(after["total"]), _before(before["total"])),
    ]
    gains = f"{taxes.capital_gains_tax_rate:.0%}"
    names = {
        "realized": f"Realised gain ({gains} tax)",
        "unrealized": f"{'Unrealised gain' if s.from_first_purchase else 'Change in unrealised gain'} ({gains} tax)",
        "dividends": f"Dividends ({taxes.dividends_tax_rate:.0%} tax, US ones also "
                     f"{taxes.us_dividend_withholding_rate:.0%})",
        "stamp_duty": f"Stamp duty ({taxes.stamp_duty_rate * 100:g}% of value a year)",
        "total": "Total",
    }
    rows = [{
        "item": name, "before": None if key == "stamp_duty" else before[key],
        "tax": None if before[key] is None or after[key] is None else after[key] - before[key],
        "after": after[key],
    } for key, name in names.items() if key != "stamp_duty" or duty is not None]
    return _panel(
        "What you keep after tax", html.Div(boxes, className="sum"),
        _table(
            [_column("Estimate", "item"), _column("Before tax €", "before", "signed"),
             _column("Tax €", "tax", "signed"), _column("After tax €", "after", "signed")],
            rows, style_data_conditional=[{"if": {"row_index": len(rows) - 1}, "fontWeight": 600}],
        ),
        note="Since your first purchase, without stamp duty." if s.frame is None else "",
    )


def _colored(key: str, columns: tuple[str, ...]) -> list[dict]:
    """Green for gains and red for losses, by the sign of one column."""
    return [
        {"if": {"filter_query": f"{{{key}}} {sign} 0", "column_id": column}, "color": color}
        for sign, color in ((">", _GAIN), ("<", _LOSS)) for column in columns
    ]


def _day(trade_date: str) -> str:
    return f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"


def _proceeds(trade: Transaction) -> float | None:
    if trade.price_eur is None or trade.commission_eur is None:
        return None
    return trade.quantity * trade.price_eur - trade.commission_eur


def _sales(s: Selection) -> list[dict]:
    """Sales in the range, newest first. Each one's tax is what it adds to its instrument's tax."""
    rate = s.report.valuation.taxes.capital_gains_tax_rate
    rows = []
    for symbol in s.symbols:
        total: float | None = 0.0
        for trade in s.report.transactions[symbol]:
            if trade.txn_type != "SELL":
                continue
            gain, previous = trade.realized_gain_eur, total
            total = None if gain is None or previous is None else previous + gain
            if s.frame is not None and not s.start < pd.Timestamp(trade.trade_date) <= s.end:
                continue
            rows.append({
                "date": _day(trade.trade_date), "instrument": _label(s.report, symbol),
                "quantity": trade.quantity, "proceeds": _proceeds(trade), "cost": trade.cost_eur, "gain": gain,
                "net": None if total is None else after_tax(total, rate) - after_tax(previous, rate),
                "pct": gain / trade.cost_eur * 100 if gain is not None and trade.cost_eur else None,
            })
    return sorted(rows, key=lambda row: row["date"], reverse=True)


def _realized(s: Selection) -> list:
    sales = _sales(s)
    won = sum((row["gain"] or 0) > 0 for row in sales)
    children = [html.Div([
        *_gain_tiles(s), _tile("Number of sales", str(len(sales)), f"{won} made a profit" if sales else ""),
    ], className="tiles")]
    if s.frame is None:
        children.append(_no_history(s))
    else:
        lines = perf.growth(s.parts.after_tax, s.start, s.end)
        fig = _figure("€")
        fig.add_trace(_line(lines.index, lines["realized"], "Realised", _PORTFOLIO, "€"))
        fig.add_trace(_line(lines.index, lines["unrealized"], "Unrealised", _CONTEXT, "€", dash="dash"))
        children.append(_panel("Realised and unrealised gain over time", _graph(fig), note="After tax."))
    if not sales:
        return [*children, _panel("No sales in this selection", html.P(
            "You have not sold any of the selected instruments in this range, so nothing is realised."))]
    if s.frame is not None:
        periods = s.periods()
        amounts = [
            s.parts.change(pd.Timestamp(p.start_date), pd.Timestamp(p.end_date))[1]["realized"] for p in periods
        ]
        bars = _figure("€", 280)
        bars.add_trace(go.Bar(
            x=[p.label + ("" if p.complete else " *") for p in periods], y=amounts, marker_color=_PORTFOLIO,
            customdata=_hover(amounts, "€"), hovertemplate="%{customdata}<extra></extra>",
        ))
        bars.update_xaxes(type="category", nticks=14)
        children.append(_panel("Realised gain by period", _graph(bars), note="After tax. * Incomplete period."))
    children.append(_panel("Sales", _table([
        _column("Date", "date"), _column("Instrument", "instrument"), _column("Quantity", "quantity", "number", 4),
        _column("Proceeds €", "proceeds", "number"), _column("Cost €", "cost", "number"),
        _column("Realised before tax €", "gain", "signed"), _column("Realised after tax €", "net", "signed"),
        _column("Before tax %", "pct", "signed"),
    ], sales, page=15, style_data_conditional=_colored("gain", ("instrument", "gain", "net", "pct")))))
    return children


def _holdings(s: Selection) -> list:
    total = s.report.valuation.totals.market_value
    taxes = s.report.valuation.taxes
    rate = taxes.capital_gains_tax_rate
    rows = [{
        "id": p.symbol + ("†" if p.simulated else ""),
        "symbol": p.symbol + (" †" if p.simulated else ""), "name": p.name, "class": p.asset_class,
        "currency": p.currency, "quantity": p.quantity, "cost": p.position.avg_cost_basis,
        "price": p.current_price, "value": p.market_value, "weight": p.weight_pct(total),
        "gain": p.gain_loss, "gain_pct": p.gain_loss_pct, "gain_net": after_tax(p.gain_loss, rate),
        "realized_net": None if p.simulated else after_tax(p.realized_capital_gain, rate), "income": p.dividends_received,
        "quoted": "" if p.quote_at is None else f"{p.quote_at.astimezone(REPORT_ZONE):%Y-%m-%d %H:%M}",
    } for p in sorted(s.positions, key=lambda p: -(p.market_value or 0))]
    columns = [
        _column("Symbol", "symbol"), _column("Name", "name"),
        _column("Value €", "value", "number"), _column("Weight %", "weight", "number"),
        _column("Unrealised €", "gain", "signed"), _column("Unrealised %", "gain_pct", "signed"),
        _column("Unrealised after tax €", "gain_net", "signed"),
        _column("Realised after tax €", "realized_net", "signed"),
        _column("Quantity", "quantity", "number", 4), _column("Avg cost €", "cost", "number"),
        _column("Price €", "price", "number"), _column("Est. dividends €", "income", "number"),
        _column("Class", "class"), _column("Currency", "currency"), _column("Quote time", "quoted"),
    ]
    closed = sorted(set(s.symbols) - {p.symbol for p in s.positions if not p.simulated})
    since = "Gains count from your first purchase, whatever range is selected."
    offset = (" Losses reduce the tax on other gains, so the total after tax can be higher than the sum of "
              "these rows." if taxes.offset_losses else "")
    return [
        _panel(
            "Open positions",
            _table(columns, rows, id="holdings", filter_action="native",
                   filter_options={"case": "insensitive"},
                   style_data_conditional=[
                       *_colored("gain", ("symbol", "name", "gain", "gain_pct", "gain_net")),
                       *_colored("realized_net", ("realized_net",)),
                   ]),
            hint="Open holdings",
            note="Type in the row under the headings to search, for example > 1000. "
                 "Select a row for its transactions. Weights use the whole portfolio. "
                 f"{since}{offset}",
        ),
        *([_sold_positions(s, closed, since)] if closed else []),
        html.Div([
            html.Label("Instrument detail: green is gaining, red is losing, black is no longer held",
                       className="caption muted"),
            dcc.Dropdown(
                [_instrument_option(s.report, x)
                 for x in [*(r["symbol"] for r in rows if "†" not in r["symbol"]), *closed]],
                id="detail-symbol", placeholder="Choose an instrument",
            ),
        ], style={"marginTop": 16}),
        html.Div(id="detail"),
    ]


def _sold_positions(s: Selection, symbols: list[str], note: str) -> html.Section:
    valuation, rows = s.report.valuation, []
    for symbol in symbols:
        sales = [t for t in s.report.transactions[symbol] if t.txn_type == "SELL"]
        costs, proceeds = [t.cost_eur for t in sales], [_proceeds(t) for t in sales]
        gain, income = valuation.realized_by_symbol[symbol], valuation.dividends_by_year[symbol]
        item = s.report.instruments[symbol]
        rows.append({
            "symbol": symbol, "name": item.name, "class": item.asset_class, "sold": _day(sales[-1].trade_date),
            "cost": None if None in costs else sum(costs),
            "proceeds": None if None in proceeds else sum(proceeds), "gain": gain,
            "net": after_tax(gain, valuation.taxes.capital_gains_tax_rate),
            "income": None if income is None else sum(income.values()),
        })
    rows.sort(key=lambda row: row["sold"], reverse=True)
    return _panel("Sold positions", _table([
        _column("Symbol", "symbol"), _column("Name", "name"), _column("Class", "class"),
        _column("Last sale", "sold"), _column("Cost €", "cost", "number"),
        _column("Proceeds €", "proceeds", "number"), _column("Realised before tax €", "gain", "signed"),
        _column("Realised after tax €", "net", "signed"), _column("Est. dividends €", "income", "number"),
    ], rows, style_data_conditional=_colored("gain", ("symbol", "name", "gain", "net"))), note=note)


def _label(report: PortfolioReport, symbol: str) -> str:
    name = report.instruments[symbol].name
    return f"{symbol} · {name}" if name else symbol


def _instrument_option(report: PortfolioReport, symbol: str) -> dict:
    """A menu entry coloured by result. The text says the same, so colour is not the only sign."""
    position = next(
        (p for p in report.valuation.positions if p.symbol == symbol and not p.simulated), None)
    gain = position.gain_loss if position else None
    state = "sold" if position is None else "no price" if gain is None else _pct(position.gain_loss_pct)
    color = _GAIN if gain and gain > 0 else _LOSS if gain and gain < 0 else _INK
    text = f"{_label(report, symbol)} · {state}"
    return {"label": html.Span(text, style={"color": color}), "value": symbol, "search": text}


def _detail(report: PortfolioReport, symbol: str) -> html.Section:
    valuation = report.valuation
    position = next((p for p in valuation.positions if p.symbol == symbol and not p.simulated), None)
    income = valuation.dividends_by_year.get(symbol)
    rate = valuation.taxes.capital_gains_tax_rate
    realized, unrealized = valuation.realized_by_symbol[symbol], position.gain_loss if position else 0.0
    tiles = [
        _tile("Quantity", f"{position.quantity:,.4f}".rstrip("0").rstrip(".") if position else "0"),
        _tile("Market value", _money(position.market_value if position else 0.0)),
        _tile("Realised gain", _money(after_tax(realized, rate)), _before(realized)),
        _tile("Unrealised gain", _money(after_tax(unrealized, rate)), _before(unrealized)),
        _tile("Estimated dividends", _money(None if income is None else sum(income.values()))),
    ]
    trades = [{
        "date": _day(t.trade_date), "type": t.txn_type,
        "quantity": t.quantity, "price": t.price_eur, "fees": t.commission_eur,
        "realized": t.realized_gain_eur, "note": t.fx_issue or "",
    } for t in report.transactions[symbol]]
    parts = [html.Div(tiles, className="tiles")]
    if report.history.data is not None:
        values = report.history.data.by_symbol.values[symbol]
        # Only the days it was held. A break between two holding periods stays blank.
        held = values.where(values > 0)
        held = held.loc[held.first_valid_index() : held.last_valid_index()]
        fig = _figure("€", 260)
        fig.add_trace(_line(held.index, held, "Holding value", _PORTFOLIO, "€"))
        fig.update_layout(showlegend=False)
        parts += [html.Div("Value while you held it", className="muted", style={"marginTop": 16}), _graph(fig)]
    parts.append(_table([
        _column("Trade date", "date"), _column("Type", "type"), _column("Quantity", "quantity", "number", 4),
        _column("Price €", "price", "number"), _column("Fees €", "fees", "number"),
        _column("Realised before tax €", "realized", "signed"), _column("Note", "note"),
    ], trades, style_data_conditional=_colored("realized", ("realized",))))
    return _panel(_label(report, symbol), *parts)


def _performance(s: Selection) -> list:
    if s.frame is None:
        return [_no_history(s)]
    periods = s.periods()
    money = s.unit == "€"
    curve = _figure("€")
    gains = perf.gain_comparison(
        s.frame, s.report.history.data.benchmark_prices[s.benchmark], s.start, s.end)
    curve.add_trace(_line(gains.index, gains["portfolio"], "Your gain", _PORTFOLIO, "€"))
    curve.add_trace(_line(
        gains.index, gains["benchmark"], f"Same money in {s.benchmark_name}", _BENCHMARK, "€"))

    bars = _figure(s.unit)
    labels = [p.label + ("" if p.complete else " *") for p in periods]
    series = [
        ("Portfolio", _PORTFOLIO, [p.gain_eur if money else p.money_return_pct for p in periods]),
        (s.benchmark_name, _BENCHMARK, [
            p.benchmark_gain_eur(s.benchmark) if money else p.benchmark_money_return_pct[s.benchmark]
            for p in periods
        ]),
    ]
    for name, color, amounts in series:
        bars.add_trace(go.Bar(
            x=labels, y=amounts, name=name, marker=dict(color=color, line=dict(color="white", width=1)),
            customdata=[
                [p.start_date, p.end_date, text]
                for p, text in zip(periods, _hover(amounts, s.unit), strict=True)
            ],
            hovertemplate=f"%{{customdata[2]}}<extra>{name}</extra>",
        ))
    bars.update_xaxes(type="category", nticks=14)

    rows = [{
        "period": p.label + ("" if p.complete else " *"), "start": p.start_value_eur,
        "end": p.end_value_eur, "bought": p.purchases_eur, "sold": p.sales_eur, "income": p.income_eur, "gain": p.gain_eur,
        "return": p.money_return_pct, "benchmark": p.benchmark_money_return_pct[s.benchmark],
        "gap": None if p.money_return_pct is None or p.benchmark_money_return_pct[s.benchmark] is None
        else p.money_return_pct - p.benchmark_money_return_pct[s.benchmark],
    } for p in reversed(periods)]
    parts = perf.contributions(s.report.history.data.by_symbol.select(s.symbols), s.start, s.end)
    movers = [{
        "symbol": c.symbol, "gain": c.gain_eur, "price": c.price_eur, "fx": c.fx_eur, "income": c.income_eur,
    } for c in parts]
    return [
        html.Div([
            _panel(f"Your gain compared with {s.benchmark_name}", _graph(curve), hint="Your gain"),
            _panel("Gain by period" if money else "Return by period", _graph(bars, id="period-bars"),
                   note="* Incomplete period. Select a bar to zoom into it."),
        ], className="pair"),
        _heatmap(s),
        _panel("Period results", _table([
            _column("Period", "period"), _column("Opening value €", "start", "number"),
            _column("Closing value €", "end", "number"), _column("Bought €", "bought", "number"),
            _column("Sold €", "sold", "number"),
            _column("Income €", "income", "number"), _column("Gain €", "gain", "signed"),
            _column("Return %", "return", "signed"), _column(f"{s.benchmark_name} %", "benchmark", "signed"),
            _column("Gap (points)", "gap", "signed"),
        ], rows, page=15)),
        _panel("Contribution by instrument", _table([
            _column("Symbol", "symbol"), _column("Gain €", "gain", "signed"),
            _column("Price and trading €", "price", "signed"), _column("Exchange rates €", "fx", "signed"),
            _column("Income €", "income", "number"),
        ], movers), note="Price and trading includes execution prices and recorded fees."),
    ]


def _heatmap(s: Selection) -> html.Section:
    grid: dict[int, list[float | None]] = {}
    notes: dict[int, list[str]] = {}
    for p in s.periods("Monthly"):
        end = pd.Timestamp(p.end_date)
        grid.setdefault(end.year, [None] * 12)[end.month - 1] = p.money_return_pct
        notes.setdefault(end.year, [""] * 12)[end.month - 1] = (
            "n/a" if p.money_return_pct is None else f"{p.money_return_pct:+.1f}{'' if p.complete else '*'}"
        )
    years = sorted(grid, reverse=True)
    sizes = sorted(abs(v) for row in grid.values() for v in row if v is not None)
    # One exceptional month should not wash out every other cell.
    limit = max(sizes[int(len(sizes) * 0.9)] if sizes else 1, 1)
    fig = _figure("%", 90 + 34 * len(years))
    fig.add_trace(go.Heatmap(
        z=[grid[y] for y in years], x=_MONTHS, y=[str(y) for y in years], text=[notes[y] for y in years],
        texttemplate="%{text}", zmid=0, zmin=-limit, zmax=limit, xgap=2, ygap=2, showscale=False,
        colorscale=[[0, "#dd9b70"], [0.5, _NEUTRAL], [1, "#7fb0e0"]], textfont=dict(color=_INK),
        hovertemplate="%{x} %{y}: %{text}%<extra></extra>",
    ))
    fig.update_layout(hovermode="closest")
    fig.update_yaxes(type="category", ticksuffix="", autorange="reversed", showgrid=False)
    fig.update_xaxes(side="top")
    return _panel("Monthly returns, %", _graph(fig), note="* Incomplete month or cut by the selected range.")


def _allocation(s: Selection) -> list:
    groups = build_allocations(s.positions, s.value)
    if groups is None:
        return [_panel("Allocation unavailable", html.P("Every selected holding needs a price first."))]
    if not groups:
        return [_panel("Allocation", html.P("No open positions in this selection."))]
    money = s.unit == "€"
    ranked = sorted((p.market_value for p in s.positions), reverse=True)
    known = {
        key: 100 - sum(r.weight_pct for r in rows if r.category == "Unknown") for key, rows in groups.items()
    }
    panels = []
    for key, title in (("asset_class", "Asset class"), ("sector", "Sector"),
                       ("country", "Country"), ("currency", "Listing currency")):
        rows = list(reversed(groups[key]))
        amounts = [r.market_value_eur if money else r.weight_pct for r in rows]
        fig = _figure(s.unit, 90 + 28 * len(rows))
        fig.add_trace(go.Bar(
            x=amounts, y=[r.category for r in rows], orientation="h",
            marker_color=[_CONTEXT if r.category == "Unknown" else _PORTFOLIO for r in rows],
            text=[_money(a, 0) if money else f"{a:.1f}%" for a in amounts], textposition="outside",
            textfont=dict(color=_INK), cliponaxis=False,
            hovertemplate="%{y}: %{text}<extra></extra>",
        ))
        fig.update_layout(hovermode="closest", margin=dict(l=20, r=70, t=10, b=30))
        fig.update_xaxes(visible=False)
        fig.update_yaxes(tickprefix="", ticksuffix="  ", tickformat="", showgrid=False)
        panels.append(_panel(title, _graph(fig), note=f"{known[key]:.1f}% of value identified."))
    return [
        html.Div([
            _tile("Top five positions", f"{sum(ranked[:5]) / s.value * 100:.1f}%", "Share of selected value"),
            _tile("Largest position", f"{ranked[0] / s.value * 100:.1f}%"),
            _tile("Country identified", f"{known['country']:.1f}%", "From each fund's largest holdings"),
        ], className="tiles"),
        html.Div(panels, className="pair"),
    ]


def _dividends(s: Selection) -> list:
    if s.frame is None:
        return [_no_history(s)]
    data = s.report.history.data
    real = {p.symbol: p.market_value for p in s.positions if not p.simulated}
    summary = perf.dividend_summary(
        data.by_symbol.select(s.symbols), data.benchmark_prices, data.sessions,
        s.start, s.end, s.resolution, real,
        {x: s.report.valuation.taxes.dividend_share_kept(s.report.instruments[x].country) for x in s.symbols},
    )
    missing = ", ".join(summary.unavailable)
    about = _panel(
        "Only dividends paid out to you",
        html.P("ETFs that reinvest their dividends (accumulating ETFs) pay you nothing, so they are not "
               "counted here. Amounts are worked out from the shares you held, before tax."),
        *([html.P(f"No dividend data for {missing}. The amounts below leave "
                  f"{'it' if len(summary.unavailable) == 1 else 'them'} out.", className="error")]
          if missing else []),
    )

    def after_tax(net: float | None) -> str:
        return "Needs 12 months of history" if net is None else f"About {_money(net)} after tax"

    if summary.range_eur is None:
        return [about]
    year = summary.last_year_eur
    tiles = html.Div([
        _tile("Dividends in this range", _money(summary.range_eur), after_tax(summary.range_net_eur)),
        _tile("Last 12 months", _money(year), after_tax(summary.last_year_net_eur)),
        _tile("Average per month", _money(None if year is None else year / 12),
              "" if year is None else "Over the last 12 months"),
        _tile("Yield on current value", "n/a" if summary.yield_pct is None else f"{summary.yield_pct:.2f}%",
              "" if year is None else "Open positions, last 12 months"),
    ], className="tiles")
    if not summary.payments:
        return [about, tiles, _panel("No dividends in this selection", html.P(
            "Nothing you selected paid a cash dividend while you held it."))]

    bars = _figure("€", 300)
    amounts = [p.income_eur for p in summary.periods]
    bars.add_trace(go.Bar(
        x=[p.label + ("" if p.complete else " *") for p in summary.periods], y=amounts,
        marker_color=_PORTFOLIO, customdata=_hover(amounts, "€"),
        hovertemplate="%{customdata}<extra></extra>",
    ))
    bars.update_yaxes(tickformat=",.2f" if max(amounts) < 5 else ",.0f")
    bars.update_xaxes(type="category", nticks=14)
    rows = [{"month": month, "instrument": _label(s.report, symbol), "amount": amount}
            for month, symbol, amount in summary.payments]
    return [
        about, tiles, _dividend_calendar(summary.months),
        _panel("Dividends by period", _graph(bars), note="* Incomplete period."),
        _panel("By month and instrument", _table([
            _column("Month", "month"), _column("Instrument", "instrument"),
            _column("Amount €", "amount", "number"),
        ], rows, page=15)),
    ]


def _dividend_calendar(months: list[perf.PeriodResult]) -> html.Section:
    grid: dict[int, list[float | None]] = {}
    cells: dict[int, list[str]] = {}
    hover: dict[int, list[str]] = {}
    for p in months:
        end, amount = pd.Timestamp(p.end_date), p.income_eur
        mark = "" if p.complete else "*"
        shown = "–" if not amount else "<0.1" if amount < 0.05 else f"{amount:,.1f}"
        grid.setdefault(end.year, [None] * 12)[end.month - 1] = amount
        cells.setdefault(end.year, [""] * 12)[end.month - 1] = shown + mark
        hover.setdefault(end.year, [""] * 12)[end.month - 1] = _money(amount) + mark
    years = sorted(grid, reverse=True)
    fig = _figure("€", 90 + 34 * len(years))
    fig.add_trace(go.Heatmap(
        z=[grid[y] for y in years], x=_MONTHS, y=[str(y) for y in years], text=[cells[y] for y in years],
        customdata=[hover[y] for y in years], texttemplate="%{text}", zmin=0, xgap=2, ygap=2,
        showscale=False, colorscale=[[0, _NEUTRAL], [1, "#7fb0e0"]], textfont=dict(color=_INK),
        hovertemplate="%{x} %{y}: %{customdata}<extra></extra>", hoverongaps=False,
    ))
    fig.update_layout(hovermode="closest")
    fig.update_yaxes(type="category", tickprefix="", tickformat="", autorange="reversed", showgrid=False)
    fig.update_xaxes(side="top")
    return _panel("Dividend calendar, €", _graph(fig),
                  note="– No dividend. * Incomplete month or cut by the selected range.")


def _charge_share(fund: FundCharge, gain: float | None) -> float | None:
    """Charges as a share of what the fund earned before them. Needs a rate for every day held."""
    cost = fund.since_purchase_eur
    if gain is None or cost is None or fund.missing_days or gain <= 0:
        return None
    return cost / (gain + cost) * 100


def _etf_charges(s: Selection) -> list:
    report = s.report
    funds = {x for x in s.symbols if report.instruments[x].asset_class in FUND_CLASSES}
    values = report.history.data.by_symbol.values if report.history.data else None
    day = report.valuation.as_of.astimezone(REPORT_ZONE).date()
    real = [p for p in s.positions if not p.simulated]
    summary = calculate_charges(real, report.rates, day, values, funds)
    if not summary.funds:
        return [_panel("ETF charges", html.P("No ETFs in this selection."))]
    tiles = [
        _tile("Estimated per year", _money(summary.annual_estimate_eur), "Already included in prices"),
        _tile("Average rate", "n/a" if summary.weighted_rate_pct is None else f"{summary.weighted_rate_pct:.2f}%",
              "Per year, over ETFs with known rates"),
        _tile("Coverage", "n/a" if summary.coverage_pct is None else f"{summary.coverage_pct:.1f}%",
              "Share of ETF value with a known rate"),
    ]
    in_range: dict[str, float | None] = {}
    gains: dict[str, float | None] = {}
    children = []
    if s.frame is not None:
        history = report.history.data.by_symbol.select(sorted(funds))
        first, last = s.frame.index[0] - pd.Timedelta(days=1), s.frame.index[-1]
        gains = {c.symbol: c.gain_eur for c in perf.contributions(history, first, last)}
        total = None if None in gains.values() else sum(gains.values())
        tiles.append(_tile("Gain from these ETFs", _money(total),
                           f"After {_money(summary.since_purchase_eur)} in charges"))
        days = slice(s.start + pd.Timedelta(days=1), s.end)
        daily = pd.DataFrame({x: cost_by_day(values[x], report.rates[x]).loc[days] for x in sorted(funds)})
        in_range = {x: float(daily[x].sum()) if report.rates[x] else None for x in daily}
        cost = daily.sum(axis=1).groupby(daily.index.to_period(perf.RESOLUTIONS[s.resolution])).sum()
        tiles.append(_tile("Selected period", _money(float(daily.sum().sum())),
                           f"{s.result.start_date} to {s.result.end_date}"))
        fig = _figure("€", 280)
        fig.update_yaxes(tickformat=",.2f")
        fig.add_trace(go.Bar(
            x=[str(p) for p in cost.index], y=cost, marker_color=_PORTFOLIO,
            customdata=_hover(cost, "€"), hovertemplate="%{customdata}<extra></extra>",
        ))
        fig.update_xaxes(type="category", nticks=14)
        children.append(_panel("Estimated charges by period", _graph(fig),
                               note="Includes only days with a known rate."))
    rows = [{
        "fund": _label(report, f.symbol), "rate": f.rate.annual_pct if f.rate else None,
        "type": f.rate.rate_type if f.rate else "Unknown", "value": f.value_eur,
        "annual": f.annual_estimate_eur, "gain": gains.get(f.symbol),
        "share": _charge_share(f, gains.get(f.symbol)), "range": in_range.get(f.symbol), "since": f.since_purchase_eur,
        "effective": "" if f.rate is None else str(f.rate.effective_from or "Not stated"),
        "checked": "" if f.rate is None else str(f.rate.checked or "Not stated"),
        "source": f.rate.source if f.rate else "",
        "basis": "Unknown rate" if f.rate is None else "Today's rate for all dates" if f.projected
        else f"{f.missing_days} days without a rate" if f.missing_days else "Dated rates",
    } for f in summary.funds]
    return [
        _panel("Already included in your ETF values", html.P(
            "ETFs take these charges out of their price a little every day. Your holdings value, gains and "
            "returns are therefore already after charges. The amounts below show what you pay, "
            "not an extra cost to subtract."
        )),
        html.Div(tiles, className="tiles"), *children,
        _panel("ETFs", _table([
            _column("ETF", "fund"), _column("Annual rate %", "rate", "number"), _column("Rate type", "type"),
            _column("Value €", "value", "number"), _column("Per year €", "annual", "number"),
            _column("Gain €", "gain", "signed"),
            _column("Charges so far €", "since", "number"), _column("Charges % of gain", "share", "number"),
            _column("Selected period €", "range", "number"),
            _column("Basis", "basis"), _column("Effective from", "effective"),
            _column("Last checked", "checked"), _column("Source", "source"),
        ], rows), note="Shares you hold directly have no such charge. Other investment funds, if you hold any, are listed too."),
    ]


_VIEWS = dict(zip(_TABS, (_overview, _holdings, _performance, _realized, _allocation, _dividends, _etf_charges), strict=True))


# Page and callbacks


def _select(
    report: PortfolioReport, name: str, custom: tuple[str | None, str | None], resolution: str,
    benchmark: str, unit: str, classes: list[str], currencies: list[str], instruments: list[str],
) -> Selection:
    symbols = [
        symbol for symbol, item in report.instruments.items()
        if (not classes or item.asset_class in classes)
        and (not currencies or item.currency in currencies)
        and (not instruments or symbol in instruments)
    ]
    frame = start = end = None
    data = report.history.data
    if data is not None and symbols:
        frame = perf.daily_frame(data.by_symbol.select(symbols))
        # A filtered selection starts with its own first purchase, not the portfolio's.
        frame = frame.loc[frame["purchases"].gt(0).idxmax() :]
        opening, end = frame.index[0] - pd.Timedelta(days=1), frame.index[-1]
        if name == "Custom":
            # The first selected day counts in full, so the range opens at the previous close.
            start = pd.Timestamp(custom[0]) - pd.Timedelta(days=1) if custom[0] else opening
            end = min(pd.Timestamp(custom[1]), end) if custom[1] else end
        else:
            start = perf.range_start(name, frame, data.sessions)
        start = min(max(start if start is not None else opening, opening), end - pd.Timedelta(days=1))
    filtered = bool(classes or currencies or instruments)
    return Selection(report, symbols, filtered, frame, start, end, resolution, benchmark, unit)


def _header(report: PortfolioReport, error: str = "") -> list:
    issues = [*report.notices, *report.issues]
    unassigned = len(report.valuation.unassigned_symbols)
    if unassigned:
        issues = [*issues, f"Excluded {unassigned} symbol row(s) without a transaction."]
    children = [html.Div(freshness_line(report.freshness), className="muted")]
    if report.valuation.simulated:
        children.append(html.Div("† Simulated purchase. History and returns exclude it.", className="muted"))
    if error:
        children.append(html.Div(error, className="error", role="alert"))
    if issues:
        children.append(html.Details([
            html.Summary(f"{len(issues)} data note{'s' if len(issues) > 1 else ''}"),
            html.Ul([html.Li(issue) for issue in issues]),
        ], className="warnings panel"))
    return children


def _field(label: str, control, wide: bool = False) -> html.Div:
    return html.Div([html.Div(_hint(label), className="caption"), control], className="wide" if wide else None)


def _filters(report: PortfolioReport) -> html.Div:
    items = report.instruments
    multi = dict(multi=True, placeholder="All")
    return html.Div([
        _field("Range", dcc.Dropdown([*perf.RANGES, "Custom"], "All", id="range", clearable=False)),
        _field("Custom dates", dcc.DatePickerRange(
            id="dates", display_format="YYYY-MM-DD", first_day_of_week=1, minimum_nights=0)),
        _field("Resolution", dcc.Dropdown(list(perf.RESOLUTIONS), "Monthly", id="resolution", clearable=False)),
        _field("Benchmark", dcc.Dropdown(
            [{"label": name, "value": key} for key, (name, _) in BENCHMARK_TICKERS.items()],
            "msci_world", id="benchmark", clearable=False)),
        _field("Unit", dcc.Dropdown(["€", "%"], "%", id="unit", clearable=False)),
        _field("Asset class", dcc.Dropdown(sorted({i.asset_class for i in items.values()}), id="classes", **multi)),
        _field("Listing currency", dcc.Dropdown(sorted({i.currency for i in items.values()}), id="currencies", **multi)),
        _field("Instrument", dcc.Dropdown(
            [{"label": _label(report, x), "value": x} for x in sorted(items)], id="instruments", **multi), wide=True),
    ], className="filters panel")


def _status(report: PortfolioReport) -> str:
    return {"complete": "Complete", "partial": "Partial: see data notes", "failed": "Failed"}[report.status]


def _upload(*children, className: str) -> dcc.Upload:
    # assets/upload.js sends files dropped anywhere on the page here.
    return dcc.Upload(html.Div(children), id="upload", className=className, className_active="dropping", style={}, style_active={}, style_reject={})


def _start_page() -> html.Div:
    return html.Div([
        html.Header(html.H1("InvestmentTracker")),
        _upload(
            html.Strong("Drag your portfolio CSV here"), html.Br(), "or click to choose the file",
            className="dropzone panel",
        ),
        html.P([
            "To get the file, open your portfolio on Yahoo Finance in a browser and choose Export. ",
            "It stays on this computer. Only the ticker symbols are sent to Yahoo Finance, to get prices.",
        ], className="muted"),
    ])


def _problem(exc: Exception) -> str:
    return str(exc) if isinstance(exc, (ValueError, OSError)) else type(exc).__name__


def create_app(
    report: PortfolioReport | None, load: Callable[..., PortfolioReport],
    update: str | None = None, mode: str | None = None,
) -> Dash:
    """Without a report, the page asks for a CSV. Added files load with the given mode."""
    app = Dash(__name__, title="InvestmentTracker", update_title=None, suppress_callback_exceptions=True)
    current = {"report": report}
    loading = threading.Lock()

    @app.server.before_request
    def local_only() -> None:
        # A website that points its own domain at this computer must not read the portfolio.
        if request.host.rsplit(":", 1)[0] not in {"127.0.0.1", "localhost"}:
            abort(403)
        # Nor may another website send a file or start a refresh.
        origin = request.headers.get("Origin")
        if origin and origin != request.host_url.rstrip("/"):
            abort(403)

    def layout() -> html.Main:
        return html.Main([
            html.Div([
                html.Div(className="spinner"),
                html.Strong("Updating the page with your CSV"),
                html.Div("Checking the file and getting prices. A new portfolio can take about 30 seconds."),
            ], id="busy", className="busy", hidden=True, role="status"),
            html.Div(id="upload-note", role="status"),
            html.Div(page(), id="page"),
        ])

    def page() -> html.Div:
        report = current["report"]
        if report is None:
            return _start_page()
        return html.Div([
            html.Header([
                html.H1("Portfolio" if report.alias == "default" else f"Portfolio · {report.alias}"),
                html.Span(_status(report), id="status", className="status"),
                html.Div([
                    _upload("Drag a new CSV here or click to choose", className="droptarget"),
                    html.Button("Refresh now", id="refresh", className="action"),
                ], className="actions"),
            ]),
            html.Div(_header(report), id="notes"),
            *([html.Div([
                f"Version {update.removeprefix('v')} is available. You have {version('investment-tracker')}. ",
                html.A("Read the release notes", href=release_url(update), target="_blank", rel="noreferrer"),
            ], className="muted")] if update else []),
            _filters(report),
            dcc.Tabs(id="tab", value="Overview", colors={"primary": _PORTFOLIO, "border": _LINE, "background": "#f5f7fa"}, children=[dcc.Tab(label=t, value=t) for t in _TABS]),
            dcc.Loading(html.Div(id="content"), delay_show=400),
            dcc.Store(id="version"),
        ])

    app.layout = layout

    @app.callback(
        Output("page", "children"), Output("upload-note", "children"), Output("upload", "contents"),
        Input("upload", "contents"), State("upload", "filename"), prevent_initial_call=True,
        running=[(Output("busy", "hidden"), False, True)],
    )
    def add_csv(contents: str | None, filename: str):
        if not contents:
            return no_update, no_update, no_update
        try:
            with loading:
                current["report"] = load(mode, base64.b64decode(contents.partition(",")[2]))
        except Exception as exc:
            kept = " The previous report is unchanged." if current["report"] else ""
            message = html.Div(f"{filename} was not loaded. {_problem(exc)}{kept}", className="error")
            # Clearing the contents lets the same file be tried again.
            return no_update, message, None
        return page(), html.Div(f"Now showing {filename}.", className="muted"), None

    @app.callback(
        Output("version", "data"), Output("notes", "children"), Output("status", "children"),
        Input("refresh", "n_clicks"), prevent_initial_call=True,
        running=[(Output("refresh", "disabled"), True, False),
                 (Output("refresh", "children"), "Refreshing…", "Refresh now")],
    )
    def refresh(clicks: int):
        if not loading.acquire(blocking=False):
            return no_update, no_update, no_update
        try:
            fresh = load("refresh")
            current["report"] = fresh
        except Exception as exc:
            return no_update, _header(
                current["report"], f"Refresh failed. Showing the previous report. {_problem(exc)}"
            ), no_update
        finally:
            loading.release()
        return clicks, _header(fresh), _status(fresh)

    @app.callback(
        Output("content", "children"),
        Input("tab", "value"), Input("range", "value"), Input("dates", "start_date"),
        Input("dates", "end_date"), Input("resolution", "value"), Input("benchmark", "value"),
        Input("unit", "value"), Input("classes", "value"), Input("currencies", "value"),
        Input("instruments", "value"), Input("version", "data"),
    )
    def render(tab, name, first, last, resolution, benchmark, unit, classes, currencies, instruments, _):
        selection = _select(
            current["report"], name, (first, last), resolution, benchmark, unit,
            classes or [], currencies or [], instruments or [],
        )
        if not selection.symbols:
            return _panel("Nothing selected", html.P("No instrument matches every filter."))
        return _VIEWS[tab](selection)

    @app.callback(
        Output("range", "value"), Output("dates", "start_date"), Output("dates", "end_date"),
        Output("resolution", "value"),
        Input("dates", "start_date"), Input("dates", "end_date"), Input("period-bars", "clickData"),
        State("resolution", "value"), prevent_initial_call=True,
    )
    def choose_dates(first, last, clicked, resolution):
        if ctx.triggered_id == "period-bars":
            if not clicked:
                return no_update, no_update, no_update, no_update
            opening, end = clicked["points"][0]["customdata"][:2]
            first = (pd.Timestamp(opening) + pd.Timedelta(days=1)).date().isoformat()
            return "Custom", first, end, _FINER[resolution]
        return ("Custom" if first or last else no_update), no_update, no_update, no_update

    @app.callback(
        Output("detail-symbol", "value"), Input("holdings", "active_cell"), prevent_initial_call=True
    )
    def pick_row(cell):
        row = (cell or {}).get("row_id")
        return row if row in current["report"].instruments else no_update

    @app.callback(Output("detail", "children"), Input("detail-symbol", "value"), State("version", "data"))
    def show_detail(symbol, _):
        report = current["report"]
        return _detail(report, symbol) if symbol in report.instruments else None

    return app


def _reserve_port(port: int | None) -> socket.socket:
    """Claim the address before loading, so the browser never opens another program's page."""
    for candidate in [port] if port is not None else range(_FIRST_PORT, _FIRST_PORT + 20):
        try:
            return socket.create_server(("127.0.0.1", candidate))
        except OSError:
            continue
    raise ValueError(
        f"Port {port} is not available. Choose another with --port." if port is not None
        else "No local port is available for the dashboard. Choose one with --port."
    )


def serve(
    load: Callable[..., PortfolioReport], *, initial_mode: str | None, port: int | None,
    open_browser: bool, update: str | None = None,
) -> None:
    with _reserve_port(port) as listener:
        print("Loading your portfolio. The first time can take about 30 seconds.", file=sys.stderr)
        try:
            report = load(initial_mode)
        except NoPortfolioError:
            report = None
        app = create_app(report, load, update, initial_mode)
        logging.getLogger("werkzeug").setLevel(logging.ERROR)
        number = listener.getsockname()[1]
        server = make_server("127.0.0.1", number, app.server, threaded=True, fd=listener.fileno())
        address = f"http://127.0.0.1:{number}"
        opened = open_browser and webbrowser.open(address)
        if report is None:
            print("No portfolio CSV found. Drag one onto the page to start.", file=sys.stderr)
        print(
            f"Your dashboard is {'open in your browser' if opened else 'ready'}: {address}\n"
            "Keep this window open while you use it. Press Ctrl+C to stop.", file=sys.stderr,
        )
        server.serve_forever()
