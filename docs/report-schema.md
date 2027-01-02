# InvestmentTracker report format 1.1

The CLI and Python callers consume the same report. Use
`investment_tracker.engine.build_report(raw_csv_bytes, taxes=tax_config)`
to calculate it without starting a browser or printing tables. Pass the result
to `investment_tracker.json_report.snapshot` to obtain the JSON fields.
The report contains private transactions. Keep it outside version control.

## Identity and time

| Field | Meaning |
| --- | --- |
| `format` | Always `investment-tracker` |
| `schema_version` | String `1.1`. Version 1.1 adds `data_freshness`. Readers should reject unknown major versions and tolerate extra fields within a major version. |
| `calculation_version` | Version of the financial definitions, independent of the installed `tracker_version` |
| `portfolio_alias`, `input_sha256` | Local portfolio label and checksum of the original CSV bytes |
| `base_currency`, `report_timezone` | EUR and Europe/Rome |
| `input_read_at`, `valuation_at`, `generated_at` | UTC timestamps for reading the input, freezing the spot observations and completing the report |
| `exported_at` | Null when the source provides no export timestamp |
| `data_freshness` | Refresh mode, when this export was first received, and the oldest data of each kind. `quotes_at` and `fx_at` are market times. Fields ending in `_checked_at` record successful requests. Null means the report did not need that data, or that stored history was already final. |
| `last_trade_date` | Last real trade in the export, as an ISO calendar date |

Amounts are in euros unless identified otherwise. `totals_eur` rounds to two
decimal places after aggregation. Keep the extra precision of individual prices
and quantities when reconciling. Fields ending in `_pct` are percentage points
on a 0–100 scale for weights. Tax rates and split ratios are multipliers.
A null amount indicates that it cannot be determined. Zero is a known value.

## Valuation and ledger

- `holdings` lists open positions. Each row has a Yahoo symbol, exchange,
  optional ISIN, quantity, EUR price and cost, market value, gain, weight,
  target, income estimate and source timestamps. `instrument_id` falls back
  to a listing-specific `yahoo:` identifier when the ISIN is unknown. A null
  `fx_at` is expected for an EUR quote.
- `transactions` includes closed holdings. Each row has a symbol, trade date,
  BUY or SELL type, positive quantity, EUR unit price, commission and any FX
  issue. Sales also have `cost_eur`, the average cost of the shares sold, and
  `realized_gain_eur`, before tax. Both were added in 1.5.0 and are null for
  purchases or when unknown. Applied splits change earlier share units and prices.
  `applied_splits` records the effective dates and decimal factors as strings.
  `detected` is true if the tracker inferred the split from trade prices, and false
  if the user supplied it.
- `realized_gain_eur_by_symbol` and `estimated_dividends_eur_by_symbol_and_year`
  include closed positions. Income is grouped by ex-date year. An empty map
  means no estimated income for the symbol. A null entry means unavailable.
- `totals_eur` separates current holdings value, open cost basis, realised and
  unrealised gains, estimated dividends, combined gains and net liquidation
  value. Net figures use `tax_assumptions`. `stamp_duty`, added in 1.4.0, is
  already subtracted from `total_gain_net`. It is null without history, and then
  not subtracted. `unrealized_pct` and
  `unrealized_net_pct` use the open cost basis.
- `allocations` groups market value and weight by sector, asset class, country
  and listing currency. Unidentified exposure is shown as Unknown. The entire
  breakdown is null without a valid denominator and empty for a closed portfolio.
- `simulated` identifies a scenario. Its hypothetical rows affect current
  holdings and allocations only. The ledger, history and period exclude them.

## History and period

`history.status` is `complete`, `partial`, `unavailable` or `not_requested`.
`history.daily` is null if history is unavailable or omitted. Otherwise it
contains one row per calendar day from the first trade to the valuation date.
Rows include holdings value, daily and cumulative net purchases, asset class
values and weights, and matched benchmark values. Earlier valuations use
split-adjusted closes without dividend adjustments and historical FX. The last
row uses the real holdings and quotes frozen for the current valuation.

For each fund in `history.benchmarks`, simulated trades use the portfolio's
net purchases at the next available adjusted close. Market gaps are null.
A sale requiring borrowing makes that comparison unavailable. These series
are hypothetical values in EUR, not percentage returns.

`period` covers the entire available history, starting immediately before the
first purchase. Gain equals ending holdings value minus net purchases plus
estimated income. The period is null without history. Percentage returns
are described below. `money_weighted_return_pct` stays null because the export has no
cash balances, deposits or withdrawals.

## Performance and fund charges

`performance` is null without history. It covers real holdings only. `ranges`, `monthly`
and `yearly` list results with opening and closing values, purchases, sales, net purchases
(negative when more was sold than bought), `money_in_eur`, income, gain,
`money_return_pct`, `return_pct` and `benchmark_return_pct`. A window opens at the close of `start_date` and
ends at the close of `end_date`. `complete` is false for a calendar period that is cut
short. `money_return_pct`, added in tracker 1.2.0, is the gain
divided by the opening value plus `money_in_eur`, the highest cumulative net purchases
in the window and never negative.
`benchmark_money_return_pct`, added in 1.3.0, is the same measure for the same money put into
each benchmark on the same days. `return_pct` and `benchmark_return_pct` are time-weighted.
Returns are null if income is unknown. `contributions`
splits each instrument's gain into price and trading, exchange rates and income.

`fund_charges.status` is `complete`, `partial`, `unavailable` or `not_applicable`. Each
fund has its rate, source and dates, or a null rate if unknown. `projected` means past
days use a rate without a known start date. `missing_days` counts days held before the
first known rate. Totals cover funds with known rates only, so read them with
`coverage_pct`. `portfolio_rate_pct` is null unless every fund has a rate. These amounts
are already reflected in prices.

## Quality and compatibility

`quality.status` covers all requested components. `quality.valuation_status`
covers current pricing and accounting. Check `issues`, `unavailable_metrics`
and `unassigned_symbols` before using totals. A failed valuation means no real
open holding could be priced. A partial report retains usable figures.
`baseline_eligible` requires a complete valuation without simulated purchases, and
history that is available or was not requested. An unavailable matched benchmark makes
the report partial but does not affect eligibility, as it is a hypothetical comparison.

Use the same alias, calculation definitions and compatible coverage when
comparing reports. Provisional 0.1 files are recognised for output protection
under the default alias. They contain no daily history.
