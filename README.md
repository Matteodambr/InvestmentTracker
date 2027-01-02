# InvestmentTracker

See how your Yahoo Finance portfolio is really doing: value, gains, returns against the
market, allocation and fund costs, on a private page on your own computer.

![Dashboard with a fictional portfolio](docs/dashboard.png)

*Fictional data.*

## Get started

1. **Install [uv](https://docs.astral.sh/uv/getting-started/installation/)**, then download
   this project and open a terminal in its folder.
2. **Run**

   ```sh
   uv run investment-tracker --dashboard
   ```

3. Your browser opens by itself. **Drag your Yahoo Finance CSV onto the page.**

The first time takes about 30 seconds, and later starts are faster. The dashboard remembers
your CSV. When you have a new export, drag it onto the page.

## More you can do

| I want to | Run |
|---|---|
| Save a PDF report | `uv run investment-tracker` |
| See the report in the terminal only | `uv run investment-tracker --no-pdf` |
| Try out a purchase of €500 | `uv run investment-tracker --dashboard --simulate AAPL:500` |
| Work without internet | `uv run investment-tracker --dashboard --offline` |

The [user guide](docs/guide.md) covers settings, fund costs, stock splits and how the
figures are calculated.

## Privacy

Your CSV and results stay on your computer. Only the ticker symbols are sent to Yahoo
Finance, to get prices. The dashboard also asks GitHub once a day whether a newer version
exists, which you can turn off in `config.toml`.

The figures are estimates, not tax or investment advice.
