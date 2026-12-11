# InvestmentTracker

## Temporary task: verify the live Yahoo Finance refresh on desktop

On the next desktop session with the repository owner, finish testing the
Yahoo Finance refresh on a device where Yahoo allows the owner to sign in.
The browser download flow and report were tested with a supplied Yahoo CSV.
The live Download button and signed-in session reuse remain unverified
because Yahoo rejected sign-in from the cloud browser.

1. Follow [Refresh directly from Yahoo Finance](README.md#refresh-directly-from-yahoo-finance).
   Have the owner sign in themselves in the dedicated browser profile opened
   by `investment-tracker-refresh --sign-in`.
2. Run `uv run --extra yahoo investment-tracker-refresh --no-pdf` against the
   owner's portfolio. Confirm that it clicks the live Download control,
   saves a fresh, valid CSV, and generates the report from that file. If the
   control differs from the current locator, inspect the live page, update
   the implementation as needed, and rerun the documented command.
3. Run the refresh again in a separate invocation with the same profile to
   verify session reuse. Use the default report options on this run to verify
   PDF output too. Keep portfolio data and browser profiles out of Git.

Once both live runs pass, remove this temporary section. Delete this file if
it contains only this task. If the test is blocked, leave the task in place
and record the specific blocker.
