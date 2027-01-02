import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from investment_tracker.fx import eur_rate_on_date, get_currency
from investment_tracker.importer import Split, Trade, parse_portfolio
from investment_tracker.models import Position, Transaction


def load_positions(csv_path: Path) -> list[Position]:
    positions, _, _ = load_positions_and_transactions(csv_path)
    return positions


def load_positions_and_transactions(
    csv_path: Path, *, splits: tuple[Split, ...] = (),
) -> tuple[list[Position], dict[str, list[Transaction]], dict[str, float]]:
    with csv_path.open(encoding="utf-8-sig", newline="") as source:
        portfolio = parse_portfolio(source, splits=splits)

    if portfolio.unassigned_symbols:
        print(
            f"Warning: excluded {len(portfolio.unassigned_symbols)} symbol row(s) "
            "without a transaction.",
            file=sys.stderr,
        )
    return build_positions_and_transactions(portfolio.trades)


def build_positions_and_transactions(
    trades: tuple[Trade, ...],
) -> tuple[list[Position], dict[str, list[Transaction]], dict[str, float]]:
    """Convert validated, chronological trades to the existing EUR report models."""
    by_symbol: dict[str, list[Trade]] = defaultdict(list)
    for trade in trades:
        by_symbol[trade.symbol].append(trade)

    positions: list[Position] = []
    transactions_by_symbol: dict[str, list[Transaction]] = {}
    realized_gain_by_symbol: dict[str, float] = {}

    for symbol, group in by_symbol.items():
        quantity = Decimal(0)
        total_cost = Decimal(0)
        realized_gain = Decimal(0)
        transactions: list[Transaction] = []
        currency = get_currency(symbol)

        for trade in group:
            trade_date = trade.trade_date.strftime("%Y%m%d")
            fx_rate = Decimal(str(eur_rate_on_date(currency, trade_date)))
            price = trade.price * fx_rate
            commission = trade.commission * fx_rate

            if trade.txn_type == "BUY":
                quantity += trade.quantity
                total_cost += trade.quantity * price + commission
            else:
                # A full sale removes the entire basis, including any fractional remainder.
                sold_cost = total_cost if trade.quantity == quantity else (
                    total_cost * trade.quantity / quantity
                )
                realized_gain += trade.quantity * price - commission - sold_cost
                total_cost -= sold_cost
                quantity -= trade.quantity

            transactions.append(
                Transaction(
                    trade_date=trade_date,
                    quantity=float(trade.quantity),
                    txn_type=trade.txn_type,
                    price_eur=float(price),
                    commission_eur=float(commission),
                )
            )

        transactions_by_symbol[symbol] = transactions
        realized_gain_by_symbol[symbol] = float(realized_gain)

        if quantity > 0:
            positions.append(
                Position(
                    symbol=symbol,
                    quantity=float(quantity),
                    avg_cost_basis=float(total_cost / quantity),
                )
            )

    return positions, transactions_by_symbol, realized_gain_by_symbol
