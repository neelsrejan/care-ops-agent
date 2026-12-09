"""Open and close the records for one visit. Policy first, then the client."""

from __future__ import annotations

import os
from datetime import date

from care_ops_agent.visits import (
    Ledger,
    Tracked,
    Visit,
    VisitError,
    allow_close,
    allow_create,
    note_create,
    select_cleanup,
    session_of_name,
    task_name,
)


def open_asana(visit: Visit, ledger: Ledger, client: object, project_gid: str, title: str,
               allow_keys: set[str]) -> Tracked:
    allow_create(ledger, "Asana")
    name = task_name(visit.id, title)
    created = client.create_task({
        "name": name,
        "notes": f"session:{visit.id}",
        "project_gid": project_gid,
        "section": "Problem Identified",
    })
    key = str(created.get("gid") or "")
    if not key or key in allow_keys:
        raise VisitError("seed", "Asana returned a record this visit cannot claim.")
    note_create(ledger)
    url = str(created.get("permalink_url") or "").strip()
    if not url.startswith("https://"):
        url = f"https://app.asana.com/0/{project_gid}/{key}"
    return Tracked("asana", key, name, visit.id, date.today(), seed=False, url=url)


def open_salesforce(visit: Visit, ledger: Ledger, client: object, title: str, allow_keys: set[str]) -> Tracked:
    allow_create(ledger, "Salesforce")
    name = task_name(visit.id, title)
    created = client.create_task(name)
    key = str(created.get("id") or "")
    if not key or key in allow_keys:
        raise VisitError("seed", "Salesforce returned a record this visit cannot claim.")
    note_create(ledger)
    url = str(created.get("url") or "").strip()
    if not url.startswith("https://"):
        url = ""
    return Tracked("salesforce", key, name, visit.id, date.today(), seed=False, url=url)


def close_one(
    record: Tracked,
    visit: Visit,
    ledger: Ledger,
    client: object,
    *,
    resolve: bool,
    allow_keys: set[str] | None = None,
) -> None:
    """Close one record after reading it again, so a renamed seed is refused."""
    allow = allow_keys or set()
    name = record.name
    session_id = record.session_id
    getter = getattr(client, "get_task", None)
    if getter is not None:
        live = getter(record.key) or {}
        if isinstance(live, dict) and (live.get("name") or live.get("Subject")):
            name = str(live.get("name") or live.get("Subject"))
            session_id = session_of_name(name)
    marked = Tracked(
        record.system,
        record.key,
        name,
        session_id,
        record.created_on,
        seed=record.seed or record.key in allow,
    )
    allow_close(marked, visit, resolve=resolve, ledger=ledger)
    client.complete_task(record.key)


def cleanup_records(records: list[Tracked], *, today: date, allow_keys: set[str], client: object) -> int:
    chosen = select_cleanup(records, today=today, allow_keys=allow_keys)
    for record in chosen:
        if record.key in allow_keys or record.seed:
            raise VisitError("seed", "Cleanup tried to close an owner record.")
        client.complete_task(record.key)
    return len(chosen)


def seed_keys(raw: str) -> set[str]:
    return {part.strip() for part in (raw or "").split(",") if part.strip()}


def asana_ready() -> bool:
    return (
        os.environ.get("ASANA_BACKEND", "").strip().lower() == "live"
        and bool(os.environ.get("ASANA_ACCESS_TOKEN", "").strip())
        and bool(os.environ.get("ASANA_WORKSPACE_GID", "").strip())
    )


def salesforce_ready() -> bool:
    """True when the selected Salesforce login has its variables.

    password needs the username, password, and security token.
    client_credentials needs SALESFORCE_BACKEND=live, SF_LOGIN_URL, SF_CLIENT_ID,
    and SF_CLIENT_SECRET.
    """
    from care_ops_agent.crm.client import AUTH_CLIENT_CREDENTIALS, AUTH_PASSWORD, salesforce_auth_flow

    if os.environ.get("SALESFORCE_BACKEND", "").strip().lower() != "live":
        return False
    flow = salesforce_auth_flow()
    if flow == AUTH_CLIENT_CREDENTIALS:
        names = ("SF_LOGIN_URL", "SF_CLIENT_ID", "SF_CLIENT_SECRET")
    elif flow == AUTH_PASSWORD:
        names = ("SF_USERNAME", "SF_PASSWORD", "SF_SECURITY_TOKEN", "SF_CLIENT_ID", "SF_CLIENT_SECRET")
    else:
        return False
    return all(os.environ.get(name, "").strip() for name in names)
