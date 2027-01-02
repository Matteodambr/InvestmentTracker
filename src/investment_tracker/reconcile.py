import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from rich.console import Console
from rich.table import Table

from investment_tracker.fx import FxError, eur_rate_on_date, get_currency
from investment_tracker.market import market_session

_CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CHF": "CHF "}


def _currency_symbol(currency: str) -> str:
    return _CURRENCY_SYMBOLS.get(currency, f"{currency} ")


@dataclass
class BuyLot:
    symbol: str  # ISIN
    name: str
    trade_date: str  # YYYYMMDD, Yahoo Finance format
    shares: float
    avg_price_eur: float  # per-share, fee-inclusive, in EUR (as recorded by Trade Republic)
    total_cost_eur: float  # abs(amount) + abs(fee), summed across the lot, in EUR
    currency: str  # native trading currency, as resolved from yfinance
    avg_price_native: float  # avg_price_eur converted to the native trading currency


@market_session()
def parse_trade_republic_buys(csv_path: Path) -> list[BuyLot]:
    """Read a Trade Republic transaction export and return one BuyLot per
    logical purchase: BUY rows for the same symbol executed in the same
    minute are combined into a single fee-inclusive avg buy price, matching
    Yahoo Finance's "Purchase Price" semantics.
    """
    df = pd.read_csv(csv_path)
    buys = df[(df["category"] == "TRADING") & (df["type"] == "BUY")].copy()

    if buys.empty:
        return []

    buys["datetime"] = pd.to_datetime(buys["datetime"])
    buys["datetime_minute"] = buys["datetime"].dt.floor("min")
    buys["fee"] = buys["fee"].fillna(0.0)

    lots: list[BuyLot] = []
    for (symbol, _minute), group in buys.groupby(["symbol", "datetime_minute"]):
        shares = group["shares"].sum()
        total_cost = group["amount"].abs().sum() + group["fee"].abs().sum()
        names = group["name"].dropna()
        names = names[names != ""]
        avg_price_eur = total_cost / shares
        trade_date = group["date"].iloc[0].replace("-", "")

        name = names.iloc[0] if not names.empty else ""
        currency = get_currency(symbol)
        eur_rate = eur_rate_on_date(currency, trade_date)  # multiply native by this to get EUR
        avg_price_native = avg_price_eur / eur_rate

        lots.append(
            BuyLot(
                symbol=symbol,
                name=name,
                trade_date=trade_date,
                shares=shares,
                avg_price_eur=avg_price_eur,
                total_cost_eur=total_cost,
                currency=currency,
                avg_price_native=avg_price_native,
            )
        )

    lots.sort(key=lambda lot: (lot.trade_date, lot.symbol))
    return lots


def render_lots(lots: list[BuyLot]) -> None:
    table = Table(title="Trade Republic Buy Lots (for Yahoo Finance)")
    table.add_column("Symbol", no_wrap=True)
    table.add_column("Name")
    table.add_column("Trade Date", justify="right")
    table.add_column("Shares", justify="right")
    table.add_column("Avg Buy Price", justify="right")
    table.add_column("Total Cost", justify="right")

    for lot in lots:
        symbol = _currency_symbol(lot.currency)
        display_date = f"{lot.trade_date[6:8]}/{lot.trade_date[4:6]}/{lot.trade_date[:4]}"
        table.add_row(
            lot.symbol,
            lot.name,
            display_date,
            f"{lot.shares:,.6f}",
            f"{symbol}{lot.avg_price_native:,.4f}",
            f"€{lot.total_cost_eur:,.2f}",
        )

    Console().print(table)
    Console().print(
        "Enter 'Avg Buy Price' in Yahoo Finance's Purchase Price field using the "
        "stock's own currency shown above — Yahoo expects the native trading "
        "currency, not EUR. Trade Date is shown as DD/MM/YYYY.",
        style="dim",
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Combine split BUY executions from a Trade Republic transaction "
        "export into fee-inclusive avg buy price, date, and shares for Yahoo Finance."
    )
    parser.add_argument(
        "--file",
        type=Path,
        required=True,
        help="Path to the Trade Republic transaction export CSV.",
    )
    args = parser.parse_args()

    if not args.file.is_file():
        print(f"Error: File not found: {args.file}", file=sys.stderr)
        sys.exit(1)

    try:
        lots = parse_trade_republic_buys(args.file)
    except FxError as exc:
        print(f"Error: {exc} Cannot calculate native buy prices.", file=sys.stderr)
        sys.exit(1)
    if not lots:
        print("No BUY transactions found in the file.", file=sys.stderr)
        sys.exit(1)

    render_lots(lots)
