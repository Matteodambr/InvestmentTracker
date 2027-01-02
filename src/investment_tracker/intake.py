"""Accept a portfolio export only after the whole file has been validated."""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from investment_tracker.importer import PortfolioImportError, Split
from investment_tracker.market import MarketData, market_session
from investment_tracker.splits import adjust_portfolio
from investment_tracker.store import Store

_DOWNLOAD_SUFFIXES = (".crdownload", ".part", ".download")


@dataclass(frozen=True)
class ReceivedExport:
    raw: bytes
    first_received_at: datetime
    new: bool


def _read_finished(path: Path) -> bytes:
    for suffix in _DOWNLOAD_SUFFIXES:
        if path.with_name(path.name + suffix).exists():
            raise PortfolioImportError("The CSV is still downloading. Try again when it finishes.")
    before = path.stat()
    raw = path.read_bytes()
    after = path.stat()
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, len(raw)):
        raise PortfolioImportError("The CSV changed while being read. Try again.")
    return raw


def last_valid_export(store: Store, alias: str) -> str:
    """A hint for error messages. The caller decides whether to reuse the earlier file."""
    export = store.last_export(alias)
    if export is None or not export.path.is_file():
        return ""
    return (
        f" The last valid export, received {export.last_received_at:%Y-%m-%d %H:%M} UTC, "
        f"is kept at {export.path}."
    )


def receive_export(
    source: Path | bytes, store: Store, market: MarketData, *, alias: str,
    splits: tuple[Split, ...] = (),
) -> ReceivedExport:
    """Validate the original bytes, then keep a private copy. A bad file changes nothing."""
    try:
        raw = source if isinstance(source, bytes) else _read_finished(source)
        with market_session(market):
            adjust_portfolio(raw, splits)
    except PortfolioImportError as exc:
        hint = "" if isinstance(source, bytes) else last_valid_export(store, alias)
        raise PortfolioImportError(f"{exc}{hint}") from None
    export, new = store.record_export(alias, hashlib.sha256(raw).hexdigest(), raw)
    return ReceivedExport(raw, export.first_received_at, new)
