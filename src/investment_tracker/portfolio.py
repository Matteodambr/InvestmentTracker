import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from investment_tracker.fx import FxError, eur_rate_on_date, get_currency
from investment_tracker.importer import Split, Trade, parse_portfolio
from investment_tracker.models import Position, Transaction


def load_positions(csv_path: Path) -> list[Position]:
    positions, _, _ = load_positions_and_transactions(csv_path)
    return positions


def load_positions_and_transactions(
    csv_path: Path, *, splits: tuple[Split, ...] = (),
) -> tuple[list[Position], dict[str, list[Transaction]], dict[str, float | None]]:
    with csv_path.open(encoding="utf-8-sig", newline="") as source:
        portfolio = parse_portfolio(source, splits=splits)

    if portfolio.unassigned_symbols:
        print(
            f"Warning: excluded {len(portfolio.unassigned_symbols)} symbol row(s) "
            "without a transaction.",
            file=sys.stderr,
        )
    return build_positions_and_transactions(portfolio.trades)


def _trade_rate(currency: str | None, trade_date: str) -> tuple[Decimal | None, str | None]:
    if currency is None:
        return None, "Listing currency unavailable."
    try:
        rate = eur_rate_on_date(currency, trade_date)
    except FxError:
        return None, "Trade-date FX unavailable."
    return Decimal(str(rate)), None


def build_positions_and_transactions(
    trades: tuple[Trade, ...],
) -> tuple[list[Position], dict[str, list[Transaction]], dict[str, float | None]]:
    """Replay quantities independently of EUR basis and cumulative realised gains."""
    by_symbol: dict[str, list[Trade]] = defaultdict(list)
    for trade in trades:
        by_symbol[trade.symbol].append(trade)

    positions: list[Position] = []
    transactions_by_symbol: dict[str, list[Transaction]] = {}
    realized_gain_by_symbol: dict[str, float | None] = {}

    for symbol, group in by_symbol.items():
        quantity = Decimal(0)
        total_cost: Decimal | None = Decimal(0)
        realized_gain: Decimal | None = Decimal(0)
        transactions: list[Transaction] = []
        try:
            currency = get_currency(symbol)
        except FxError:
            currency = None

        for trade in group:
            trade_date = trade.trade_date.strftime("%Y%m%d")
            fx_rate, fx_issue = _trade_rate(currency, trade_date)
            price = trade.price * fx_rate if fx_rate is not None else None
            commission: Decimal | None = trade.commission
            if commission:
                commission = commission * fx_rate if fx_rate is not None else None

            sold_cost = gain = None
            if trade.txn_type == "BUY":
                quantity += trade.quantity
                if total_cost is None or price is None or commission is None:
                    total_cost = None
                else:
                    total_cost += trade.quantity * price + commission
            else:
                # Sale proceeds do not affect the cost of the remaining shares.
                sold_cost = total_cost
                if total_cost is not None and trade.quantity < quantity:
                    sold_cost = total_cost * trade.quantity / quantity
                    total_cost -= sold_cost
                if sold_cost is not None and price is not None and commission is not None:
                    gain = trade.quantity * price - commission - sold_cost
                realized_gain = None if realized_gain is None or gain is None else realized_gain + gain
                quantity -= trade.quantity
                if not quantity:
                    # A later purchase establishes a fresh basis, even after an unknown one.
                    total_cost = Decimal(0)

            transactions.append(
                Transaction(
                    trade_date=trade_date,
                    quantity=float(trade.quantity),
                    txn_type=trade.txn_type,
                    price_eur=float(price) if price is not None else None,
                    commission_eur=float(commission) if commission is not None else None,
                    fx_issue=fx_issue,
                    cost_eur=float(sold_cost) if sold_cost is not None else None,
                    realized_gain_eur=float(gain) if gain is not None else None,
                )
            )

        transactions_by_symbol[symbol] = transactions
        realized_gain_by_symbol[symbol] = float(realized_gain) if realized_gain is not None else None

        if quantity > 0:
            positions.append(
                Position(
                    symbol=symbol,
                    quantity=float(quantity),
                    avg_cost_basis=float(total_cost / quantity) if total_cost is not None else None,
                    listing_currency=currency,
                )
            )

    return positions, transactions_by_symbol, realized_gain_by_symbol
