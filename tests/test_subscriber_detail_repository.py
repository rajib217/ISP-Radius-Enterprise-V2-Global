from datetime import UTC, datetime
from uuid import uuid4

import pytest

from isp_radius.persistence.subscriber_detail_repository import get_subscriber_detail


class FakeCursor:
    def __init__(self, subscriber, events):
        self.subscriber = subscriber
        self.events = events
        self.calls = []
        self.fetch_index = 0

    def execute(self, statement, parameters):
        self.calls.append((statement, parameters))

    def fetchone(self):
        self.fetch_index += 1
        return self.subscriber

    def fetchall(self):
        return self.events

    def close(self):
        pass


class FakeConnection:
    def __init__(self, subscriber, events):
        self.fake_cursor = FakeCursor(subscriber, events)

    def cursor(self):
        return self.fake_cursor


def test_subscriber_detail_scopes_subscriber_and_audit_to_tenant():
    tenant_id, subscriber_id, plan_id, event_id = (str(uuid4()) for _ in range(4))
    created = datetime(2026, 12, 1, tzinfo=UTC)
    subscriber = (
        subscriber_id, "user-1", "Subscriber One", "active", created,
        plan_id, "HOME-50", "Home 50", 500, "BDT", 30, 50_000_000,
        10_000_000, True,
    )
    event = (
        event_id, "subscriber.contact_profile.updated", "operator",
        "operator@example.com", created, None, None, 2,
    )
    connection = FakeConnection(subscriber, [event])

    result = get_subscriber_detail(
        connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
    )

    assert result["subscriber"]["username"] == "user-1"
    assert result["service_plan"]["code"] == "HOME-50"
    assert result["audit_events"][0] == {
        "id": event_id,
        "action": "subscriber.contact_profile.updated",
        "actor_kind": "operator",
        "actor_email": "operator@example.com",
        "created_at": created.isoformat(),
        "channel": None,
        "status": None,
        "contact_version": 2,
    }
    assert connection.fake_cursor.calls[0][1] == (tenant_id, subscriber_id)
    assert connection.fake_cursor.calls[1][1] == (tenant_id, subscriber_id, 21, 0)
    assert "e.tenant_id = %s" in connection.fake_cursor.calls[1][0]
    assert "e.target_type = 'subscriber'" in connection.fake_cursor.calls[1][0]


def test_subscriber_detail_returns_none_for_missing_or_other_tenant_subscriber():
    connection = FakeConnection(None, [])
    assert get_subscriber_detail(
        connection, tenant_id=str(uuid4()), subscriber_id=str(uuid4()),
    ) is None
    assert len(connection.fake_cursor.calls) == 1


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"tenant_id": "bad"}, "UUID"),
        ({"subscriber_id": "bad"}, "UUID"),
        ({"event_limit": 0}, "event_limit"),
        ({"event_limit": 51}, "event_limit"),
        ({"event_offset": -1}, "event_offset"),
        ({"event_offset": 100_001}, "event_offset"),
    ],
)
def test_subscriber_detail_rejects_invalid_identifiers_and_pagination(kwargs, message):
    values = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        **kwargs,
    }
    with pytest.raises(ValueError, match=message):
        get_subscriber_detail(FakeConnection(None, []), **values)
