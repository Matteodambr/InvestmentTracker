from dataclasses import dataclass


@dataclass
class Position:
    symbol: str
    quantity: float
    avg_cost_basis: float  # per-share, including commission
    simulated: bool = False  # hypothetical position added via --simulate, not a real holding


@dataclass
class Transaction:
    trade_date: str  # YYYYMMDD
    quantity: float
    txn_type: str  # "BUY" or "SELL"
    price_eur: float = 0.0  # per-share price, in EUR
    commission_eur: float = 0.0


@dataclass
class EnrichedPosition:
    position: Position
    current_price: float | None
    sector: str
    industry: str
    asset_class: str
    country: str = "Unknown"
    currency: str = "Unknown"  # native trading currency, e.g. "USD", "EUR"
    sector_weightings: dict[str, float] | None = None  # for funds/ETFs: sector -> weight (0-1)
    country_weightings: dict[str, float] | None = None  # for funds/ETFs: country -> weight (0-1)
    dividends_received: float | None = 0.0  # estimated gross EUR, None if unavailable
    realized_capital_gain: float = 0.0  # from partial sells while still holding the position
    name: str | None = None
    eur_conversion_rate: float = 1.0  # multiply native-currency amounts by this to get EUR
    target_mean_price: float | None = None  # analysts' 1-year price target, converted to EUR

    @property
    def symbol(self) -> str:
        return self.position.symbol

    @property
    def simulated(self) -> bool:
        return self.position.simulated

    @property
    def quantity(self) -> float:
        return self.position.quantity

    @property
    def cost_basis_total(self) -> float:
        return self.position.avg_cost_basis * self.position.quantity

    @property
    def market_value(self) -> float:
        if self.current_price is None:
            return 0.0
        return self.current_price * self.position.quantity

    @property
    def gain_loss(self) -> float:
        return self.market_value - self.cost_basis_total

    @property
    def gain_loss_pct(self) -> float | None:
        if self.cost_basis_total == 0:
            return None
        return (self.gain_loss / self.cost_basis_total) * 100

    def dividends_net_of_tax(self, dividends_tax_rate: float) -> float | None:
        if self.dividends_received is None:
            return None
        return self.dividends_received * (1 - dividends_tax_rate)

    def realized_capital_gain_net_of_tax(self, capital_gains_tax_rate: float) -> float:
        if self.realized_capital_gain > 0:
            return self.realized_capital_gain * (1 - capital_gains_tax_rate)
        return self.realized_capital_gain

    @property
    def total_return(self) -> float | None:
        if self.dividends_received is None:
            return None
        return self.gain_loss + self.dividends_received + self.realized_capital_gain

    def total_return_net_of_tax(self, capital_gains_tax_rate: float, dividends_tax_rate: float) -> float | None:
        income = self.dividends_net_of_tax(dividends_tax_rate)
        if income is None:
            return None
        capital_gain_net = (
            self.gain_loss * (1 - capital_gains_tax_rate) if self.gain_loss > 0 else self.gain_loss
        )
        return (
            capital_gain_net
            + income
            + self.realized_capital_gain_net_of_tax(capital_gains_tax_rate)
        )

    def weight_pct(self, total_portfolio_value: float) -> float:
        if total_portfolio_value == 0:
            return 0.0
        return (self.market_value / total_portfolio_value) * 100
