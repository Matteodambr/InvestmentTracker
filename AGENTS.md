# InvestmentTracker: agent instructions

Python CLI that turns a Yahoo Finance portfolio export into a report (terminal and PDF). Run commands from the repository root with `uv`. See `docs/guide.md` for full usage. Keep `README.md` short: load a CSV, open the dashboard.

## What requests mean

| Request | Do this |
|---|---|
| "update", "refresh", "run the report" | `uv run investment-tracker --pdf`; this rewrites `portfolio_report.pdf` |
| "open the dashboard" | `uv run investment-tracker` (runs until stopped) |
| "refresh now", "latest prices" | Add `--refresh`. Without it, quotes up to 15 minutes old are reused |
| No internet, or reproduce the last figures | Add `--offline` |
| "what if I buy X?" | `uv run investment-tracker --terminal --simulate TICKER:AMOUNT_EUR` (repeat the flag for several purchases) |
| Match Trade Republic buys to Yahoo | `uv run investment-tracker-reconcile --file "Transaction export.csv"` |
| Investment ideas, fund comparisons, portfolio review | Follow `.agents/skills/investment-research/SKILL.md` |

"Update" on its own does not mean upgrading dependencies or changing code.

## Updating the report

1. The user exports the CSV from Yahoo Finance by hand. They drag it onto the dashboard or put it in `data/`, and the most recently added one is used. `data/` may hold only one CSV; if there are several, ask which to use and pass it with `--file`.
2. Run the command. It needs internet access for market data, and Chrome or Chromium for the PDF.
3. Read the output for warnings. A missing quote or exchange rate withholds the affected totals (`n/a`), and a failed refresh reuses older stored data. Say which figures are missing or out of date.
4. Summarize: portfolio value, unrealized gain, total gain before and after tax, best and worst positions, and anything odd, such as CSV rows with no quantity (these are left out of the report).

## Rules

- Use `--terminal` for simulations. With `--pdf` they overwrite the real report.
- Do not edit the CSV in `data/` unless asked.
- Market data, validated exports and daily valuations are stored in `~/.local/share/investment-tracker/`. Do not delete or edit them unless asked.
- Portfolio data is private. CSVs and `portfolio_report.pdf` are gitignored: never commit them, and never put holdings or amounts in tracked files or web searches.
- Commits, pull requests, tags and releases carry only the user's own git account. Never add an agent as author or co-author, or a "generated with" line.
- When quoting a return, use "return on your money", and compare it with the same money put into the benchmark. Do not quote the time-weighted return in the JSON report as the user's own return.
- Tax rates are set in `config.toml`. Net figures are estimates.
