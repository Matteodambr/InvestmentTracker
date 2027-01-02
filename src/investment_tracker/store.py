"""Private local SQLite store for market data, portfolio exports and valuations.

Everything lives outside the checkout in an owner-only directory. Each write is one
transaction, so an interrupted refresh leaves the previous data in place.
"""

import json
import os
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd

_VERSION = 1
_TABLES = """
CREATE TABLE documents (
    kind TEXT, symbol TEXT, fetched_at TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (kind, symbol)
) WITHOUT ROWID;
-- One security (ISIN) can have several exchange listings (symbols).
CREATE TABLE listings (
    symbol TEXT PRIMARY KEY, isin TEXT, exchange TEXT, currency TEXT,
    quote_type TEXT, name TEXT, checked_at TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE close_series (
    symbol TEXT, adjusted INTEGER, first_day TEXT NOT NULL, fetched_at TEXT NOT NULL,
    PRIMARY KEY (symbol, adjusted)
) WITHOUT ROWID;
CREATE TABLE closes (
    symbol TEXT, adjusted INTEGER, day TEXT, close REAL,
    PRIMARY KEY (symbol, adjusted, day)
) WITHOUT ROWID;
CREATE TABLE exports (
    alias TEXT, sha256 TEXT, file TEXT NOT NULL,
    first_received_at TEXT NOT NULL, last_received_at TEXT NOT NULL,
    PRIMARY KEY (alias, sha256)
) WITHOUT ROWID;
CREATE TABLE valuations (
    alias TEXT, day TEXT, valuation_at TEXT NOT NULL, input_sha256 TEXT NOT NULL,
    baseline_eligible INTEGER NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (alias, day)
) WITHOUT ROWID;
"""


class StoreError(ValueError):
    """The local store cannot be used as it is."""


@dataclass(frozen=True)
class Document:
    fetched_at: datetime
    payload: dict


@dataclass(frozen=True)
class CloseSeries:
    """first_day is the earliest day requested, which can precede the first close."""

    first_day: date
    fetched_at: datetime


@dataclass(frozen=True)
class Export:
    path: Path
    first_received_at: datetime
    last_received_at: datetime


def default_home() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "investment-tracker"


def _private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


class Store:
    def __init__(self, home: Path | None = None):
        """Without a home directory, the store lasts only as long as the process."""
        self.home = home
        target = ":memory:"
        if home is not None:
            path = _private_dir(home) / "tracker.sqlite3"
            path.touch(mode=0o600)
            target = str(path)
        self._db = sqlite3.connect(target, timeout=15)
        try:
            self._prepare()
        except BaseException:
            self._db.close()
            raise

    def _prepare(self) -> None:
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > _VERSION:
            raise StoreError("The local store was created by a newer InvestmentTracker version.")
        if version == 0:
            self._db.executescript(f"BEGIN;{_TABLES}PRAGMA user_version = {_VERSION};COMMIT;")

    def close(self) -> None:
        self._db.close()

    # Market data

    def document(self, kind: str, symbol: str) -> Document | None:
        row = self._db.execute(
            "SELECT fetched_at, payload FROM documents WHERE kind = ? AND symbol = ?",
            (kind, symbol),
        ).fetchone()
        return None if row is None else Document(datetime.fromisoformat(row[0]), json.loads(row[1]))

    def save_document(self, kind: str, symbol: str, payload: dict, fetched_at: datetime) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?)",
                (kind, symbol, fetched_at.isoformat(), json.dumps(payload, default=str)),
            )

    def save_listing(self, symbol: str, info: dict, checked_at: datetime) -> None:
        """An ISIN already on record survives a response that omits it."""
        with self._db:
            self._db.execute(
                "INSERT INTO listings VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (symbol) DO UPDATE SET "
                "isin = COALESCE(excluded.isin, isin), exchange = excluded.exchange, "
                "currency = excluded.currency, quote_type = excluded.quote_type, "
                "name = excluded.name, checked_at = excluded.checked_at",
                (
                    symbol, info.get("isin"), info.get("exchange"), info.get("currency"),
                    info.get("quoteType"), info.get("longName") or info.get("shortName"),
                    checked_at.isoformat(),
                ),
            )

    def close_series(self, symbol: str, adjusted: bool) -> CloseSeries | None:
        row = self._db.execute(
            "SELECT first_day, fetched_at FROM close_series WHERE symbol = ? AND adjusted = ?",
            (symbol, adjusted),
        ).fetchone()
        if row is None:
            return None
        return CloseSeries(date.fromisoformat(row[0]), datetime.fromisoformat(row[1]))

    def closes(self, symbol: str, adjusted: bool, start: date, end: date) -> pd.Series:
        rows = self._db.execute(
            "SELECT day, close FROM closes WHERE symbol = ? AND adjusted = ? "
            "AND day BETWEEN ? AND ? ORDER BY day",
            (symbol, adjusted, start.isoformat(), end.isoformat()),
        ).fetchall()
        return pd.Series(
            [close for _, close in rows],
            index=pd.DatetimeIndex([day for day, _ in rows]), dtype=float,
        )

    def save_closes(
        self, symbol: str, adjusted: bool, closes: pd.Series, *,
        first_day: date, fetched_at: datetime, replace: bool,
    ) -> None:
        rows: Iterable[tuple] = (
            # SQLite keeps an explicitly missing close as NULL, which reads back as NaN.
            (symbol, adjusted, day.date().isoformat(), None if pd.isna(close) else float(close))
            for day, close in closes.items()
        )
        with self._db:
            if replace:
                self._db.execute(
                    "DELETE FROM closes WHERE symbol = ? AND adjusted = ?", (symbol, adjusted)
                )
            self._db.executemany("INSERT OR REPLACE INTO closes VALUES (?, ?, ?, ?)", rows)
            self._db.execute(
                "INSERT OR REPLACE INTO close_series VALUES (?, ?, ?, ?)",
                (symbol, adjusted, first_day.isoformat(), fetched_at.isoformat()),
            )

    def drop_closes(self, symbol: str) -> None:
        with self._db:
            self._db.execute("DELETE FROM closes WHERE symbol = ?", (symbol,))
            self._db.execute("DELETE FROM close_series WHERE symbol = ?", (symbol,))

    # Portfolio exports

    def record_export(self, alias: str, sha256: str, raw: bytes) -> tuple[Export, bool]:
        """Keep one copy of a validated export. Returns the receipt and whether it is new."""
        if self.home is None:
            raise StoreError("Portfolio exports need a persistent store.")
        name = f"{sha256}.csv"
        path = _private_dir(self.home / "exports") / name
        if not path.exists():
            partial = path.with_suffix(".tmp")
            partial.unlink(missing_ok=True)
            with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(raw)
            partial.replace(path)
        now = datetime.now(UTC).isoformat()
        with self._db:
            known = self._db.execute(
                "SELECT 1 FROM exports WHERE alias = ? AND sha256 = ?", (alias, sha256)
            ).fetchone()
            self._db.execute(
                "INSERT INTO exports VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (alias, sha256) DO UPDATE SET last_received_at = excluded.last_received_at",
                (alias, sha256, name, now, now),
            )
        export = self.last_export(alias)
        assert export is not None
        return export, known is None

    def last_export(self, alias: str) -> Export | None:
        row = self._db.execute(
            "SELECT file, first_received_at, last_received_at FROM exports "
            "WHERE alias = ? ORDER BY last_received_at DESC LIMIT 1",
            (alias,),
        ).fetchone()
        if row is None or self.home is None:
            return None
        return Export(
            self.home / "exports" / row[0],
            datetime.fromisoformat(row[1]), datetime.fromisoformat(row[2]),
        )

    def save_upload(self, alias: str, sha256: str) -> None:
        """Remember a recorded export as the one added on the dashboard."""
        self.save_document("upload", alias, {"file": f"{sha256}.csv"}, datetime.now(UTC))

    def last_upload(self, alias: str) -> tuple[Path, datetime] | None:
        upload = self.document("upload", alias)
        if upload is None or self.home is None:
            return None
        path = self.home / "exports" / upload.payload["file"]
        return (path, upload.fetched_at) if path.is_file() else None

    # Valuations

    def valuation(self, alias: str, day: date) -> dict | None:
        row = self._db.execute(
            "SELECT payload FROM valuations WHERE alias = ? AND day = ?", (alias, day.isoformat())
        ).fetchone()
        return None if row is None else json.loads(row[0])

    def save_valuation(self, alias: str, day: date, data: dict) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO valuations VALUES (?, ?, ?, ?, ?, ?)",
                (
                    alias, day.isoformat(), data["valuation_at"], data["input_sha256"],
                    data["quality"]["baseline_eligible"],
                    json.dumps(data, ensure_ascii=False, allow_nan=False),
                ),
            )
