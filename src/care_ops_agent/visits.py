"""Visitor write rules for Asana and Salesforce.

The hosted page may create records. It may not invent them, and it may not
touch the owner's seed records or another visit's records. This module
decides. The clients perform the HTTP call only after a decision allows it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

SESSION_CAP = 6
DAILY_CAP = 40
HEADROOM = 8
MAX_DELETE = 25
AGE_DAYS = 7
PREFIX = "[v:"


class VisitError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Visit:
    id: str
    owner: bool = False


@dataclass(frozen=True)
class Tracked:
    system: str
    key: str
    name: str
    session_id: str
    created_on: date | None
    seed: bool = False
    url: str = ""


@dataclass
class Ledger:
    session_creates: int = 0
    day_creates: int = 0


def clean_visit_id(session_id: str) -> str:
    return str(session_id or "").strip()


def task_name(session_id: str, title: str) -> str:
    return f"{PREFIX}{clean_visit_id(session_id)}] {title}"


def session_of_name(name: str) -> str:
    text = str(name or "")
    if not text.startswith(PREFIX) or "]" not in text:
        return ""
    return clean_visit_id(text[len(PREFIX) : text.index("]")])


def passcode_matches(typed: str, secret: str) -> bool:
    """True only when both sides are non-empty and their SHA-256 digests match."""
    if not typed or not secret:
        return False
    left = hashlib.sha256(typed.encode()).digest()
    right = hashlib.sha256(secret.encode()).digest()
    return hmac.compare_digest(left, right)


def _room_for_create(ledger: Ledger, system: str) -> None:
    if ledger.session_creates >= SESSION_CAP:
        raise VisitError(
            "session",
            "This visit already opened the records it can open. "
            "Use Resolve on week 4 to close them.",
        )
    if ledger.day_creates >= DAILY_CAP - HEADROOM:
        raise VisitError("paused", paused_message(system))


def allow_create(ledger: Ledger, system: str) -> None:
    _room_for_create(ledger, system)


def allow_close(record: Tracked, visit: Visit, *, resolve: bool, ledger: Ledger) -> None:
    """A visit may close only its own non-seed records.

    An owner session does not gain access to a visitor record. Resolve skips
    the daily cap. A seed record is refused for every caller.
    """
    if record.seed:
        raise VisitError(
            "seed",
            "That record is part of the owner seed set and stays as it is.",
        )
    if not record.session_id or record.session_id != visit.id:
        raise VisitError(
            "not_yours",
            "That record belongs to another visit. This visit can only close its own.",
        )
    if not resolve:
        _room_for_create(ledger, _system_label(record.system))


def note_create(ledger: Ledger) -> None:
    ledger.session_creates += 1
    ledger.day_creates += 1


def select_cleanup(
    records: list[Tracked],
    *,
    today: date,
    allow_keys: set[str],
    max_delete: int = MAX_DELETE,
) -> list[Tracked]:
    """Visitor records older than a week. Seed and allowlisted keys never qualify.

    Raises VisitError('abort') when the batch is larger than max_delete, and
    returns nothing to delete in that case.
    """
    doomed: list[Tracked] = []
    for record in records:
        if record.seed or record.key in allow_keys or not record.session_id:
            continue
        if record.created_on is None:
            continue
        if (today - record.created_on).days < AGE_DAYS:
            continue
        doomed.append(record)
    if len(doomed) > max_delete:
        raise VisitError(
            "abort",
            f"Cleanup stopped. {len(doomed)} records is over the delete limit of {max_delete}.",
        )
    return doomed


def _system_label(system: str) -> str:
    return {"asana": "Asana", "salesforce": "Salesforce"}.get(system, system)


def paused_message(system: str) -> str:
    return (
        f"{_system_label(system)} is paused for today. New records open again tomorrow. "
        "Resolve on week 4 can still close the records from this visit."
    )


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


def day_ledger_path(out_dir: Path) -> Path:
    return Path(out_dir) / "visit_day_ledger.json"


def read_day_creates(path: Path, today: date) -> int:
    """Creates already counted for this UTC date. A new date starts at zero."""
    if not path.is_file():
        return 0
    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return 0
    if payload.get("date") != today.isoformat():
        return 0
    return int(payload.get("day_creates") or 0)


def write_day_creates(path: Path, today: date, count: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"date": today.isoformat(), "day_creates": int(count)}) + "\n")


def not_configured_message(system: str, names: str) -> str:
    return f"{system} is not connected. Add {names} in the app secrets. Nothing was created."
