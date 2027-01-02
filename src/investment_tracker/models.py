from dataclasses import dataclass
from datetime import datetime
from math import isfinite


@dataclass
class Position:
    symbol: str
    quantity: float
    avg_cost_basis: float | None  # EUR per share, including commission
    simulated: bool = False  # hypothetical position added via --simulate, not a real holding
    listing_currency: str | None = None


@dataclass
class Transaction:
    trade_date: str  # YYYYMMDD
    quantity: float
    txn_type: str  # "BUY" or "SELL"
    price_eur: float | None = 0.0  # per-share price, in EUR
    commission_eur: float | None = 0.0
    fx_issue: str | None = None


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
    realized_capital_gain: float | None = 0.0
    name: str | None = None
    eur_conversion_rate: float | None = None
    target_mean_price: float | None = None  # analysts' 1-year price target, converted to EUR
    quote_at: datetime | None = None
    fx_at: datetime | None = None
    valuation_issues: tuple[str, ...] = ()
    isin: str | None = None
    exchange: str | None = None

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
    def cost_basis_total(self) -> float | None:
        if self.position.avg_cost_basis is None:
            return None
        return self.position.avg_cost_basis * self.position.quantity

    @property
    def market_value(self) -> float | None:
        if self.current_price is None:
            return None
        value = self.current_price * self.position.quantity
        return value if isfinite(value) and value > 0 else None

    @property
    def gain_loss(self) -> float | None:
        value, basis = self.market_value, self.cost_basis_total
        return None if value is None or basis is None else value - basis

    @property
    def gain_loss_pct(self) -> float | None:
        if not self.cost_basis_total or self.gain_loss is None:
            return None
        return (self.gain_loss / self.cost_basis_total) * 100

    @property
    def target_change_pct(self) -> float | None:
        if self.target_mean_price is None or not self.current_price:
            return None
        return (self.target_mean_price / self.current_price - 1) * 100

    def dividends_net_of_tax(self, dividends_tax_rate: float) -> float | None:
        if self.dividends_received is None:
            return None
        return self.dividends_received * (1 - dividends_tax_rate)

    def realized_capital_gain_net_of_tax(self, capital_gains_tax_rate: float) -> float | None:
        if self.realized_capital_gain is None:
            return None
        if self.realized_capital_gain > 0:
            return self.realized_capital_gain * (1 - capital_gains_tax_rate)
        return self.realized_capital_gain

    @property
    def total_return(self) -> float | None:
        if self.dividends_received is None or self.gain_loss is None or self.realized_capital_gain is None:
            return None
        return self.gain_loss + self.dividends_received + self.realized_capital_gain

    def total_return_net_of_tax(self, capital_gains_tax_rate: float, dividends_tax_rate: float) -> float | None:
        income = self.dividends_net_of_tax(dividends_tax_rate)
        realized = self.realized_capital_gain_net_of_tax(capital_gains_tax_rate)
        if income is None or realized is None or self.gain_loss is None:
            return None
        capital_gain_net = (
            self.gain_loss * (1 - capital_gains_tax_rate) if self.gain_loss > 0 else self.gain_loss
        )
        return capital_gain_net + income + realized

    def weight_pct(self, total_portfolio_value: float | None) -> float | None:
        if not total_portfolio_value or self.market_value is None:
            return None
        return (self.market_value / total_portfolio_value) * 100
