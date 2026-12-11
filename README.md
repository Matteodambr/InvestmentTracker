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

## Refresh directly from Yahoo Finance

The optional refresh command opens your Yahoo Finance portfolio, downloads its
transaction CSV and runs the report. It works with a dedicated Chromium profile
on your computer or on the cloud desktop.

1. From the repository root, install the optional browser tools:

   ```sh
   uv run --extra yahoo playwright install --no-shell chromium
   ```

2. Set the URL to the portfolio you normally export. From a terminal on the
   cloud desktop, run the sign-in command, finish signing in and accepting
   consent in the browser, then press Enter in the terminal.

   ```sh
   export YAHOO_FINANCE_PORTFOLIO_URL='https://finance.yahoo.com/portfolio/your-portfolio-id/view'
   uv run --extra yahoo investment-tracker-refresh --sign-in
   ```

3. With the same URL set, run the refresh whenever you want a new report:

   ```sh
   uv run --extra yahoo investment-tracker-refresh
   ```

   Use `--no-pdf` for terminal output only or `--headed` to see the browser
   during the refresh. You can also pass the URL with `--portfolio-url`.

The latest valid export goes to `data/yahoo-refresh/portfolio.csv` by default.
If a download fails or the CSV is invalid, the command keeps the prior export
and exits. If Yahoo requests sign-in again, repeat step 2. The browser profile
defaults to `~/.local/share/investment-tracker/yahoo-browser` (or its equivalent
under `XDG_DATA_HOME`). Use the same `--profile` path for setup and refresh if
you override it. A new cloud environment may require signing in again.

The command looks for a control labeled Download or Export. If Yahoo changes
the control or there are multiple matches, use `--headed` to inspect the
portfolio page and `--export-selector` to specify the export control's CSS
selector.

### Use a dedicated Google Chrome profile

If Yahoo sign-in fails in the Playwright window, try signing in through an
installed Google Chrome on a desktop you can use again. On Linux, run these
commands from the repository root with the portfolio URL set as above:

```sh
profile="${XDG_DATA_HOME:-$HOME/.local/share}/investment-tracker/yahoo-chrome"
mkdir -p -m 700 "$profile"
google-chrome --user-data-dir="$profile" "$YAHOO_FINANCE_PORTFOLIO_URL"
```

Sign in and open your portfolio. Close all windows for this dedicated profile
before running the refresh so that Chrome releases the profile:

```sh
uv run --extra yahoo investment-tracker-refresh --browser chrome --profile "$profile"
```

Use the same Chrome profile and OS account for future refreshes. The Chrome
option uses the installed browser, so you can skip the Playwright Chromium
installation for this setup. Keep the profile outside the repository.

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
| Realized (dividends)          |          |          |        |                  |              |           |             |    €50.50 |        |
| Realized net (26% tax)        |          |          |        |                  |              |           |             |    €37.37 |        |
+-------------------------------+----------+----------+--------+------------------+--------------+-----------+-------------+-----------+--------+
| Realized (capital gain)       |          |          |        |                  |              |    €15.00 |      +0.27% |           |        |
| Realized net (26% tax)        |          |          |        |                  |              |    €11.10 |      +0.20% |           |        |
+-------------------------------+----------+----------+--------+------------------+--------------+-----------+-------------+-----------+--------+
| Unrealized (capital gain)     |          |          |        |                  |              |   €695.00 |     +12.41% |           |        |
| Unrealized net (26% tax)      |          |          |        |                  |  €6,114.30 * |   €514.30 |      +9.18% |           |        |
+-------------------------------+----------+----------+--------+------------------+--------------+-----------+-------------+-----------+--------+
| Total (realized + unrealized) |          |          |        |                  |    €6,360.50 |   €760.50 |     +13.58% |           |        |
| Total net (after tax)         |          |          |        |                  |    €6,162.77 |   €562.77 |     +10.05% |           |        |
+-------------------------------+----------+----------+--------+------------------+--------------+-----------+-------------+-----------+--------+
```

**\* Money received if everything were sold in this moment (current market value minus 26% tax on capital gain).**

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
uv run investment-tracker --simulate EUDF.DE:1500
```

Repeat the flag to simulate multiple purchases at once:

```sh
uv run investment-tracker --simulate EUDF.DE:1500 --simulate NVDA:500
```

The simulated position is added at its current market price (so it starts at €0 gain/loss) and is marked with a `†` in the Positions table and a footnote, so it's never confused with a real holding.

## Reconciling Trade Republic buys with Yahoo Finance

Yahoo Finance's portfolio CSV doesn't always match Trade Republic's records: Trade Republic reports everything in EUR (converting foreign-currency trades and folding in fees), while Yahoo Finance expects the purchase price in the stock's own native trading currency (e.g. USD for a US stock). Trade Republic can also split a single purchase into multiple execution rows.

`investment-tracker-reconcile` reads a Trade Republic "Transaction export.csv", combines split BUY executions of the same stock within the same minute, and computes the fee-inclusive average buy price, total shares, and trade date needed for Yahoo Finance's "Purchase Price" / "Quantity" / "Trade Date" fields. The average price is converted back into the stock's native currency using the historical EUR exchange rate on the trade date, and shown with its currency symbol (e.g. `$229.07`) so you know which currency to enter it in.

```sh
uv run investment-tracker-reconcile --file "Transaction export.csv"
```

This only prints a table to the terminal — it doesn't modify `data/` or any tracked file. You'll still need to map each ISIN to its Yahoo Finance ticker yourself.
