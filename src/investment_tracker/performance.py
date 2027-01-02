"""Returns, gains and attribution from one daily history. No market or output code.

Daily returns are time-weighted: purchases count from the start of the day, and sale
proceeds and income at its end. Recorded commissions reduce the result. A window runs
from the close of its start date to the close of its end date.
"""

from dataclasses import dataclass, replace
from datetime import date, timedelta

import pandas as pd

from investment_tracker.config import TaxConfig
from investment_tracker.valuation import after_tax

RESOLUTIONS = {"Daily": "D", "Weekly": "W", "Monthly": "M", "Quarterly": "Q", "Yearly": "Y"}
RANGES = ("1D", "1W", "1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "All")
_OFFSETS = {
    "1W": pd.DateOffset(weeks=1), "1M": pd.DateOffset(months=1), "3M": pd.DateOffset(months=3),
    "6M": pd.DateOffset(months=6), "1Y": pd.DateOffset(years=1), "3Y": pd.DateOffset(years=3),
    "5Y": pd.DateOffset(years=5),
}


@dataclass(frozen=True)
class SymbolHistory:
    """Daily EUR amounts with one column per symbol, including closed positions.

    An income column of NaN means dividends could not be determined for that symbol.
    fx_gains is the part of each day's change caused by exchange rates.
    """

    values: pd.DataFrame
    purchases: pd.DataFrame
    sales: pd.DataFrame
    sold_cost: pd.DataFrame  # average cost of the shares sold
    income: pd.DataFrame
    fx_gains: pd.DataFrame

    def select(self, symbols: list[str]) -> "SymbolHistory":
        return replace(self, **{name: frame[symbols] for name, frame in vars(self).items()})


@dataclass(frozen=True)
class PeriodResult:
    label: str
    start_date: str
    end_date: str
    complete: bool
    start_value_eur: float
    end_value_eur: float
    purchases_eur: float
    sales_eur: float
    net_purchases_eur: float
    money_in_eur: float  # new money added, never negative
    income_eur: float | None
    gain_eur: float | None
    money_return_pct: float | None  # gain compared with the most money that was in at once
    return_pct: float | None  # time-weighted
    benchmark_return_pct: dict[str, float | None]
    # The same money put into the benchmark on the same days. Comparable with money_return_pct.
    benchmark_money_return_pct: dict[str, float | None]

    def benchmark_gain_eur(self, key: str) -> float | None:
        pct = self.benchmark_money_return_pct[key]
        return None if pct is None else pct / 100 * (self.start_value_eur + self.money_in_eur)


@dataclass(frozen=True)
class Contribution:
    symbol: str
    gain_eur: float | None
    price_eur: float
    fx_eur: float
    income_eur: float | None


@dataclass(frozen=True)
class GainParts:
    """Cumulative EUR by day: realized, unrealized, dividends, stamp_duty and their total.

    Stamp duty is negative, and appears only after tax.
    """

    before_tax: pd.DataFrame
    after_tax: pd.DataFrame

    def change(self, start: pd.Timestamp, end: pd.Timestamp) -> tuple[dict, dict]:
        """Each part before and after tax, between two closes. None when unknown."""
        return tuple(
            {name: _known(value) for name, value in growth(frame, start, end).iloc[-1].items()}
            for frame in (self.before_tax, self.after_tax)
        )


@dataclass(frozen=True)
class DividendSummary:
    """Estimated gross dividends of the symbols whose dividend data is available."""

    unavailable: list[str]
    range_eur: float | None
    range_net_eur: float | None
    last_year_net_eur: float | None
    last_year_eur: float | None  # None when the history is shorter than a year
    yield_pct: float | None
    months: list[PeriodResult]
    periods: list[PeriodResult]
    payments: list[tuple[str, str, float]]  # month, symbol, EUR; newest month first


def _known(value: float) -> float | None:
    return None if pd.isna(value) else float(value)


def money_put_in(purchases: pd.Series, sales: pd.Series) -> pd.Series:
    """New money added so far. Sale proceeds pay for later purchases first, so it never falls."""
    return (purchases - sales).cumsum().cummax().clip(lower=0.0)


def daily_frame(history: SymbolHistory) -> pd.DataFrame:
    """Aggregate the selected symbols: value, flows, income, gain and daily return."""
    frame = pd.DataFrame({
        name: getattr(history, name).sum(axis=1, skipna=False)
        for name in ("values", "purchases", "sales", "income")
    })
    opening = frame["values"].shift(1, fill_value=0.0)
    invested = opening + frame["purchases"]
    frame["gain"] = frame["values"] - invested + frame["sales"] + frame["income"]
    # Without holdings there is nothing to earn a return on, so the index stands still.
    frame["return"] = (frame["gain"] / invested.where(invested > 0)).where(invested > 0, 0.0)
    return frame


def gain_parts(history: SymbolHistory, taxes: TaxConfig, kept: dict[str, float]) -> GainParts:
    """Split the gain by origin, taxed as if everything held were sold at each day's close.

    The tax rules are those of valuation.calculate_totals. kept is the share of each
    symbol's dividends left after tax.
    """
    rate = taxes.capital_gains_tax_rate
    realized = (history.sales - history.sold_cost).cumsum()
    basis = (history.purchases - history.sold_cost).cumsum()
    unrealized = (history.values - basis).where(history.values > 0, 0.0)
    total = unrealized.sum(axis=1)
    income = history.income
    before = pd.DataFrame({
        "realized": realized.sum(axis=1), "unrealized": total,
        "dividends": income.sum(axis=1, skipna=False).cumsum(), "stamp_duty": 0.0,
    })
    after = pd.DataFrame({
        "realized": after_tax(realized, rate).sum(axis=1),
        "unrealized": after_tax(total, rate) if taxes.offset_losses
        else after_tax(unrealized, rate).sum(axis=1),
        "dividends": (income * pd.Series(kept)[income.columns]).sum(axis=1, skipna=False).cumsum(),
        "stamp_duty": -_daily_stamp_duty(history.values, taxes.stamp_duty_rate).cumsum(),
    })
    for frame in (before, after):
        frame["total"] = frame.sum(axis=1, skipna=False)
    return GainParts(before, after)


def growth(cumulative: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Daily change since the close on start, which is the first row."""
    opening = cumulative.loc[start] if start in cumulative.index else 0.0
    days = cumulative.loc[start + pd.Timedelta(days=1) : end] - opening
    return pd.concat([pd.DataFrame(0.0, index=[start], columns=cumulative.columns), days])


def _benchmark_return(prices: pd.Series, start: pd.Timestamp, end: pd.Timestamp) -> float | None:
    first, last = prices.get(start, float("nan")), prices.get(end, float("nan"))
    return _known((last / first - 1) * 100)


def gain_comparison(
    frame: pd.DataFrame, prices: pd.Series, start: pd.Timestamp, end: pd.Timestamp
) -> pd.DataFrame:
    """Cumulative EUR gain, next to the same money put into a benchmark on the same days."""
    days = frame.loc[start + pd.Timedelta(days=1) : end]
    opening = frame["values"].get(start, 0.0)
    added = money_put_in(days["purchases"], days["sales"])
    price = prices.reindex(days.index)
    units = (added.diff().fillna(added.iloc[0]) / price).cumsum()
    if opening:
        units += opening / prices.get(start, float("nan"))
    result = pd.DataFrame({
        "portfolio": days["gain"].cumsum(), "benchmark": units * price - opening - added,
    })
    return pd.concat([pd.DataFrame(0.0, index=[start], columns=result.columns), result])


def _same_money_return(
    prices: pd.Series, start: pd.Timestamp, end: pd.Timestamp, opening: float, added: pd.Series
) -> float | None:
    total = opening + added.iloc[-1]
    if total <= 0:
        return None
    new = added.diff().fillna(added.iloc[0])
    new = new[new > 0]
    units = (new / prices.reindex(new.index)).sum(skipna=False) if len(new) else 0.0
    if opening:
        units += opening / prices.get(start, float("nan"))
    return _known((units * prices.get(end, float("nan")) / total - 1) * 100)


def measure(
    frame: pd.DataFrame, benchmarks: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp,
    *, label: str, complete: bool = True,
) -> PeriodResult:
    """Everything after the close on start, up to and including end."""
    days = frame.loc[start + pd.Timedelta(days=1) : end]
    opening = frame["values"].get(start, 0.0)
    gain = _known(days["gain"].sum(skipna=False))
    put_in = money_put_in(days["purchases"], days["sales"])
    added = float(put_in.iloc[-1])
    money_in = opening + added
    return PeriodResult(
        label=label,
        start_date=start.date().isoformat(), end_date=end.date().isoformat(), complete=complete,
        start_value_eur=float(opening), end_value_eur=float(days["values"].iloc[-1]),
        purchases_eur=float(days["purchases"].sum()), sales_eur=float(days["sales"].sum()),
        money_in_eur=added,
        net_purchases_eur=float(days["purchases"].sum() - days["sales"].sum()),
        income_eur=_known(days["income"].sum(skipna=False)),
        gain_eur=gain,
        money_return_pct=None if gain is None or money_in <= 0 else gain / money_in * 100,
        return_pct=_known(((1 + days["return"]).prod(skipna=False) - 1) * 100),
        benchmark_return_pct={
            key: _benchmark_return(benchmarks[key], start, end) for key in benchmarks
        },
        benchmark_money_return_pct={
            key: _same_money_return(benchmarks[key], start, end, opening, put_in) for key in benchmarks
        },
    )


def range_start(name: str, frame: pd.DataFrame, sessions: pd.DatetimeIndex) -> pd.Timestamp | None:
    """Opening date of a named range, or None when the history is too short."""
    inception, end = frame.index[0] - pd.Timedelta(days=1), frame.index[-1]
    if name == "All":
        return inception
    if name == "1D":
        # Compare the latest two closes, including over a weekend or holiday.
        return sessions[-2] if len(sessions) > 1 else None
    if name == "YTD":
        start = pd.Timestamp(end.year - 1, 12, 31)
        return max(start, inception)
    start = end - _OFFSETS[name]
    return start if start >= inception else None


def range_results(
    frame: pd.DataFrame, benchmarks: pd.DataFrame, sessions: pd.DatetimeIndex
) -> list[PeriodResult]:
    results = []
    for name in RANGES:
        start = range_start(name, frame, sessions)
        if start is not None and start < frame.index[-1]:
            results.append(measure(frame, benchmarks, start, frame.index[-1], label=name))
    return results


def period_results(
    frame: pd.DataFrame, benchmarks: pd.DataFrame, resolution: str,
    start: pd.Timestamp | None = None, end: pd.Timestamp | None = None,
) -> list[PeriodResult]:
    """Split a window into calendar periods. Their returns compound to the window's return."""
    end = end or frame.index[-1]
    start = start if start is not None else frame.index[0] - pd.Timedelta(days=1)
    days = frame.loc[start + pd.Timedelta(days=1) : end].index
    results = []
    for period, group in days.to_series().groupby(days.to_period(RESOLUTIONS[resolution])):
        first, last = group.iloc[0], group.iloc[-1]
        whole = first <= period.start_time and last >= period.end_time.normalize()
        # Today is still in progress at every resolution.
        label = f"{first.date()}" if resolution == "Daily" else str(period).replace("/", " to ")
        results.append(measure(
            frame, benchmarks, first - pd.Timedelta(days=1), last, label=label, complete=bool(whole)
        ))
    return results


def contributions(
    history: SymbolHistory, start: pd.Timestamp, end: pd.Timestamp
) -> list[Contribution]:
    """EUR gain by symbol, largest first. Price covers execution prices and commissions."""
    window = slice(start + pd.Timedelta(days=1), end)
    results = []
    for symbol in history.values:
        values = history.values[symbol]
        purchases, sales = history.purchases[symbol].loc[window], history.sales[symbol].loc[window]
        opening = values.get(start, 0.0)
        if not opening and not purchases.any() and not sales.any():
            continue
        capital = values.loc[window].iloc[-1] - opening - purchases.sum() + sales.sum()
        fx = history.fx_gains[symbol].loc[window].sum()
        income = history.income[symbol].loc[window].sum(skipna=False)
        results.append(Contribution(
            symbol, _known(capital + income), float(capital - fx), float(fx), _known(income)
        ))
    return sorted(results, key=lambda c: -(c.gain_eur if c.gain_eur is not None else c.price_eur))


def dividend_summary(
    history: SymbolHistory, benchmarks: pd.DataFrame, sessions: pd.DatetimeIndex,
    start: pd.Timestamp, end: pd.Timestamp, resolution: str, open_values: dict[str, float | None],
    kept: dict[str, float],
) -> DividendSummary:
    """Estimated income by ex-date. Symbols without dividend data are named, never counted as zero.

    The last 12 months end with the history, whatever window is selected. The yield compares
    the income of open positions with their current value. kept is the share left after tax.
    """
    unknown = history.income.isna().any()
    unavailable = sorted(unknown.index[unknown])
    known = history.select([x for x in history.income if x not in unavailable])
    if known.income.empty:
        return DividendSummary(unavailable, None, None, None, None, None, [], [], [])
    frame = daily_frame(known)
    no_benchmarks = benchmarks[[]]
    window = known.income.loc[start + pd.Timedelta(days=1) : end]
    by_month = window.groupby(window.index.to_period("M")).sum()
    payments = [
        (str(month), symbol, float(amount))
        for month, row in by_month.iloc[::-1].iterrows()
        for symbol, amount in row.sort_values(ascending=False).items() if amount
    ]
    share = pd.Series(kept)[known.income.columns]
    last_year = last_year_net = yield_pct = None
    year_start = range_start("1Y", frame, sessions)
    if year_start is not None:
        recent = known.income.loc[year_start + pd.Timedelta(days=1) :].sum()
        last_year, last_year_net = float(recent.sum()), float((recent * share).sum())
        held = {x: value for x, value in open_values.items() if x in recent}
        if held and None not in held.values() and sum(held.values()) > 0:
            yield_pct = float(recent[list(held)].sum()) / sum(held.values()) * 100
    return DividendSummary(
        unavailable, float(window.sum().sum()), float((window.sum() * share).sum()), last_year_net, last_year, yield_pct,
        period_results(frame, no_benchmarks, "Monthly", start, end),
        period_results(frame, no_benchmarks, resolution, start, end), payments,
    )


def stamp_duty(values: pd.DataFrame, rate: float) -> float:
    """Yearly duty on the holdings, added up over the days they were held."""
    return float(_daily_stamp_duty(values, rate).sum())


def _daily_stamp_duty(values: pd.DataFrame, rate: float) -> pd.Series:
    return values.sum(axis=1) * rate / (365 + values.index.is_leap_year)


def income_by_day(income: dict[date, float] | None, days: pd.DatetimeIndex) -> pd.Series:
    if income is None:
        return pd.Series(float("nan"), index=days)
    series = pd.Series(0.0, index=days)
    for day, amount in income.items():
        # Entitlement on the first day is impossible, and later events are not known yet.
        if days[0].date() <= day <= days[-1].date():
            series[pd.Timestamp(day)] += amount
    return series


def lookback(days: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Include the close before the first trade, where the full period opens."""
    return pd.date_range(days[0] - timedelta(days=1), days[-1], freq="D")
