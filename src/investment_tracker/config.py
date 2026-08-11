import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

_DEFAULT_CAPITAL_GAINS_TAX_RATE = 0.26
_DEFAULT_DIVIDENDS_TAX_RATE = 0.26
_DEFAULT_OFFSET_LOSSES = True

_CONFIG_PATH = Path("config.toml")


@dataclass
class TaxConfig:
    capital_gains_tax_rate: float = _DEFAULT_CAPITAL_GAINS_TAX_RATE
    dividends_tax_rate: float = _DEFAULT_DIVIDENDS_TAX_RATE
    # Italian "minusvalenze": capital losses on some positions can offset
    # capital gains on others, so unrealized tax is only owed on the
    # portfolio's net gain across all still-held positions, not per position.
    offset_losses: bool = _DEFAULT_OFFSET_LOSSES


def load_tax_config(config_path: Path = _CONFIG_PATH) -> TaxConfig:
    if not config_path.is_file():
        return TaxConfig()

    try:
        with config_path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        print(f"Warning: could not parse {config_path}: {exc}; using default tax rates", file=sys.stderr)
        return TaxConfig()

    return TaxConfig(
        capital_gains_tax_rate=data.get("capital_gains_tax_rate", _DEFAULT_CAPITAL_GAINS_TAX_RATE),
        dividends_tax_rate=data.get("dividends_tax_rate", _DEFAULT_DIVIDENDS_TAX_RATE),
        offset_losses=data.get("offset_losses", _DEFAULT_OFFSET_LOSSES),
    )
