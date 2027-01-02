# User guide

You only need the [README](../README.md) to get started. Open a topic below when you
need it.

## Everyday use

<details>
<summary><b>Using the dashboard</b></summary>

- Point at a **?** to see what a figure means.
- The filters at the top apply to every view. Filtered values are labelled as subtotals.
- In Performance, click a bar to zoom into that period. In Holdings, click a row to see
  its trades and its value while you held it.
- Realised gains lists every sale and its result, and shows when paper gains became final.
- Drag a CSV anywhere on the page to show it. It is checked first, so a damaged file never
  replaces your current report.
- **Refresh now** gets current prices, and reads a newer CSV if you put one in the `data`
  folder. If it fails, the previous figures stay on screen with the reason.
- **Data notes** lists anything missing or adjusted.
- Only your computer can open the page. Press Ctrl+C in the terminal to stop it.

| Option | Effect |
|---|---|
| `--no-browser` | Do not open the browser |
| `--port 8060` | Use a fixed port. Otherwise the first free one from 8050 is used |

</details>

<details>
<summary><b>Reading the dividend calendar</b></summary>

The Dividends view shows the cash dividends paid out to you, by month and by instrument.
ETFs that reinvest their dividends (accumulating) pay you nothing, so they are not counted.

- A dividend counts in the month of its ex-dividend date. The money usually arrives later.
- Your CSV does not list payments, so amounts are worked out from the shares you held.
  Your broker's figures can differ slightly. The calendar is before tax.
- Instruments without dividend data are named and left out, not counted as zero.
- Future dividends are not predicted.

</details>

<details>
<summary><b>Choosing which CSV is used</b></summary>

A CSV dragged onto the dashboard is copied to the private storage folder and used from then
on, also for the terminal and PDF reports. You can also keep one CSV in the `data` folder.
If you have done both, the most recently added one is used.

To use a file from anywhere else:

```sh
uv run investment-tracker --file /path/to/portfolio.csv
```

</details>

<details>
<summary><b>Trying out a purchase</b></summary>

Give a Yahoo ticker and an amount in EUR. Repeat the option for several purchases. Your
CSV does not change, and simulated rows are marked with †.

```sh
uv run investment-tracker --simulate AAPL:500 --simulate GOOGL:500
```

Add `--terminal` to see the result in the terminal instead. Avoid `--pdf` here, because the
simulation would replace your PDF report.

</details>

<details>
<summary><b>Saving a PDF or JSON file</b></summary>

```sh
uv run investment-tracker --pdf                # portfolio_report.pdf
uv run investment-tracker --pdf january.pdf    # another name
uv run investment-tracker --json report.json   # data for other programs
```

The PDF needs Chrome or Chromium. Add `--no-history` for a quicker report without charts
of the past. A complete JSON report is never replaced by an incomplete or simulated one.
Those are saved beside it, for example as `report.partial.json`. See the
[report format](report-schema.md) for the fields.

</details>

## Settings

<details>
<summary><b>Tax rates</b></summary>

Edit `config.toml`. The defaults are the Italian 26%.

- `capital_gains_tax_rate` and `dividends_tax_rate` set the rates.
- `offset_losses = true` taxes your total gain, so losses reduce it. `false` taxes each
  winning position separately.

- `us_dividend_withholding_rate` is taken first from dividends of US companies (15%).
- `stamp_duty_rate` is the yearly *imposta di bollo* on your holdings (0.2%). Set it to 0 if
  your bank does not charge it.

**Gain after tax** on the dashboard is what would be left of the gain in the selected range if
you sold everything at the end of it. Tax on sales is counted for each instrument separately,
without carrying losses over to others. It is an estimate: withholding in other countries is not included, and your bank may calculate some
taxes differently.

</details>

<details>
<summary><b>How often prices refresh</b></summary>

By default, prices are reused for 15 minutes, dividends and splits for 12 hours, and
company and fund details for 7 days. Change this under `[refresh]` in `config.toml`.

- `--refresh` gets everything now.
- `--offline` uses only what is stored, valued at the time it was collected.

</details>

<details>
<summary><b>ETF costs</b></summary>

ETFs take their ongoing charge out of their price, so your values and returns already
include it. The ETF charges view shows how much that is, next to what each ETF
has gained for you. To judge whether to keep an ETF, compare its annual rate with others that
follow the same index, because the gain comes mostly from the market. It leaves out trading, custody
and tax costs.

Rates come from Yahoo when available. To add a missing rate or past rates, create
`fund_rates.toml` in the [private folder](#where-your-data-is-kept):

```toml
[[rate]]
symbol = "ACME.DE"
annual_pct = 0.20            # 0.20% a year
effective_from = 2024-01-01
source = "https://example.com/acme-factsheet.pdf"
```

When a rate changes, add another entry and keep the old one. Yahoo gives no start date,
so past costs based on its rates are marked with ~.

</details>

<details>
<summary><b>More than one portfolio</b></summary>

Give each one a name, so that their stored results stay apart.

```sh
uv run investment-tracker --file family.csv --portfolio-alias family
```

</details>

## Solving problems

<details>
<summary><b>The CSV is rejected</b></summary>

The message names the line. Each trade needs a Symbol, Trade Date (`YYYYMMDD`), Purchase
Price, Quantity and Transaction Type (`BUY` or `SELL`), with positive numbers.

- **Sale exceeds available shares:** a purchase is missing from the export.
- **Ambiguous same-day order:** a symbol was bought and sold on one day, and the CSV does
  not say which came first.
- **Commission:** leave it empty if the purchase price already includes it.

Symbols without a trade are skipped and counted. The message also says where your last
valid export is kept, so you can use it with `--file`.

</details>

<details>
<summary><b>The report says "Partial" or shows n/a</b></summary>

Something could not be determined, and the data notes say what. Missing amounts are left
out rather than guessed. Common reasons:

- A price or exchange rate is missing or more than five days old. Totals that need it
  show `n/a`.
- An update failed, so earlier data is still in use.
- A benchmark could not copy your trades because your sales were larger than its value.
  This does not affect your own figures.

</details>

<details>
<summary><b>Stock splits</b></summary>

If your CSV still has the share numbers from before a split, the tracker notices from the
prices, corrects the earlier trades and tells you. Your CSV does not change.

If it cannot be sure, it changes nothing and shows the option to use. It asks for very
small or unusual ratios, because Yahoo also lists spin-offs as splits. Check your broker
records, then give the date and new shares per old share, or `1` for no change.

```sh
uv run investment-tracker --apply-split ACME:20240603:2
```

To keep that choice, create `portfolios.toml` in the
[private folder](#where-your-data-is-kept):

```toml
[default]
apply_splits = ["ACME:20240603:2"]
```

Replace `default` with the name of your portfolio if you gave it one.

</details>

## Good to know

<details>
<summary><b>How the figures are calculated</b></summary>

- **Cost** is the average purchase cost, including recorded fees.
- **Exchange rates** are those of the day of each trade or dividend.
- **Gains** include positions you have sold. Market value covers open ones only.
- **Realised gain** comes from what you sold: proceeds after fees, minus the average cost of
  those shares. **Unrealised gain** is the value of what you still own minus its cost.
- **Holdings after tax** is what you would receive if you sold everything now: the value of your
  holdings minus the tax on their gain. Selling fees are not included.
- Realised gain, unrealised gain and dividends, minus stamp duty, add up to your gain after
  tax. In a shorter range, each is its change over that range. Selling at a profit moves the
  profit from unrealised to realised, so the unrealised part can fall without a loss.
- **Dividends** are estimated before tax from the shares you held. They are not confirmed
  payments.
- **Money put in** is the new money you added. Money from a sale is assumed to pay for your
  next purchases, so it is not counted twice and the figure never goes below zero.
- **Return on your money** is your gain divided by the money you put in during the range
  plus the value of your holdings at its start.
- **Benchmark comparisons** show what you would have gained by putting the same money into
  that fund on the same days. Benchmarks are funds in EUR, including their dividends.
- The CSV has no cash balance, so returns cover your holdings only.
- **Country** uses only each fund's largest holdings. The rest is shown as Unknown.

</details>

### Where your data is kept

Prices, copies of valid exports and one valuation per day are stored in
`~/.local/share/investment-tracker/`. Your own `fund_rates.toml` and `portfolios.toml` go
there too. To start again, move `tracker.sqlite3` and `exports/` out of that folder.

<details>
<summary><b>Matching Trade Republic purchases to Yahoo</b></summary>

Trade Republic records everything in EUR and can split one purchase into several rows.
Yahoo expects one price in the stock's own currency. This prints the values to enter:

```sh
uv run investment-tracker-reconcile --file "Transaction export.csv"
```

You still need to find the Yahoo ticker for each ISIN.

</details>

For every option, run `uv run investment-tracker --help`.
