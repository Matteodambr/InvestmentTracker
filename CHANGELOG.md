# Changelog

## 1.1.0 (unreleased)

### Added

- Local dashboard (`--dashboard`) with holdings, performance, allocation and fund charges.
- Time-weighted returns by range, month and year, compared with the benchmark funds,
  and gains by instrument split into price, exchange rate and income.
- Recurring fund charges with their source, coverage and estimated cost in EUR.
- Versioned JSON report (`--json`), format 1.1.
- Private local store for market data, validated exports and daily valuations, with
  incremental refresh, `--refresh` and `--offline`.
- `--apply-split`, and detection of exports that still use share units from before a split.
- Optional daily check for a newer release when the dashboard opens.

### Changed

- The whole export is validated before any market request. Oversells, malformed rows and
  same-day buys and sells of one symbol now stop the run.
- Realised gains and estimated dividends include fully sold positions.
- Trades and dividends use the exchange rate of their own date.
- A missing price or exchange rate withholds the affected totals. It no longer counts as
  zero or as a 1:1 rate.

These corrections can change gains, dividends and history compared with version 1.0.
