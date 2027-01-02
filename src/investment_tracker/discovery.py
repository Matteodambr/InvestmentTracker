from pathlib import Path

DEFAULT_DATA_DIR = Path("data")


class NoPortfolioError(FileNotFoundError):
    """There is no export to read yet."""


def find_portfolio_csv(data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    if not data_dir.is_dir():
        raise NoPortfolioError(
            f"Data directory '{data_dir}' does not exist. "
            f"Create it and place your exported Yahoo Finance portfolio CSV inside."
        )

    csv_files = sorted(data_dir.glob("*.csv"))

    if not csv_files:
        raise NoPortfolioError(
            f"No CSV file found in '{data_dir}'. "
            f"Export your portfolio from Yahoo Finance and place the CSV there."
        )

    if len(csv_files) > 1:
        names = ", ".join(f.name for f in csv_files)
        raise ValueError(
            f"Expected exactly one CSV file in '{data_dir}', found {len(csv_files)}: {names}. "
            f"Remove the extras or pass --file to specify which one to use."
        )

    return csv_files[0]
