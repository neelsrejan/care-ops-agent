"""Salesforce client boundary.

The default backend is the local CRM in ``crm/mock.py``. CSV files from
``export_salesforce_csv`` are what a Salesforce Data Import Wizard would load
later. ``SALESFORCE_BACKEND=live`` requires credentials from the environment
and is not called by the demo or the tests.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from care_ops_agent.crm.mock import export_salesforce_csv

LOGIN_URL = "https://login.salesforce.com"
AUTH_PASSWORD = "password"
AUTH_CLIENT_CREDENTIALS = "client_credentials"
_AUTH_FLOWS = frozenset({AUTH_PASSWORD, AUTH_CLIENT_CREDENTIALS})


def salesforce_auth_flow() -> str:
    """password is the default. client_credentials is for an External Client App."""
    raw = os.environ.get("SF_AUTH_FLOW", "").strip().lower()
    if raw in {"", AUTH_PASSWORD}:
        return AUTH_PASSWORD
    return raw


def salesforce_required_names() -> tuple[str, ...]:
    """Env names the selected flow needs, besides SALESFORCE_BACKEND=live."""
    if salesforce_auth_flow() == AUTH_CLIENT_CREDENTIALS:
        return ("SF_LOGIN_URL", "SF_CLIENT_ID", "SF_CLIENT_SECRET")
    return ("SF_USERNAME", "SF_PASSWORD", "SF_SECURITY_TOKEN", "SF_CLIENT_ID", "SF_CLIENT_SECRET")


class SalesforceNotConfigured(RuntimeError):
    """Live Salesforce was requested and the environment does not have the credentials."""


class OfflineSalesforceClient:
    def __init__(self, crm: dict[str, list[dict[str, Any]]]):
        self.crm = crm

    def records(self, object_name: str) -> list[dict[str, Any]]:
        if object_name not in self.crm:
            raise KeyError(object_name)
        return list(self.crm[object_name])

    def export_csv(self, folder: Path) -> list[Path]:
        return export_salesforce_csv(self.crm, folder)


class LiveSalesforceClient:
    """OAuth login against a Developer Edition org. Not used unless configured.

    password is the username-password grant. client_credentials is the
    External Client App grant and sends only the client id and secret.
    """

    def __init__(self, username: str, password: str, security_token: str,
                 client_id: str, client_secret: str, login_url: str = LOGIN_URL, transport: Any = None,
                 auth_flow: str = AUTH_PASSWORD):
        flow = str(auth_flow or AUTH_PASSWORD).strip().lower()
        if flow not in _AUTH_FLOWS:
            raise SalesforceNotConfigured("SF_AUTH_FLOW must be password or client_credentials")
        if flow == AUTH_CLIENT_CREDENTIALS:
            checked = (
                ("SF_LOGIN_URL", login_url),
                ("SF_CLIENT_ID", client_id),
                ("SF_CLIENT_SECRET", client_secret),
            )
        else:
            checked = (
                ("SF_USERNAME", username),
                ("SF_PASSWORD", password),
                ("SF_SECURITY_TOKEN", security_token),
                ("SF_CLIENT_ID", client_id),
                ("SF_CLIENT_SECRET", client_secret),
            )
        missing = [name for name, value in checked if not value]
        if missing:
            raise SalesforceNotConfigured("missing " + ", ".join(missing))
        self.auth_flow = flow
        self.username = username
        self.password = password
        self.security_token = security_token
        self.client_id = client_id
        self.client_secret = client_secret
        self.login_url = login_url.rstrip("/")
        self.instance_url = ""
        self._access_token = ""
        self.transport = transport

    def _send(self, method: str, url: str, *, json: dict | None = None, data: dict | None = None,
              params: dict | None = None, headers: dict | None = None) -> dict:
        if self.transport is not None:
            body = self.transport.send(method, url, headers=headers, json=json, data=data, params=params)
            if isinstance(body, dict) and body.get("error"):
                raise SalesforceNotConfigured("Salesforce refused the login.")
            return body
        import httpx

        try:
            response = httpx.request(
                method, url, headers=headers, json=json, data=data, params=params, timeout=20.0,
            )
            response.raise_for_status()
        except Exception as exc:
            raise SalesforceNotConfigured("Salesforce did not respond. Nothing was changed.") from exc
        if not response.content:
            return {}
        return response.json()

    def _token_form(self) -> dict[str, str]:
        if self.auth_flow == AUTH_CLIENT_CREDENTIALS:
            return {
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            }
        return {
            "grant_type": "password",
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "username": self.username,
            "password": self.password + self.security_token,
        }

    def login(self) -> dict[str, str]:
        body = self._send(
            "POST",
            f"{self.login_url}/services/oauth2/token",
            data=self._token_form(),
        )
        self.instance_url = body["instance_url"]
        self._access_token = body["access_token"]
        return {"instance_url": self.instance_url}

    def task_url(self, record_id: str) -> str:
        if not record_id or not self.instance_url:
            return ""
        return f"{self.instance_url}/lightning/r/Task/{record_id}/view"

    def query(self, soql: str) -> dict[str, Any]:
        if not self._access_token:
            self.login()
        return self._send(
            "GET",
            f"{self.instance_url}/services/data/v60.0/query",
            params={"q": soql},
            headers={"Authorization": f"Bearer {self._access_token}"},
        )

    def list_open_tasks(self) -> list[dict[str, Any]]:
        """Open tasks for the weekly clean. The caller decides which ones this visit owns."""
        body = self.query(
            "SELECT Id, Subject, CreatedDate FROM Task "
            "WHERE IsClosed = false ORDER BY CreatedDate ASC LIMIT 200"
        )
        return list(body.get("records") or [])

    def create_task(self, subject: str) -> dict[str, Any]:
        if not self._access_token:
            self.login()
        body = self._send(
            "POST",
            f"{self.instance_url}/services/data/v60.0/sobjects/Task",
            headers={"Authorization": f"Bearer {self._access_token}"},
            json={"Subject": subject, "Status": "Not Started", "Priority": "Normal"},
        )
        record_id = str(body.get("id") or "")
        return {"id": record_id, "success": bool(body.get("success")), "url": self.task_url(record_id)}

    def get_task(self, record_id: str) -> dict[str, Any]:
        if not self._access_token:
            self.login()
        body = self._send(
            "GET",
            f"{self.instance_url}/services/data/v60.0/sobjects/Task/{record_id}",
            headers={"Authorization": f"Bearer {self._access_token}"},
        )
        return {"name": body.get("Subject") or "", "id": record_id}

    def complete_task(self, record_id: str) -> dict[str, Any]:
        if not self._access_token:
            self.login()
        self._send(
            "PATCH",
            f"{self.instance_url}/services/data/v60.0/sobjects/Task/{record_id}",
            headers={"Authorization": f"Bearer {self._access_token}"},
            json={"Status": "Completed"},
        )
        return {"id": record_id, "completed": True}


def live_client_from_env() -> LiveSalesforceClient:
    """The live client for the flow named by SF_AUTH_FLOW."""
    flow = salesforce_auth_flow()
    if flow not in _AUTH_FLOWS:
        raise SalesforceNotConfigured("SF_AUTH_FLOW must be password or client_credentials")
    login_url = os.environ.get("SF_LOGIN_URL", "").strip()
    if flow == AUTH_PASSWORD and not login_url:
        login_url = LOGIN_URL
    return LiveSalesforceClient(
        username=os.environ.get("SF_USERNAME", "").strip(),
        password=os.environ.get("SF_PASSWORD", "").strip(),
        security_token=os.environ.get("SF_SECURITY_TOKEN", "").strip(),
        client_id=os.environ.get("SF_CLIENT_ID", "").strip(),
        client_secret=os.environ.get("SF_CLIENT_SECRET", "").strip(),
        login_url=login_url,
        auth_flow=flow,
    )


def salesforce_client_from_env(crm: dict[str, list[dict[str, Any]]]) -> OfflineSalesforceClient | LiveSalesforceClient:
    backend = os.environ.get("SALESFORCE_BACKEND", "offline").strip().lower()
    if backend in {"", "offline", "fake", "local"}:
        return OfflineSalesforceClient(crm)
    if backend != "live":
        raise SalesforceNotConfigured(f"SALESFORCE_BACKEND must be offline or live, got {backend!r}")
    return live_client_from_env()
