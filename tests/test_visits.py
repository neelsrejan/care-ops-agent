"""Visitor rules: caps, ownership, seed protection, gloss that keeps numbers."""

from datetime import date, timedelta

import pytest

from care_ops_agent.act import close_one, open_asana
from care_ops_agent.crm.client import LiveSalesforceClient
from care_ops_agent.pm.asana import LiveAsanaClient
from care_ops_agent.ui.plain import gloss_text, safe_prose
from care_ops_agent.cleanup import _asana_records
from care_ops_agent.visits import (
    DAILY_CAP,
    HEADROOM,
    Ledger,
    Tracked,
    Visit,
    VisitError,
    allow_close,
    allow_create,
    note_create,
    passcode_matches,
    read_day_creates,
    select_cleanup,
    session_of_name,
    write_day_creates,
)


class FakeAsana:
    def __init__(self):
        self.sent = []
        self.live_name = "[v:abc] Review diabetes"

    def send(self, method, url, headers=None, json=None, params=None):
        self.sent.append((method, url, json))
        if method == "GET":
            return {"data": {"gid": "9001", "name": self.live_name}}
        if method == "POST":
            return {"data": {"gid": "9001", "permalink_url": "https://app.asana.com/0/1/9001"}}
        return {"data": {"gid": "9001", "completed": True}}


class FakeSalesforce:
    def __init__(self):
        self.sent = []

    def send(self, method, url, headers=None, json=None, data=None, params=None):
        self.sent.append((method, url, json or data))
        if "oauth" in url:
            return {"instance_url": "https://example.my.salesforce.com", "access_token": "tok"}
        if method == "POST":
            return {"id": "00T1", "success": True}
        return {}


def test_gloss_keeps_the_number():
    text = "The comparator is 39.5 percent."
    glossed = gloss_text(text)
    assert "39.5" in glossed
    assert "national rate" in glossed.casefold()


def test_safe_prose_drops_a_server_path():
    assert "/home/" not in safe_prose("See /home/ubuntu/app.py for the failure.")
    assert "39.5" in safe_prose("The comparator is 39.5 percent.")


def test_passcode_matches_hashes_not_the_raw_string():
    assert passcode_matches("correct horse", "correct horse")
    assert not passcode_matches("correct horse", "wrong")
    assert not passcode_matches("", "correct horse")
    assert not passcode_matches("correct horse", "")


def test_session_cap_and_daily_pause():
    ledger = Ledger()
    for _ in range(6):
        allow_create(ledger, "Asana")
        note_create(ledger)
    with pytest.raises(VisitError) as caught:
        allow_create(ledger, "Asana")
    assert caught.value.code == "session"
    paused = Ledger(day_creates=DAILY_CAP - HEADROOM)
    with pytest.raises(VisitError) as caught:
        allow_create(paused, "Salesforce")
    assert caught.value.code == "paused"
    assert "Salesforce is paused for today" in str(caught.value)


def test_day_cap_survives_a_new_session(tmp_path):
    today = date(2026, 12, 1)
    path = tmp_path / "visit_day_ledger.json"
    write_day_creates(path, today, DAILY_CAP - HEADROOM)
    fresh = Ledger(0, read_day_creates(path, today))
    with pytest.raises(VisitError) as caught:
        allow_create(fresh, "Asana")
    assert caught.value.code == "paused"
    assert "Asana is paused for today" in str(caught.value)
    assert read_day_creates(path, today.replace(day=2)) == 0
    assert session_of_name("[v: abc ] Review") == "abc"


def test_owner_cannot_close_a_visitor_record_and_resolve_skips_the_cap():
    visitor = Tracked("asana", "9001", "[v:abc] review", "abc", date.today(), seed=False)
    owner = Visit("owner-session", owner=True)
    with pytest.raises(VisitError) as caught:
        allow_close(visitor, owner, resolve=True, ledger=Ledger(day_creates=DAILY_CAP))
    assert caught.value.code == "not_yours"
    own = Visit("abc", owner=False)
    allow_close(visitor, own, resolve=True, ledger=Ledger(day_creates=DAILY_CAP))
    with pytest.raises(VisitError):
        allow_close(visitor, own, resolve=False, ledger=Ledger(day_creates=DAILY_CAP - HEADROOM))


def test_seed_and_allowlist_are_not_deleted():
    today = date(2026, 12, 1)
    old = today - timedelta(days=8)
    records = [
        Tracked("asana", "seed-1", "Charter", "", old, seed=True),
        Tracked("asana", "keep", "[v:abc] old", "abc", old, seed=False),
        Tracked("asana", "old-visitor", "[v:abc] review", "abc", old, seed=False),
        Tracked("asana", "fresh", "[v:abc] today", "abc", today, seed=False),
        Tracked("asana", "plain", "Owner note", "", old, seed=False),
    ]
    chosen = select_cleanup(records, today=today, allow_keys={"keep"})
    assert [row.key for row in chosen] == ["old-visitor"]
    with pytest.raises(VisitError) as caught:
        select_cleanup(records, today=today, allow_keys=set(), max_delete=0)
    assert caught.value.code == "abort"


def test_allowlisted_mislabeled_seed_is_kept():
    class Listing:
        def list_tasks(self, _project_gid):
            return [{
                "gid": "seed-gid",
                "name": "[v:abc] Charter",
                "created_at": "2026-11-01T00:00:00.000Z",
            }]

    records = _asana_records(Listing(), "project")
    assert records[0].seed is False
    assert records[0].session_id == "abc"
    chosen = select_cleanup(records, today=date(2026, 12, 1), allow_keys={"seed-gid"})
    assert chosen == []


def test_read_plan_hides_other_visits():
    from care_ops_agent.pm.asana import read_plan

    class Listing:
        def find_project(self, _name):
            return {"gid": "p1", "name": "Care-gap work plan", "permalink_url": "https://app.asana.com/0/p1/list"}

        def list_tasks(self, _project_gid):
            return [
                {"gid": "seed", "name": "Charter", "completed": False},
                {"gid": "mine", "name": "[v:abc] Review", "completed": False},
                {"gid": "theirs", "name": "[v:other] Review", "completed": True},
            ]

    status = read_plan(Listing(), visit_id="abc")
    assert [task["name"] for task in status["tasks"]] == ["Charter", "[v:abc] Review"]
    assert status["open_count"] == 2
    assert status["complete_count"] == 0


def test_salesforce_create_returns_the_task_link():
    transport = FakeSalesforce()
    client = LiveSalesforceClient("user", "pass", "token", "id", "secret", transport=transport)
    created = client.create_task("[v:abc] Review")
    assert created["id"] == "00T1"
    assert created["url"] == "https://example.my.salesforce.com/lightning/r/Task/00T1/view"


def test_salesforce_cleanup_keeps_seeds_and_fresh_tasks():
    from care_ops_agent.cleanup import _salesforce_records
    from care_ops_agent.visits import select_cleanup

    class Listing:
        def list_open_tasks(self):
            return [
                {"Id": "seed", "Subject": "[v:owner] Charter", "CreatedDate": "2026-11-01T00:00:00.000+0000"},
                {"Id": "old", "Subject": "[v:abc] Review", "CreatedDate": "2026-11-01T00:00:00.000Z"},
                {"Id": "fresh", "Subject": "[v:abc] Today", "CreatedDate": "2026-12-07T00:00:00.000Z"},
            ]

    records = _salesforce_records(Listing())
    assert [row.key for row in records] == ["seed", "old", "fresh"]
    chosen = select_cleanup(records, today=date(2026, 12, 8), allow_keys={"seed"})
    assert [row.key for row in chosen] == ["old"]


def test_asana_client_uses_the_fake_transport_and_policy():
    transport = FakeAsana()
    client = LiveAsanaClient("token", "workspace", transport=transport)
    record = open_asana(Visit("abc"), Ledger(), client, "proj", "Review diabetes", set())
    assert record.key == "9001"
    assert record.session_id == "abc"
    assert record.url == "https://app.asana.com/0/1/9001"
    assert transport.sent[0][0] == "POST"
    close_one(record, Visit("abc"), Ledger(day_creates=DAILY_CAP), client, resolve=True)
    assert [row[0] for row in transport.sent].count("PUT") == 1
    transport.live_name = "[v:other] Review diabetes"
    with pytest.raises(VisitError) as caught:
        close_one(record, Visit("abc"), Ledger(), client, resolve=True)
    assert caught.value.code == "not_yours"
    assert [row[0] for row in transport.sent].count("PUT") == 1


def test_salesforce_client_uses_the_fake_transport():
    transport = FakeSalesforce()
    client = LiveSalesforceClient("u", "p", "t", "id", "secret", transport=transport)
    created = client.create_task("[v:abc] Review")
    assert created["id"] == "00T1"
    client.complete_task("00T1")
    assert transport.sent[0][0] == "POST"
    assert "oauth" in transport.sent[0][1]
    assert transport.sent[-1][0] == "PATCH"
