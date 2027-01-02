"""Look for a newer stable release at most once a day. Sends no portfolio information."""

import json
import re
import urllib.request
from datetime import UTC, datetime, timedelta
from importlib.metadata import version

from investment_tracker.store import Store

_LATEST = "https://api.github.com/repos/Matteodambr/InvestmentTracker/releases/latest"
_INTERVAL = timedelta(days=1)


def _parts(tag: str) -> tuple[int, ...] | None:
    """Stable versions only. A prerelease suffix does not match."""
    if not re.fullmatch(r"v?\d+(\.\d+){1,2}", tag):
        return None
    numbers = [int(part) for part in tag.removeprefix("v").split(".")]
    return tuple(numbers + [0] * (3 - len(numbers)))


def _request_latest() -> str:
    request = urllib.request.Request(_LATEST, headers={"User-Agent": "InvestmentTracker"})
    with urllib.request.urlopen(request, timeout=4) as response:
        return str(json.load(response).get("tag_name", ""))


def available_update(store: Store) -> str | None:
    """The newer release tag, or None. A failed check is silent and waits for the next day."""
    known = store.document("release", "latest")
    if known is None or datetime.now(UTC) - known.fetched_at > _INTERVAL:
        try:
            tag = _request_latest()
        except (OSError, ValueError):
            tag = known.payload["tag"] if known else ""
        store.save_document("release", "latest", {"tag": tag}, datetime.now(UTC))
    else:
        tag = known.payload["tag"]
    latest, installed = _parts(tag), _parts(version("investment-tracker"))
    return tag if latest and installed and latest > installed else None


def release_url(tag: str) -> str:
    return f"https://github.com/Matteodambr/InvestmentTracker/releases/tag/{tag}"
