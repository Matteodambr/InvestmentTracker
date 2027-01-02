import pandas as pd
import plotly.graph_objects as go

from investment_tracker.history import BENCHMARK_TICKERS

_TEXT_PRIMARY = "#172b40"
_TEXT_SECONDARY = "#506277"
_GRID = "#dce4ec"
_CATEGORICAL = [
    "#1764ae",
    "#c06020",
    "#007e71",
    "#8055a6",
    "#ad4978",
    "#5d742b",
    "#927118",
    "#b5484f",
]
_INVESTED_CAPITAL_COLOR = "#62758a"
_OTHER_COLOR = "#748597"

_LAYOUT_DEFAULTS = dict(
    template="none",
    paper_bgcolor="white",
    plot_bgcolor="white",
    font=dict(color=_TEXT_SECONDARY, family="Helvetica, Arial, sans-serif", size=16),
    legend=dict(orientation="h", x=0, y=-0.13, yanchor="top"),
    margin=dict(l=100, r=30, t=105, b=115),
    xaxis=dict(showgrid=False, showline=True, linecolor=_GRID),
    yaxis=dict(gridcolor=_GRID, zerolinecolor=_GRID, automargin=True),
)


def _style_chart(fig: go.Figure, title: str, subtitle: str, unit: dict) -> None:
    fig.update_layout(
        **_LAYOUT_DEFAULTS,
        title=dict(
            text=title,
            x=0.03,
            xanchor="left",
            font=dict(size=30, color=_TEXT_PRIMARY),
            subtitle=dict(text=subtitle, font=dict(size=16, color=_TEXT_SECONDARY)),
        ),
        hovermode="x unified",
    )
    fig.update_yaxes(**unit)


def build_portfolio_value_chart(history_df: pd.DataFrame) -> go.Figure:
    fig = go.Figure()

    fig.add_trace(
        go.Scatter(
            x=history_df.index,
            y=history_df["invested_capital"],
            name="Invested capital",
            legendrank=20,
            mode="lines",
            line=dict(color=_INVESTED_CAPITAL_COLOR, width=2, dash="dash"),
            hovertemplate="%{y:,.0f} €<extra>Invested capital</extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=history_df.index,
            y=history_df["portfolio_value"],
            name="Portfolio value",
            legendrank=10,
            mode="lines",
            line=dict(color=_CATEGORICAL[0], width=3.5),
            hovertemplate="%{y:,.0f} €<extra>Portfolio value</extra>",
        )
    )

    for i, (slug, (display_name, _)) in enumerate(BENCHMARK_TICKERS.items()):
        column = f"benchmark_{slug}"
        if column not in history_df or history_df[column].isna().all():
            continue
        fig.add_trace(
            go.Scatter(
                x=history_df.index,
                y=history_df[column],
                name=display_name,
                mode="lines",
                connectgaps=True,
                line=dict(color=_CATEGORICAL[i + 1], width=1.8),
                hovertemplate="%{y:,.0f} €<extra>" + display_name + "</extra>",
            )
        )

    _style_chart(
        fig,
        "Portfolio value vs. benchmarks",
        "Holdings exclude cash dividends. Benchmark funds use adjusted prices and matched flows where available.",
        dict(tickprefix="€", tickformat=",.0f"),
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

    _style_chart(
        fig,
        "Asset allocation over time",
        "Share of market value by asset class",
        dict(range=[0, 100], dtick=25, ticksuffix="%"),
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
            line=dict(color=_TEXT_PRIMARY, width=2, dash="dot"),
            marker=dict(size=7),
            hovertemplate="%{y:,.0f} €<extra>Total</extra>",
        )
    )

    _style_chart(
        fig,
        "Estimated dividend income by year",
        "Gross EUR by ex-date year, including closed positions",
        dict(tickprefix="€", rangemode="tozero"),
    )
    fig.update_layout(barmode="stack", bargap=0.45, legend_traceorder="normal")
    fig.update_xaxes(type="category", automargin=True)
    if len(all_years) <= 10:
        fig.update_traces(
            selector=dict(name="Total"),
            mode="lines+markers+text",
            text=[f"€{total_by_year[year]:,.2f}" for year in all_years],
            textposition="top center",
            textfont=dict(color=_TEXT_PRIMARY),
            cliponaxis=False,
        )
    return fig


def chart_pages_html(figures: list[go.Figure]) -> str:
    pages = []
    for i, fig in enumerate(figures):
        chart_html = fig.to_html(
            full_html=False,
            include_plotlyjs=i == 0,
            default_height="178mm",
            config={"staticPlot": True},
        )
        pages.append(f'<section class="chart-page">{chart_html}</section>')
    return "".join(pages)
