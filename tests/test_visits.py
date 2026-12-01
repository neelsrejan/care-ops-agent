"""Visitor rules: caps, ownership, seed protection, gloss that keeps numbers."""

from datetime import date, timedelta

import pytest

from care_ops_agent.act import close_one, open_asana
from care_ops_agent.crm.client import LiveSalesforceClient
from care_ops_agent.pm.asana import LiveAsanaClient
from care_ops_agent.ui.plain import gloss_text, safe_prose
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
    select_cleanup,
)


class FakeAsana:
    def __init__(self):
        self.sent = []

    def send(self, method, url, headers=None, json=None, params=None):
        self.sent.append((method, url, json))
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
        allow_create(ledger)
        note_create(ledger)
    with pytest.raises(VisitError) as caught:
        allow_create(ledger)
    assert caught.value.code == "session"
    paused = Ledger(day_creates=DAILY_CAP - HEADROOM)
    with pytest.raises(VisitError) as caught:
        allow_create(paused)
    assert caught.value.code == "paused"
    assert "paused for today" in str(caught.value)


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


def test_asana_client_uses_the_fake_transport_and_policy():
    transport = FakeAsana()
    client = LiveAsanaClient("token", "workspace", transport=transport)
    record = open_asana(Visit("abc"), Ledger(), client, "proj", "Review diabetes", set())
    assert record.key == "9001"
    assert record.session_id == "abc"
    assert transport.sent[0][0] == "POST"
    close_one(record, Visit("abc"), Ledger(day_creates=DAILY_CAP), client, resolve=True)
    assert transport.sent[1][0] == "PUT"
    with pytest.raises(VisitError):
        close_one(record, Visit("someone-else"), Ledger(), client, resolve=True)


def test_salesforce_client_uses_the_fake_transport():
    transport = FakeSalesforce()
    client = LiveSalesforceClient("u", "p", "t", "id", "secret", transport=transport)
    created = client.create_task("[v:abc] Review")
    assert created["id"] == "00T1"
    client.complete_task("00T1")
    assert transport.sent[0][0] == "POST"
    assert "oauth" in transport.sent[0][1]
    assert transport.sent[-1][0] == "PATCH"
