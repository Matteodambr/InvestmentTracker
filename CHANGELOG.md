# Changelog

## 1.5.0 (2027-01-02)

### Added

- Overview separates realised gain (from what you sold) and unrealised gain (on what you still
  own), both after tax, and shows how they add up to your gain after tax.
- Holdings after tax: about what you would receive if you sold everything now.
- A Realised gains view with both gains over time, realised gain by period and every sale.
- Holdings lists sold positions, and shows realised and unrealised gain after tax.
- The JSON report includes the cost and realised gain of each sale.

### Changed

- Gain after tax now follows the selected range, like the other figures. It used to count
  from your first purchase always.

## 1.4.0 (2027-01-02)

### Added

- Gain after tax on the dashboard, with a table that shows each tax.
- After-tax figures now include the yearly stamp duty (0.2%) and the 15% taken in the US from
  dividends of US companies. Both rates can be changed in `config.toml`.

### Changed

- The number of open positions has moved into the Holdings value box.

## 1.3.1 (2027-01-02)

### Changed

- Selecting a position shows its chart only for the time you held it. Choosing instruments
  in the filter also starts every view at their first purchase.

## 1.3.0 (2027-01-02)

### Added

- ETF charges shows what each ETF has gained for you, next to what it has charged.
- Holdings are green when gaining, red when losing and black when no longer held.

### Fixed

- A wrong one-day price from Yahoo no longer shows as a spike in the history. It is listed in
  the data notes.

### Changed

- Benchmark comparisons now show what you would have gained by putting the same money into
  that fund on the same days. They replace the time-weighted return, which could be far
  above the return on your own money. The JSON report still includes both.

## 1.2.1 (2027-01-02)

### Fixed

- "Net invested" could drop below zero after selling at a profit. It is now "Money put in",
  which counts only new money and never falls, in the dashboard and the PDF chart. Returns
  and gains are unchanged.
- Period results list what you bought and sold in separate columns instead of a net amount
  that could be negative.

## 1.2.0 (2027-01-02)

### Added

- A question mark beside figures that need explaining. Point at it to read what they mean.
- Return on your money: your gain compared with what you put in. It is now the main return
  on the dashboard, and is also in the terminal, PDF and JSON reports.
- Dividends after tax.

### Changed

- The overview shows net invested instead of the change in value, and compares you with the
  benchmark in one place, as a yearly average for ranges over a year.
- The Dividends view says clearly that only dividends paid out to you are counted.
  Accumulating ETFs were never included.
- Fund charges are now called ETF charges.

## 1.1.0 (2027-01-02)

### Added

- Local dashboard with holdings, performance, allocation and fund charges.
- Drag a CSV onto the dashboard to load it. Without a CSV, the dashboard opens and asks for one.
- Time-weighted returns by range, month and year, compared with the benchmark funds,
  and gains by instrument split into price, exchange rate and income.
- Dividends view with estimated income by month and instrument in a year-by-month calendar.
- Recurring fund charges with their source, coverage and estimated cost in EUR.
- Versioned JSON report (`--json`), format 1.1.
- Private local store for market data, validated exports and daily valuations, with
  incremental refresh, `--refresh` and `--offline`.
- Automatic stock split adjustment when trade prices show that the export still uses
  older share units. `--apply-split` settles the unclear cases.
- Optional daily check for a newer release when the dashboard opens.

### Changed

- `uv run investment-tracker` now opens the dashboard. Use `--pdf` to save the PDF report it used
  to write, or `--terminal` (also `--no-pdf`) to print the report only.
- Every row of the export is validated before any market request. Oversells, malformed rows and
  same-day buys and sells of one symbol now stop the run.
- Realised gains and estimated dividends include fully sold positions.
- Trades and dividends use the exchange rate of their own date.
- A missing price or exchange rate withholds the affected totals. It no longer counts as
  zero or as a 1:1 rate.

These corrections can change gains, dividends and history compared with version 1.0.
