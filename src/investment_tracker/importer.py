"""Read a Yahoo export in listing units, without currency or market lookups."""

import csv
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TextIO

_REQUIRED = {"Symbol", "Trade Date", "Purchase Price", "Quantity", "Transaction Type"}
_COLUMNS = {name.casefold(): name for name in _REQUIRED | {"Commission"}}


class PortfolioImportError(ValueError):
    """A portfolio cannot safely be replayed. Messages omit private field values."""


@dataclass(frozen=True)
class Trade:
    line: int
    symbol: str
    trade_date: date
    txn_type: str
    quantity: Decimal
    price: Decimal
    commission: Decimal


@dataclass(frozen=True)
class PortfolioImport:
    trades: tuple[Trade, ...]
    unassigned_symbols: tuple[str, ...]


def _number(value: str, field: str, line: int, *, allow_zero: bool = False) -> Decimal:
    try:
        if not value.isascii() or "_" in value:
            raise InvalidOperation
        number = Decimal(value)
    except InvalidOperation:
        raise PortfolioImportError(f"Line {line}: invalid {field}.") from None
    if number.is_zero() and allow_zero:
        return number
    # Values must also be representable by the existing float-based report models.
    if not number.is_finite() or not 0 < float(number) < float("inf"):
        expected = "non-negative" if allow_zero else "positive"
        raise PortfolioImportError(f"Line {line}: {field} must be finite and {expected}.")
    return number


def _parse_trade(row: dict[str, str], line: int) -> Trade | None:
    symbol = row["Symbol"]
    if not re.fullmatch(r"\^?[A-Za-z0-9][A-Za-z0-9._=&/-]*", symbol):
        raise PortfolioImportError(f"Line {line}: missing or invalid Symbol.")

    txn_type = row["Transaction Type"].upper()
    commission = row.get("Commission", "")
    if not txn_type and not any(
        (row["Trade Date"], row["Purchase Price"], row["Quantity"], commission)
    ):
        return None
    if txn_type not in {"BUY", "SELL"}:
        raise PortfolioImportError(f"Line {line}: expected BUY or SELL in Transaction Type.")

    raw_date = row["Trade Date"]
    try:
        if not re.fullmatch(r"[0-9]{8}", raw_date):
            raise ValueError
        trade_date = date.fromisoformat(raw_date)
    except ValueError:
        raise PortfolioImportError(f"Line {line}: expected a valid Trade Date (YYYYMMDD).") from None

    return Trade(
        line=line,
        symbol=symbol.upper(),
        trade_date=trade_date,
        txn_type=txn_type,
        quantity=_number(row["Quantity"], "Quantity", line),
        price=_number(row["Purchase Price"], "Purchase Price", line),
        commission=_number(commission or "0", "Commission", line, allow_zero=True),
    )


def _validate_trades(trades: list[Trade]) -> None:
    # The export's quote time is not a trade execution time. File order cannot
    # resolve mixed buys and sells on a single date.
    first_on_day: dict[tuple[str, date], Trade] = {}
    for trade in trades:
        first = first_on_day.setdefault((trade.symbol, trade.trade_date), trade)
        if first.txn_type != trade.txn_type:
            raise PortfolioImportError(
                f"Lines {first.line} and {trade.line}: ambiguous same-day BUY and SELL order."
            )

    balances: dict[str, Decimal] = {}
    for trade in trades:
        delta = trade.quantity if trade.txn_type == "BUY" else -trade.quantity
        balance = balances.get(trade.symbol, Decimal(0)) + delta
        if balance < 0:
            raise PortfolioImportError(
                f"Line {trade.line}: sale exceeds available shares. "
                "Check for missing purchases or splits."
            )
        balances[trade.symbol] = balance


def parse_portfolio(source: TextIO) -> PortfolioImport:
    """Validate the entire export before making any trades available to callers."""
    reader = csv.reader(source, strict=True)
    trades = []
    unassigned = []
    try:
        header = [name.strip().casefold() for name in next(reader, [])]
        if not header or not all(header):
            raise PortfolioImportError("Missing or empty CSV header.")
        if len(set(header)) != len(header):
            raise PortfolioImportError("Duplicate CSV header.")
        header = [_COLUMNS.get(name, name) for name in header]
        missing = _REQUIRED.difference(header)
        if missing:
            raise PortfolioImportError(f"Missing required columns: {', '.join(sorted(missing))}.")

        for fields in reader:
            if not fields:
                continue
            if len(fields) != len(header):
                raise PortfolioImportError(
                    f"Line {reader.line_num}: expected {len(header)} columns, found {len(fields)}."
                )
            row = {name: value.strip() for name, value in zip(header, fields, strict=True)}
            trade = _parse_trade(row, reader.line_num)
            if trade is None:
                unassigned.append(row["Symbol"].upper())
            else:
                trades.append(trade)
    except UnicodeDecodeError:
        raise PortfolioImportError("Expected a UTF-8 encoded CSV.") from None
    except csv.Error:
        raise PortfolioImportError(f"Malformed CSV near line {reader.line_num}.") from None

    if not trades and not unassigned:
        raise PortfolioImportError("The CSV contains no portfolio rows.")
    trades.sort(key=lambda t: t.trade_date)
    _validate_trades(trades)
    return PortfolioImport(tuple(trades), tuple(unassigned))
