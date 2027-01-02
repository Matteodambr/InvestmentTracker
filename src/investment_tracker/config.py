import sys
import tomllib
from dataclasses import dataclass
from datetime import timedelta
from functools import cache
from pathlib import Path

_DEFAULT_CAPITAL_GAINS_TAX_RATE = 0.26
_DEFAULT_DIVIDENDS_TAX_RATE = 0.26
_DEFAULT_OFFSET_LOSSES = True
_DEFAULT_US_WITHHOLDING_RATE = 0.15
_DEFAULT_STAMP_DUTY_RATE = 0.002

_CONFIG_PATH = Path("config.toml")


@dataclass
class TaxConfig:
    capital_gains_tax_rate: float = _DEFAULT_CAPITAL_GAINS_TAX_RATE
    dividends_tax_rate: float = _DEFAULT_DIVIDENDS_TAX_RATE
    # Italian "minusvalenze": capital losses on some positions can offset
    # capital gains on others, so unrealized tax is only owed on the
    # portfolio's net gain across all still-held positions, not per position.
    offset_losses: bool = _DEFAULT_OFFSET_LOSSES
    # Taken in the United States before dividends_tax_rate applies to the rest.
    us_dividend_withholding_rate: float = _DEFAULT_US_WITHHOLDING_RATE
    # Italian "imposta di bollo", per year on the value of the holdings.
    stamp_duty_rate: float = _DEFAULT_STAMP_DUTY_RATE

    def dividend_share_kept(self, country: str | None) -> float:
        withheld = self.us_dividend_withholding_rate if country == "United States" else 0.0
        return (1 - withheld) * (1 - self.dividends_tax_rate)


REFRESH_MODES = ("auto", "manual", "offline", "refresh")


@dataclass(frozen=True)
class RefreshConfig:
    """When stored market data is requested again.

    auto: once older than the limits below. manual: only if nothing is stored.
    offline: never. refresh: always, once per run.
    """

    mode: str = "auto"
    quotes_max_age: timedelta = timedelta(minutes=15)
    metadata_max_age: timedelta = timedelta(days=7)


@cache
def _read_config(config_path: Path) -> dict:
    if not config_path.is_file():
        return {}
    try:
        with config_path.open("rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        print(f"Warning: could not parse {config_path}: {exc}; using default settings", file=sys.stderr)
        return {}


def load_tax_config(config_path: Path = _CONFIG_PATH) -> TaxConfig:
    data = _read_config(config_path)
    return TaxConfig(
        capital_gains_tax_rate=data.get("capital_gains_tax_rate", _DEFAULT_CAPITAL_GAINS_TAX_RATE),
        dividends_tax_rate=data.get("dividends_tax_rate", _DEFAULT_DIVIDENDS_TAX_RATE),
        offset_losses=data.get("offset_losses", _DEFAULT_OFFSET_LOSSES),
        us_dividend_withholding_rate=data.get(
            "us_dividend_withholding_rate", _DEFAULT_US_WITHHOLDING_RATE),
        stamp_duty_rate=data.get("stamp_duty_rate", _DEFAULT_STAMP_DUTY_RATE),
    )


def load_saved_splits(home: Path, alias: str) -> tuple[str, ...]:
    """Confirmed splits, kept beside the private data because they name holdings."""
    path = home / "portfolios.toml"
    if not path.is_file():
        return ()
    try:
        with path.open("rb") as f:
            specs = tomllib.load(f).get(alias, {}).get("apply_splits", [])
    except (tomllib.TOMLDecodeError, AttributeError) as exc:
        raise ValueError(f"Could not read {path}: {exc}") from None
    if not isinstance(specs, list) or not all(isinstance(spec, str) for spec in specs):
        raise ValueError(f"Expected apply_splits to be a list of SYMBOL:YYYYMMDD:RATIO in {path}.")
    return tuple(specs)


def load_update_check(config_path: Path = _CONFIG_PATH) -> bool:
    return _read_config(config_path).get("check_for_updates", True) is True


def load_refresh_config(config_path: Path = _CONFIG_PATH, *, mode: str | None = None) -> RefreshConfig:
    """Read the [refresh] table. A mode chosen for this run takes precedence."""
    data = _read_config(config_path).get("refresh", {})
    if not isinstance(data, dict):
        raise ValueError("Expected a [refresh] table in config.toml.")
    chosen = mode or data.get("mode", "auto")
    if chosen not in REFRESH_MODES:
        raise ValueError("Set refresh mode to auto, manual or offline in config.toml.")
    ages = (data.get("quotes_max_age_minutes", 15), data.get("metadata_max_age_days", 7))
    if any(isinstance(age, bool) or not isinstance(age, (int, float)) or not 0 <= age < 36500 for age in ages):
        raise ValueError("Refresh ages in config.toml must be non-negative numbers.")
    return RefreshConfig(chosen, timedelta(minutes=ages[0]), timedelta(days=ages[1]))
