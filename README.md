# InvestmentTracker

Shows your current investment positions, gain/loss, and sector/asset-class allocation, using a Yahoo Finance portfolio export enriched with live prices via `yfinance`.

## Usage

1. In Yahoo Finance, go to your portfolio and export it to CSV (Portfolio → download/export icon).
2. Place the exported CSV in the `data/` directory (exactly one CSV file should be there).
3. Run:

   ```sh
   uv sync
   uv run investment-tracker
   ```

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

## Historical charts (PDF only)

When exporting to PDF, the report also includes:

- **Portfolio value vs. benchmarks** — reconstructed daily from your transaction history since your first trade, compared against the S&P 500 (`CSPX.L`), MSCI World (`SWDA.L`), MSCI ACWI (`SSAC.L`), and Euro Stoxx 50 (`EXW1.DE`). Each benchmark line simulates investing your actual contributions, on the days you made them, into that benchmark instead — so the comparison is fair to contribution timing, not just a rebased index. Invested capital (net cash you've put in via BUYs, net of SELLs) is plotted as a separate dashed line so new deposits are never mistaken for investment gains.
- **Asset allocation over time** — a 100%-stacked view of how your equity/ETF/fund/crypto mix has drifted. This applies each holding's *current* asset classification retroactively across its full history, which is a simplification (a symbol's classification essentially never changes) but worth knowing about.
- **Dividend income by year** — stacked bars by symbol (top holdings + "Other"), with a line showing the yearly total.

These require additional historical price lookups via `yfinance` (one bulk call per symbol/currency/benchmark, not per day) and are skipped entirely with `--no-pdf`.

## Notes

- The exported CSV is a transaction history, not a snapshot of current holdings — the tool aggregates BUY/SELL rows per symbol (average-cost method) into net positions. Rows without a transaction type (e.g. watchlist entries) are ignored.
- Current prices, sector, industry, and asset class are fetched live from Yahoo Finance via `yfinance`, not read from the CSV.
- Dividends received are computed by replaying each symbol's historical per-share dividend payments (`yfinance`) against the shares actually held on each ex-dividend date, based on your BUY/SELL transaction history. The yearly breakdown used for the dividend chart converts each year's amount at today's spot EUR rate, not the historical rate for that year — an approximation, consistent with how current dividend totals are already converted.
- The Currency Allocation table groups each holding by the currency it trades in (e.g. a USD-listed ETF counts fully as USD exposure), not by look-through economic exposure of its underlying holdings.
- Tax figures (the "Net" row) apply a flat 26% Italian "imposta sostitutiva" to both capital gains and dividends. This is a simplification: foreign-source dividends (e.g. US, German stocks) are also subject to withholding tax in the source country before reaching you, which this report does not model. Treat the Net figures as an approximation, not a precise tax calculation.
- Portfolio CSVs in `data/` are gitignored since they contain personal financial data.
