from pathlib import Path

import pandas as pd

from investment_tracker.fx import eur_rate_on_date, get_currency
from investment_tracker.models import Position, Transaction

PORTFOLIO_COLUMNS = frozenset(
    ("Symbol", "Trade Date", "Transaction Type", "Quantity", "Purchase Price", "Commission")
)


def load_positions(csv_path: Path) -> list[Position]:
    positions, _, _ = load_positions_and_transactions(csv_path)
    return positions


def load_positions_and_transactions(
    csv_path: Path,
) -> tuple[list[Position], dict[str, list[Transaction]], dict[str, float]]:
    df = pd.read_csv(csv_path)

    df = df[df["Transaction Type"].notna()]
    df = df.sort_values("Trade Date")

    positions: list[Position] = []
    transactions_by_symbol: dict[str, list[Transaction]] = {}
    realized_gain_by_symbol: dict[str, float] = {}

    for symbol, group in df.groupby("Symbol", sort=False):
        quantity = 0.0
        total_cost = 0.0
        realized_gain = 0.0
        transactions: list[Transaction] = []
        currency = get_currency(symbol)

        for _, row in group.iterrows():
            txn_quantity = float(row["Quantity"])
            trade_date = str(int(row["Trade Date"]))
            fx_rate = eur_rate_on_date(currency, trade_date)
            price = float(row["Purchase Price"]) * fx_rate
            commission = (
                float(row["Commission"]) * fx_rate if pd.notna(row["Commission"]) else 0.0
            )
            txn_type = str(row["Transaction Type"]).strip().upper()

            if txn_type == "BUY":
                quantity += txn_quantity
                total_cost += txn_quantity * price + commission
            elif txn_type == "SELL":
                if quantity > 0:
                    avg_cost = total_cost / quantity
                    sold_quantity = min(txn_quantity, quantity)
                    proceeds = sold_quantity * price - commission
                    realized_gain += proceeds - sold_quantity * avg_cost
                    total_cost -= sold_quantity * avg_cost
                    quantity -= sold_quantity
                else:
                    quantity -= txn_quantity
            else:
                continue

            transactions.append(
                Transaction(
                    trade_date=trade_date,
                    quantity=txn_quantity,
                    txn_type=txn_type,
                    price_eur=price,
                    commission_eur=commission,
                )
            )

        transactions_by_symbol[symbol] = transactions
        realized_gain_by_symbol[symbol] = realized_gain

        if quantity <= 0:
            continue

        positions.append(
            Position(
                symbol=symbol,
                quantity=quantity,
                avg_cost_basis=total_cost / quantity,
            )
        )

    return positions, transactions_by_symbol, realized_gain_by_symbol
