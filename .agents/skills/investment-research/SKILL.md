---
name: investment-research
description: Research investment ideas against the user's goals and outlook, compare funds or other instruments, review portfolio exposure, and use InvestmentTracker to model hypothetical EUR purchases when a portfolio export and usable market data are available.
---

# Investment research

Invoke this skill from the InvestmentTracker checkout with
`$investment-research` and the decision you want to make. For a portfolio
review, identify the latest Yahoo Finance CSV or provide approximate holdings
and weights. The manual CSV export works for this workflow.

## Establish the decision

- Identify what the user wants to decide, such as investing a new contribution, changing an existing allocation, or evaluating a specific fund. Use details already supplied in the conversation.
- Ask for missing details only when they materially affect the decision. Useful inputs include age range, goal and time horizon, tax residence, spending currency, liquidity needs, investable amount or contribution range, and tolerance and capacity for a drawdown. Use stated assumptions and conditional options if an answer can still be useful. For example, when drawdown tolerance is unknown, show what a stated market drop would mean for the portfolio. Keep personal details and portfolio data out of tracked files and external queries. Use public instrument identifiers for market-data requests.
- Clarify which parts of the user's outlook are goals, forecast assumptions, or firm constraints. Use age as context for the timeline and avoid assigning risk tolerance by age alone. Consider what happens if the user's market view is early or wrong.

## Choose the portfolio focus

- If the user names a focus, use it directly. Identify whether they want to add, reduce, or simply understand the exposure when that distinction would change the comparison.
- For an open-ended portfolio review, start with the available holdings and identify the concentrations and overlaps supported by the data. Offer a general diversification review and up to two targeted options grounded in what you found, such as examining a sector already held through several ETFs or comparing exposure to a different region. Ask one short focus question if the choice would materially change the recommendations.
- If the user has no preference or asks for a general review, proceed with diversification as the default. Keep unfamiliar or underrepresented sectors optional. Evaluate whether they serve the user's goals and how they would change existing exposure before suggesting a purchase.

## Verify and compare candidates

- Start with a baseline that fits the decision, such as a diversified allocation or the current portfolio. When allocating a new contribution, include buying more of an existing diversified holding as a candidate if one fits the goal. Compare it with alternatives that address a concrete gap, such as excess concentration or the need for lower volatility. For a thematic idea, show what exposure it adds and what is already present in the baseline.
- Use market-data tools if available. Use the tracker’s Yahoo Finance data for quotes, FX and history when it is reachable. For fund facts and holdings, prefer the issuer's current factsheet, key information document or holdings file. For tax or eligibility details, prefer official guidance or broker documentation relevant to the user's residence and account. Share source links and observation dates. Describe any unavailable or stale data and continue with conditional analysis when useful.
- Verify a fund's name, ISIN, listing and trading currency. Compare the underlying exposure, diversification, ongoing charges, distribution policy, hedging and material risks where relevant. Check broker availability and local eligibility before treating a product as accessible. Distinguish trading currency from the currency exposure of underlying assets.
- Use explicit assumptions for scenario math. Show likely effects on concentration and allocation under the user's outlook and an adverse scenario. Give ranges or sensitivity to assumptions where helpful. Treat analyst targets and historical performance as context with limitations.

## Use InvestmentTracker when useful

Run from the repository root. Start with the actual portfolio, then use a separate invocation for each proposed basket. Repeated `--simulate` flags within one invocation add purchases to the same basket. Amounts are in EUR. Substitute the user-approved file, verified ticker and desired scenario amount in the examples.

```sh
uv run investment-tracker --file "$PORTFOLIO_CSV" --terminal
uv run investment-tracker --file "$PORTFOLIO_CSV" --terminal --simulate '<TICKER>:<AMOUNT_EUR>'
```

- The CLI adds new capital to open positions. For changes funded by selling holdings or spending cash already counted in the portfolio, calculate the scenario separately with explicit assumptions. When a simulated purchase shares a ticker with a current position, combine the two rows for exposure math and use the baseline for realized gains, dividends and history. Match the candidate using the ticker and scenario amount if the terminal truncates the simulation marker.
- Review warnings and check the coverage of the underlying data before using totals or allocations. A missing quote or exchange rate withholds the affected totals, a failed refresh reuses older stored data, and fund country data can cover only top holdings. Leave affected figures unverified when necessary. Use issuer holdings for fund overlap and identify the portion covered.
- If no CSV is available, use a user-supplied holdings summary or compare candidates on a standalone basis. Keep assumptions explicit. Limit activity to read-only research and hypothetical scenarios.

## Present the result

- State the user's goal, constraints and assumptions. Give a short list of options with a clear rationale, material drawbacks and conditions that would change the ranking. Explain the ranking in terms of the user's goal and existing exposure.
- For an allocation comparison, give the baseline, the proposed amount, the before and after weights, and the remaining uncertainties. If verified data is insufficient for a product shortlist, give candidate categories and say what evidence would let you narrow them down.
