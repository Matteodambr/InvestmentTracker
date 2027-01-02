# InvestmentTracker

A portfolio reporting tool that goes beyond the default Yahoo Finance portfolio view. It takes a Yahoo Finance portfolio export and enriches it with live market data to produce a more detailed report than Yahoo's own dashboard — with custom breakdowns (allocation by sector, asset class, geography, and currency; price targets; tax-aware gain/loss) and room to grow: it's built so more custom tables, charts, or analyses can be added as needed.

## Usage

1. In Yahoo Finance, go to your portfolio and export it to CSV (Portfolio → download/export icon).
2. Place the exported CSV in the `data/` directory (exactly one CSV file should be there).
3. Install [uv](https://docs.astral.sh/uv/) if you don't already have it:

   ```sh
   # macOS / Linux
   curl -LsSf https://astral.sh/uv/install.sh | sh

   # Windows (PowerShell)
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```

4. Run:

   ```sh
   uv sync
   uv run investment-tracker
   ```

To explore the same figures interactively, run

```sh
uv run investment-tracker --dashboard
```

## Importing transactions

Use a UTF-8 Yahoo CSV with unique headers and the same number of columns on each row.
The tracker validates every row before requesting market data. Share balances are
checked once any stock splits are known.

- Each trade needs a Symbol, Trade Date (`YYYYMMDD`), Purchase Price, Quantity and
  Transaction Type (`BUY` or `SELL`). Use positive prices and quantities for both sides.
- Commission is optional. A blank or missing commission counts as zero. If the
  purchase price already includes fees, leave Commission blank to avoid counting them twice.
- Symbols with no transaction details are excluded and counted in a warning.
- Trades are processed in date order. The tracker stops on an oversell or a mix of
  buys and sells for the same symbol on the same day. The export's quote time
  cannot establish trade order. Check the indicated lines against your broker records.

To keep an export outside the checkout, pass its path with
`uv run investment-tracker --file /path/to/portfolio.csv`.

## Accounting and stock splits

The report uses moving weighted-average cost, including buy commissions. Sale
commissions reduce proceeds. Market value covers open holdings only. Realised
gains and estimated income include fully sold positions, even after liquidation.
Cumulative gain percentages are unavailable because the cost of the remaining
shares cannot measure lifetime performance.

Trades use trade-date FX. Ordinary dividends are gross estimates based on shares
held immediately before the ex-date and the FX rate on that date. These figures
do not confirm broker payments or withholding. For market closures, the tracker
can use a previous close up to five calendar days old. Missing trade FX leaves
quantities intact and withholds affected costs and gains. Missing dividend data
or FX makes income and combined gains unavailable.

Stock splits are handled automatically. Yahoo's closes use today's share units, so a
trade recorded in older units differs from that day's close by the split ratio. The
tracker compares every trade made before a split, works out which splits the export
does not reflect, and applies them to the earlier buys and sells. The report names each
adjustment. The CSV is never changed.

The tracker adjusts nothing and asks you to decide if

- earlier trades disagree with each other, or their prices match neither share unit
- the ratio is smaller than 5-for-4, which a normal trading day can resemble
- the ratio is unusual, such as 1.281. Yahoo also lists spin-offs this way, and those
  leave the number of shares unchanged
- Yahoo has listed the split but not yet adjusted its earlier prices.

Check your broker records, then give the effective date and new shares per old share.
Use `1` to leave the trades as they are.

```sh
uv run investment-tracker --no-pdf --apply-split ACME:20240603:2
```

Your choice takes precedence over detection. To keep it, create
`~/.local/share/investment-tracker/portfolios.toml` with a table for each portfolio alias:

```toml
[default]
apply_splits = ["ACME:20240603:2"]
```

## Valuation quality and private JSON

To print the valuation and save a local JSON report without Chrome, run

```sh
uv run investment-tracker --no-pdf --json report.json
```

Running a valuation sends public instrument identifiers to Yahoo for market data.
The CSV, share counts and report stay local. Keep the JSON private. It contains
holdings, estimated income, realised gains and an input checksum.

The tracker uses regular-session quotes and FX rates with timestamps up to five
UTC calendar days before the valuation cutoff. It rejects missing, non-positive,
undated, future or older observations. This is a freshness limit, not an exchange
holiday calendar. The cutoff is the time the tracker finished collecting quotes.
Each observation can be earlier. The CSV does not establish an export timestamp.

| Valuation status | Meaning |
|---|---|
| Complete | No detected issues with the current valuation and gain inputs. |
| Partial | Check the issues. Unavailable amounts appear as `n/a` or JSON `null`. A failed refresh also makes the status partial, although amounts from stored data remain. A missing price withholds portfolio value, weights and allocation tables. |
| Failed | No real open holding could be priced. The CLI exits with an error and skips PDF generation. A fully sold portfolio can still report gains. |

PDF and JSON reports include daily history by default. Use `--no-history` to skip
historical charts and benchmarks. A terminal-only run skips these requests.
Use `--portfolio-alias NAME` to distinguish portfolios. The default is `default`.

```sh
uv run investment-tracker --no-pdf --json report.json --portfolio-alias personal
uv run investment-tracker --no-pdf --json current.json --no-history
```

The [version 1.1 report format](docs/report-schema.md) includes transactions,
allocations, quote and FX timestamps, daily values and data quality. The overall
report can be partial even when every holding has a price. Check
`quality.valuation_status` and `history.status` separately. For instance, a
matched benchmark investment can run out of money when sales exceed its value.

An eligible report is protected from incomplete or simulated replacements. The
CLI writes those to sibling files such as `report.partial.json`. A shorter
valuation-only run similarly preserves an eligible report with history.
Use a different path for another alias. Invalid CSVs stop before report generation.

## Stored data, refresh and offline use

The tracker keeps market data, validated exports and one valuation per day in
`~/.local/share/investment-tracker/` (or under `$XDG_DATA_HOME`), readable only by your
user. Nothing in it is uploaded. To start again, move `tracker.sqlite3` and `exports/`
out of that directory.

```sh
uv run investment-tracker --no-pdf             # refresh whatever is out of date
uv run investment-tracker --no-pdf --refresh   # refresh now
uv run investment-tracker --no-pdf --offline   # no requests
```

Quotes, FX and recent daily closes refresh after 15 minutes, dividends and splits after
12 hours, and company and fund details after 7 days. Change the policy under `[refresh]`
in `config.toml`. Daily history downloads once and then extends. If a split or dividend
has rescaled earlier closes, that series is downloaded again in full.

A run that makes no quote request uses the time the stored quotes were collected as its
valuation time, so repeating it gives the same figures. The second line of the report
shows the oldest data of each kind. New prices do not show whether your trades changed.

- **Failed refresh.** Earlier data stays in use, and a warning names what is out of date.
  The report becomes partial.
- **Invalid, incomplete or missing export.** The run stops and shows where the last
  valid export is kept. Pass that path with `--file` to use it.
- **Saved valuations.** Only complete, non-simulated valuations are kept.

## Local dashboard

`--dashboard` opens a page at `http://127.0.0.1:8050`, reachable only from your computer.
Use `--port` to choose another port and `--no-browser` to open it yourself. It writes no
PDF. Stop it with Ctrl+C.

- **Overview, Holdings, Performance, Allocation and Fund charges** follow the same range,
  resolution, benchmark and instrument filters. Filtered values are labelled as subtotals.
- Select a bar under Performance to zoom into that period, or a holding for its trades.
- **Refresh now** reads the export again and requests current prices. If it fails, the
  previous report stays on screen with the reason.

## Performance

Returns are time-weighted and cover holdings only. Each day, purchases count from the
start and sale proceeds and estimated dividends at the end, so adding money does not
count as a gain. Recorded trade fees reduce the result. Longer periods compound daily
returns, and changing the resolution does not change the return of the selected range.

Benchmark returns use the funds' adjusted closes in EUR, which include dividends. They
are separate from the matched investment chart in the PDF, which invests your net
purchases in each fund. Your export has no cash balances, deposits or withdrawals, so a
money-weighted return for the whole account is not available.

## Recurring fund charges

The report estimates what each fund's ongoing charge costs per year and since purchase.
Prices already include these charges, so they are never deducted from gains or returns.
Trading, custody and tax costs are not included.

Yahoo's current expense ratio is used when it has one. It has no start date, so past
costs are marked as projections. For dated rates from the issuer's factsheet or KID,
create `~/.local/share/investment-tracker/fund_rates.toml`. Your rates take precedence.
Add a new entry when a rate changes and keep the old one.

```toml
[[rate]]
symbol = "ACME.DE"
isin = "IE0000000000"          # optional
annual_pct = 0.20              # 0.20 means 0.20% a year
rate_type = "TER"              # optional
effective_from = 2024-01-01
source = "https://example.com/acme-factsheet.pdf"
checked = 2026-12-01           # optional
```

## Configuring tax rates

The "net" figures in the report apply a flat tax rate to capital gains and dividends, configured in `config.toml` at the project root:

```toml
capital_gains_tax_rate = 0.26
dividends_tax_rate = 0.26
offset_losses = true
```

- `capital_gains_tax_rate` / `dividends_tax_rate` — edit these to your own country's rates. Both default to 26%, the Italian flat "imposta sostitutiva".
- `offset_losses` — controls how tax is calculated on your still-held positions' paper gains, if you sold everything today. With `true` (default), a loss on one position cancels out part of the tax owed on a gain in another, so you're only taxed on the portfolio's net gain (e.g. Position A up €1,000, Position B down €400 → taxed on €600 net; matches Italy's "minusvalenze" rule). With `false`, each winning position is taxed on its own gain, ignoring losses elsewhere (same example → taxed on €1,000).

If `config.toml` is missing or a key is omitted, that value falls back to its default shown above.

## Example output

The report is printed to the terminal and, unless `--no-pdf` is passed, also exported as a PDF.

**Numbers below are illustrative, not real portfolio data.**

<div align="center">

```text
                                                                    Positions
+-------------------------------+----------+----------+--------+------------------+--------------+-----------+-------------+-----------+--------+
| Symbol                        | Quantity | Avg Cost |  Price |        1Y Target | Market Value | Gain/Loss | Gain/Loss % | Dividends | Weight |
+-------------------------------+----------+----------+--------+------------------+--------------+-----------+-------------+-----------+--------+
| ACME (Acme Corp)              |      100 |   €25.00 | €31.50 | €35.00 (+11.11%) |    €3,150.00 |   €650.00 |     +26.00% |    €42.00 | 50.04% |
| WGT (Widget ETF)              |       50 |   €40.00 | €38.20 |                - |    €1,910.00 |   €-90.00 |      -4.50% |         - | 30.34% |
| FOO (Foo Fund)                |       20 |   €55.00 | €61.75 |                - |    €1,235.00 |   €135.00 |     +12.27% |     €8.50 | 19.62% |
+-------------------------------+----------+----------+--------+------------------+--------------+-----------+-------------+-----------+--------+
| Estimated dividends           |          |          |        |                  |              |           |             |    €50.50 |        |
| Estimated net (26% tax)       |          |          |        |                  |              |           |             |    €37.37 |        |
+-------------------------------+----------+----------+--------+------------------+--------------+-----------+-------------+-----------+--------+
| Realized (capital gain)       |          |          |        |                  |              |    €15.00 |         n/a |           |        |
| Realized net (26% tax)        |          |          |        |                  |              |    €11.10 |         n/a |           |        |
+-------------------------------+----------+----------+--------+------------------+--------------+-----------+-------------+-----------+--------+
| Unrealized (capital gain)     |          |          |        |                  |              |   €695.00 |     +12.41% |           |        |
| Unrealized net (26% tax)      |          |          |        |                  |  €6,114.30 * |   €514.30 |      +9.18% |           |        |
+-------------------------------+----------+----------+--------+------------------+--------------+-----------+-------------+-----------+--------+
| Total (realized + unrealized) |          |          |        |                  |    €6,295.00 |   €760.50 |         n/a |           |        |
| Total net (after tax)         |          |          |        |                  |              |   €562.77 |         n/a |           |        |
+-------------------------------+----------+----------+--------+------------------+--------------+-----------+-------------+-----------+--------+
```

**\* Estimated liquidation value under the configured tax assumptions.**

```text
             Sector Allocation
+------------------+--------------+--------+
| Category         | Market Value | Weight |
+------------------+--------------+--------+
| Technology       |    €3,150.00 | 50.04% |
| Diversified Fund |    €1,910.00 | 30.34% |
| Industrials      |    €1,235.00 | 19.62% |
+------------------+--------------+--------+
```

```text
       Asset Class Allocation
+----------+--------------+--------+
| Category | Market Value | Weight |
+----------+--------------+--------+
| Equity   |    €4,385.00 | 69.66% |
| ETF      |    €1,910.00 | 30.34% |
+----------+--------------+--------+
```

```text
          Geographic Allocation
+---------------+--------------+--------+
| Category      | Market Value | Weight |
+---------------+--------------+--------+
| United States |    €3,150.00 | 50.04% |
| Germany       |    €1,999.00 | 31.76% |
| Unknown       |    €1,146.00 | 18.20% |
+---------------+--------------+--------+
```

```text
        Currency Allocation
+----------+--------------+--------+
| Category | Market Value | Weight |
+----------+--------------+--------+
| USD      |    €3,150.00 | 50.04% |
| EUR      |    €3,145.00 | 49.96% |
+----------+--------------+--------+
```

</div>

## Simulating a hypothetical purchase

Use `--simulate SYMBOL:AMOUNT` to preview how buying a position would affect the report, without touching your real data or the CSV in `data/`. `AMOUNT` is in EUR and is converted at the current spot rate if the ticker trades in another currency.

```sh
uv run investment-tracker --no-pdf --simulate EUDF.DE:1500
```

Repeat the flag to simulate multiple purchases at once:

```sh
uv run investment-tracker --no-pdf --simulate EUDF.DE:1500 --simulate NVDA:500
```

The simulated position is added at its current market price (so it starts at €0 gain/loss) and is marked with a `†` in the Positions table and a footnote, so it's never confused with a real holding.

## Reconciling Trade Republic buys with Yahoo Finance

Yahoo Finance's portfolio CSV doesn't always match Trade Republic's records: Trade Republic reports everything in EUR (converting foreign-currency trades and folding in fees), while Yahoo Finance expects the purchase price in the stock's own native trading currency (e.g. USD for a US stock). Trade Republic can also split a single purchase into multiple execution rows.

`investment-tracker-reconcile` reads a Trade Republic "Transaction export.csv", combines split BUY executions of the same stock within the same minute, and computes the fee-inclusive average buy price, total shares, and trade date needed for Yahoo Finance's "Purchase Price" / "Quantity" / "Trade Date" fields. The average price is converted back into the stock's native currency using the historical EUR exchange rate on the trade date, and shown with its currency symbol (e.g. `$229.07`) so you know which currency to enter it in.

```sh
uv run investment-tracker-reconcile --file "Transaction export.csv"
```

This only prints a table to the terminal — it doesn't modify `data/` or any tracked file. You'll still need to map each ISIN to its Yahoo Finance ticker yourself.
