"""Accept a portfolio export only after the whole file has been validated."""

import hashlib
import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from investment_tracker.importer import PortfolioImportError, Split, parse_portfolio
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
    path: Path, store: Store, *, alias: str, splits: tuple[Split, ...] = ()
) -> ReceivedExport:
    """Validate the original bytes, then keep a private copy. A bad file changes nothing."""
    try:
        raw = _read_finished(path)
        with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline="") as source:
            if not parse_portfolio(source, splits=splits).trades:
                raise PortfolioImportError("No transactions found in the portfolio file.")
    except PortfolioImportError as exc:
        raise PortfolioImportError(f"{exc}{last_valid_export(store, alias)}") from None
    export, new = store.record_export(alias, hashlib.sha256(raw).hexdigest(), raw)
    return ReceivedExport(raw, export.first_received_at, new)
