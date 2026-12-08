"""Sunday cleanup. Completes visitor records older than 7 days. Never a seed gid."""

from __future__ import annotations

import os
import sys
from datetime import date, datetime

from care_ops_agent.act import asana_ready, cleanup_records, salesforce_ready, seed_keys
from care_ops_agent.visits import Tracked, VisitError, session_of_name


def _asana_records(client: object, project_gid: str) -> list[Tracked]:
    rows = []
    for task in client.list_tasks(project_gid):
        name = str(task.get("name") or "")
        created = task.get("created_at") or ""
        created_on = None
        if created:
            created_on = datetime.fromisoformat(created.replace("Z", "+00:00")).date()
        rows.append(Tracked(
            "asana",
            str(task.get("gid") or ""),
            name,
            session_of_name(name),
            created_on,
            seed=False,
        ))
    return rows


def _created_day(value: str) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    text = text.replace("Z", "+00:00")
    if len(text) >= 5 and text[-5] in "+-" and text[-3] != ":":
        text = text[:-2] + ":" + text[-2:]
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


def _salesforce_records(client: object) -> list[Tracked]:
    rows = []
    for task in client.list_open_tasks():
        subject = str(task.get("Subject") or "")
        rows.append(Tracked(
            "salesforce",
            str(task.get("Id") or ""),
            subject,
            session_of_name(subject),
            _created_day(str(task.get("CreatedDate") or "")),
            seed=False,
        ))
    return rows


def run_cleanup(today: date | None = None) -> str:
    today = today or date.today()
    lines = []
    if asana_ready():
        from care_ops_agent.pm.asana import LiveAsanaClient, PROJECT_NAME, project_url

        client = LiveAsanaClient(
            os.environ["ASANA_ACCESS_TOKEN"].strip(),
            os.environ["ASANA_WORKSPACE_GID"].strip(),
        )
        project = client.find_project(PROJECT_NAME)
        allow = seed_keys(os.environ.get("ASANA_SEED_GIDS", ""))
        if project is None:
            lines.append("Asana project is not in the workspace. Nothing was closed.")
        else:
            allow.add(str(project["gid"]))
            try:
                closed = cleanup_records(
                    _asana_records(client, project["gid"]),
                    today=today,
                    allow_keys=allow,
                    client=client,
                )
            except VisitError as exc:
                lines.append(str(exc))
            else:
                lines.append(f"Asana records closed: {closed}. Project {project_url(project)}.")
    else:
        lines.append("Asana is not connected. Nothing was closed.")
    if salesforce_ready():
        from care_ops_agent.crm.client import LiveSalesforceClient

        client = LiveSalesforceClient(
            username=os.environ["SF_USERNAME"].strip(),
            password=os.environ["SF_PASSWORD"].strip(),
            security_token=os.environ["SF_SECURITY_TOKEN"].strip(),
            client_id=os.environ["SF_CLIENT_ID"].strip(),
            client_secret=os.environ["SF_CLIENT_SECRET"].strip(),
            login_url=os.environ.get("SF_LOGIN_URL", "https://login.salesforce.com").strip()
            or "https://login.salesforce.com",
        )
        try:
            closed = cleanup_records(
                _salesforce_records(client),
                today=today,
                allow_keys=seed_keys(os.environ.get("SF_SEED_IDS", "")),
                client=client,
            )
        except VisitError as exc:
            lines.append(str(exc))
        else:
            lines.append(f"Salesforce records closed: {closed}.")
    else:
        lines.append("Salesforce is not connected. Nothing was closed.")
    return "\n".join(lines)


def main() -> None:
    print(run_cleanup())


if __name__ == "__main__":
    main()
