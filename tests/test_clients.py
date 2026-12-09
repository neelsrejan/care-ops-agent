import pytest

from care_ops_agent.crm.client import SalesforceNotConfigured, salesforce_client_from_env
from care_ops_agent.crm.mock import build_crm
from care_ops_agent.fhir.hapi import upload_bundle
from care_ops_agent.pm.asana import AsanaNotConfigured, OfflineAsanaClient, asana_client_from_env


def test_asana_default_is_offline_and_does_not_call_httpx(tmp_path, monkeypatch):
    monkeypatch.delenv("ASANA_BACKEND", raising=False)
    monkeypatch.delenv("ASANA_ACCESS_TOKEN", raising=False)

    def boom(*_a, **_k):
        raise AssertionError("offline Asana must not call httpx")

    monkeypatch.setattr("httpx.post", boom)
    client = asana_client_from_env(tmp_path)
    assert isinstance(client, OfflineAsanaClient)
    saved = client.create_tasks([
        {"name": "Write the charter", "notes": "SYNTHETIC", "section": "Charter", "due_on": "2026-11-06"},
    ])
    assert saved[0]["gid"] == "SIM-0001"
    text = (tmp_path / "asana_import.csv").read_text()
    assert "Write the charter" in text and "SYNTHETIC" in text


def test_asana_live_requires_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ASANA_BACKEND", "live")
    monkeypatch.delenv("ASANA_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("ASANA_WORKSPACE_GID", raising=False)
    with pytest.raises(AsanaNotConfigured):
        asana_client_from_env(tmp_path)


def test_salesforce_live_requires_env(monkeypatch):
    monkeypatch.setenv("SALESFORCE_BACKEND", "live")
    monkeypatch.delenv("SF_AUTH_FLOW", raising=False)
    for name in ("SF_USERNAME", "SF_PASSWORD", "SF_SECURITY_TOKEN", "SF_CLIENT_ID", "SF_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SalesforceNotConfigured):
        salesforce_client_from_env({"Account": []})


class _TokenTransport:
    def __init__(self, instance_url: str):
        self.sent = []
        self.instance_url = instance_url

    def send(self, method, url, headers=None, json=None, data=None, params=None):
        self.sent.append((method, url, data, params))
        if "oauth2/token" in url:
            return {"instance_url": self.instance_url, "access_token": "tok"}
        return {"totalSize": 1, "records": []}


def test_password_grant_is_unchanged():
    from care_ops_agent.crm.client import LiveSalesforceClient

    transport = _TokenTransport("https://example.my.salesforce.com")
    client = LiveSalesforceClient("user", "pass", "token", "id", "secret", transport=transport)
    client.login()
    method, url, data, _params = transport.sent[0]
    assert method == "POST"
    assert url == "https://login.salesforce.com/services/oauth2/token"
    assert data == {
        "grant_type": "password",
        "client_id": "id",
        "client_secret": "secret",
        "username": "user",
        "password": "passtoken",
    }
    assert client.instance_url == "https://example.my.salesforce.com"


def test_client_credentials_token_request_uses_the_my_domain(monkeypatch):
    from care_ops_agent.act import salesforce_ready

    monkeypatch.setenv("SALESFORCE_BACKEND", "live")
    monkeypatch.setenv("SF_AUTH_FLOW", "client_credentials")
    monkeypatch.setenv("SF_LOGIN_URL", "https://example.develop.my.salesforce.com")
    monkeypatch.setenv("SF_CLIENT_ID", "client-id")
    monkeypatch.setenv("SF_CLIENT_SECRET", "client-secret")
    for name in ("SF_USERNAME", "SF_PASSWORD", "SF_SECURITY_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert salesforce_ready()
    from care_ops_agent.public.secrets import SECRET_NAMES

    assert "SF_AUTH_FLOW" in SECRET_NAMES
    transport = _TokenTransport("https://example.develop.my.salesforce.com")
    client = salesforce_client_from_env({"Account": []})
    client.transport = transport
    counted = client.query("SELECT Id FROM Task")
    method, url, data, params = transport.sent[0]
    assert method == "POST"
    assert url == "https://example.develop.my.salesforce.com/services/oauth2/token"
    assert data == {
        "grant_type": "client_credentials",
        "client_id": "client-id",
        "client_secret": "client-secret",
    }
    assert "username" not in data and "password" not in data
    assert transport.sent[1][1] == "https://example.develop.my.salesforce.com/services/data/v60.0/query"
    assert transport.sent[1][3] == {"q": "SELECT Id FROM Task"}
    assert counted["totalSize"] == 1


def test_salesforce_ready_password_mode_still_needs_the_user(monkeypatch):
    from care_ops_agent.act import salesforce_ready

    monkeypatch.setenv("SALESFORCE_BACKEND", "live")
    monkeypatch.delenv("SF_AUTH_FLOW", raising=False)
    monkeypatch.setenv("SF_LOGIN_URL", "https://example.develop.my.salesforce.com")
    monkeypatch.setenv("SF_CLIENT_ID", "client-id")
    monkeypatch.setenv("SF_CLIENT_SECRET", "client-secret")
    for name in ("SF_USERNAME", "SF_PASSWORD", "SF_SECURITY_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert not salesforce_ready()
    monkeypatch.setenv("SF_USERNAME", "user")
    monkeypatch.setenv("SF_PASSWORD", "pass")
    monkeypatch.setenv("SF_SECURITY_TOKEN", "token")
    assert salesforce_ready()


def test_salesforce_offline_exports(tmp_path, monkeypatch):
    monkeypatch.delenv("SALESFORCE_BACKEND", raising=False)
    from datetime import date

    crm = build_crm([{"partner_id": "P1", "name": "P1 (SYNTHETIC)", "city": "X"}], 1, date(2026, 11, 3), n_prospects=1)
    client = salesforce_client_from_env(crm)
    paths = client.export_csv(tmp_path)
    assert {path.name for path in paths} == {"Account.csv", "Contact.csv", "Opportunity.csv", "StageHistory.csv"}


def test_hapi_upload_is_blocked(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("upload must not open a socket")

    monkeypatch.setattr("httpx.post", boom)
    blocked = upload_bundle({"entry": [{}, {}]}, allow_write=True)
    assert blocked["mode"] == "blocked"
    assert blocked["entries"] == 2
