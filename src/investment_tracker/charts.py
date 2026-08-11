import pandas as pd
import plotly.graph_objects as go

from investment_tracker.history import BENCHMARK_TICKERS

# Validated dark-mode categorical palette (see dataviz skill reference
# palette) — fixed order, assigned by entity identity, never cycled.
_DARK_SURFACE = "#1a1a19"
_TEXT_PRIMARY = "#ffffff"
_TEXT_SECONDARY = "#c3c2b7"
_GRID = "#3a3a37"
_CATEGORICAL = [
    "#3987e5",  # blue
    "#d95926",  # orange
    "#199e70",  # aqua
    "#c98500",  # yellow
    "#d55181",  # magenta
    "#008300",  # green
    "#9085e9",  # violet
    "#e66767",  # red
]
_INVESTED_CAPITAL_COLOR = "#8a8a86"  # muted gray, baseline reference not a series
_OTHER_COLOR = "#6b6b67"

_LAYOUT_DEFAULTS = dict(
    paper_bgcolor=_DARK_SURFACE,
    plot_bgcolor=_DARK_SURFACE,
    font=dict(color=_TEXT_PRIMARY, family="Helvetica, Arial, sans-serif"),
    legend=dict(font=dict(color=_TEXT_PRIMARY)),
    margin=dict(l=60, r=30, t=60, b=40),
    xaxis=dict(gridcolor=_GRID, linecolor=_GRID, zerolinecolor=_GRID),
    yaxis=dict(gridcolor=_GRID, linecolor=_GRID, zerolinecolor=_GRID),
)


def build_portfolio_value_chart(history_df: pd.DataFrame) -> go.Figure:
    fig = go.Figure()

    fig.add_trace(
        go.Scatter(
            x=history_df.index,
            y=history_df["invested_capital"],
            name="Invested capital (contributions)",
            line=dict(color=_INVESTED_CAPITAL_COLOR, width=2, dash="dash"),
            hovertemplate="%{y:,.0f} €<extra>Invested capital</extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=history_df.index,
            y=history_df["portfolio_value"],
            name="Portfolio value",
            line=dict(color=_CATEGORICAL[0], width=3),
            hovertemplate="%{y:,.0f} €<extra>Portfolio value</extra>",
        )
    )

    for i, (slug, (display_name, _)) in enumerate(BENCHMARK_TICKERS.items()):
        column = f"benchmark_{slug}"
        if column not in history_df:
            continue
        fig.add_trace(
            go.Scatter(
                x=history_df.index,
                y=history_df[column],
                name=display_name,
                line=dict(color=_CATEGORICAL[(i + 1) % len(_CATEGORICAL)], width=2),
                hovertemplate="%{y:,.0f} €<extra>" + display_name + "</extra>",
            )
        )

    fig.update_layout(
        **_LAYOUT_DEFAULTS,
        title="Portfolio Value vs. Benchmarks (contribution-timing-fair)",
        hovermode="x unified",
        yaxis_title="EUR",
    )
    return fig


def build_asset_allocation_over_time_chart(asset_class_history_df: pd.DataFrame) -> go.Figure:
    totals = asset_class_history_df.sum(axis=1)
    normalized = asset_class_history_df.div(totals.where(totals > 0), axis=0) * 100

    fig = go.Figure()
    for i, column in enumerate(normalized.columns):
        fig.add_trace(
            go.Scatter(
                x=normalized.index,
                y=normalized[column],
                name=column,
                mode="lines",
                stackgroup="allocation",
                line=dict(width=0.5, color=_CATEGORICAL[i % len(_CATEGORICAL)]),
                fillcolor=_CATEGORICAL[i % len(_CATEGORICAL)],
                hovertemplate="%{y:.1f}%<extra>" + column + "</extra>",
            )
        )

    layout = dict(_LAYOUT_DEFAULTS)
    layout["yaxis"] = dict(_LAYOUT_DEFAULTS["yaxis"], range=[0, 100], title="% of portfolio")
    fig.update_layout(
        **layout,
        title="Asset Allocation Over Time",
        hovermode="x unified",
    )
    return fig


def build_dividend_income_chart(
    dividends_by_symbol_by_year: dict[str, dict[int, float]], top_n: int = 8
) -> go.Figure:
    totals_by_symbol = {
        symbol: sum(by_year.values()) for symbol, by_year in dividends_by_symbol_by_year.items()
    }
    ranked = sorted(totals_by_symbol.items(), key=lambda item: item[1], reverse=True)
    top_symbols = [symbol for symbol, _ in ranked[:top_n]]
    other_symbols = [symbol for symbol, _ in ranked[top_n:]]

    all_years = sorted(
        {year for by_year in dividends_by_symbol_by_year.values() for year in by_year}
    )
    if not all_years:
        return go.Figure()

    fig = go.Figure()
    for i, symbol in enumerate(top_symbols):
        by_year = dividends_by_symbol_by_year.get(symbol, {})
        fig.add_trace(
            go.Bar(
                x=all_years,
                y=[by_year.get(year, 0.0) for year in all_years],
                name=symbol,
                marker_color=_CATEGORICAL[i % len(_CATEGORICAL)],
                hovertemplate="%{y:,.0f} €<extra>" + symbol + "</extra>",
            )
        )

    if other_symbols:
        other_by_year = {year: 0.0 for year in all_years}
        for symbol in other_symbols:
            for year, amount in dividends_by_symbol_by_year.get(symbol, {}).items():
                other_by_year[year] = other_by_year.get(year, 0.0) + amount
        fig.add_trace(
            go.Bar(
                x=all_years,
                y=[other_by_year[year] for year in all_years],
                name="Other",
                marker_color=_OTHER_COLOR,
                hovertemplate="%{y:,.0f} €<extra>Other</extra>",
            )
        )

    total_by_year = {year: 0.0 for year in all_years}
    for by_year in dividends_by_symbol_by_year.values():
        for year, amount in by_year.items():
            total_by_year[year] += amount
    fig.add_trace(
        go.Scatter(
            x=all_years,
            y=[total_by_year[year] for year in all_years],
            name="Total",
            mode="lines+markers",
            line=dict(color=_TEXT_PRIMARY, width=2),
            marker=dict(size=8),
            hovertemplate="%{y:,.0f} €<extra>Total</extra>",
        )
    )

    layout = dict(_LAYOUT_DEFAULTS)
    layout["xaxis"] = dict(_LAYOUT_DEFAULTS["xaxis"], type="category")
    fig.update_layout(
        **layout,
        title="Dividend Income by Year",
        barmode="stack",
        hovermode="x unified",
        yaxis_title="EUR",
    )
    return fig


def combine_html(rich_table_html: str, figures: list[tuple[str, go.Figure]]) -> str:
    if not figures:
        return rich_table_html

    fragments: list[str] = []
    for i, (title, fig) in enumerate(figures):
        chart_html = fig.to_html(
            full_html=False,
            include_plotlyjs=(True if i == 0 else False),
            config={"displayModeBar": False},
        )
        fragments.append(
            f'<div style="background:{_DARK_SURFACE};color:{_TEXT_PRIMARY};'
            f'padding:24px 8px;">'
            f'<h2 style="color:{_TEXT_PRIMARY};font-family:Helvetica,Arial,sans-serif;">'
            f"{title}</h2>{chart_html}</div>"
        )

    return rich_table_html.replace("</body>", "".join(fragments) + "</body>", 1)
