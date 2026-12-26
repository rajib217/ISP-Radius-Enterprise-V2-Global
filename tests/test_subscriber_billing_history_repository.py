from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from isp_radius.persistence.subscriber_billing_history_repository import (
    list_subscriber_billing_history,
)


class FakeCursor:
    def __init__(self, exists=True, total=1, rows=()):
        self.exists = exists
        self.total = total
        self.rows = rows
        self.calls = []
        self.fetchone_calls = 0

    def execute(self, statement, parameters):
        self.calls.append((statement, parameters))

    def fetchone(self):
        self.fetchone_calls += 1
        if self.fetchone_calls == 1:
            return (1,) if self.exists else None
        return (self.total,)

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class FakeConnection:
    def __init__(self, **kwargs):
        self.fake_cursor = FakeCursor(**kwargs)

    def cursor(self):
        return self.fake_cursor


def test_billing_history_is_tenant_scoped_and_returns_bounded_timeline():
    tenant_id, subscriber_id, event_id = (str(uuid4()) for _ in range(3))
    occurred_at = datetime(2026, 12, 20, 12, 30, tzinfo=UTC)
    row = (
        "payment", occurred_at, event_id, "PAY-2026-000001", "confirmed",
        Decimal("1200.00"), "BDT", "cash", "counter payment", None, "RCP-2026-000001",
    )
    connection = FakeConnection(total=7, rows=[row])

    result = list_subscriber_billing_history(
        connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
        limit=20, offset=0,
    )

    assert result is not None
    assert result["total"] == 7
    assert result["items"][0] == {
        "event_type": "payment",
        "occurred_at": occurred_at.isoformat(),
        "id": event_id,
        "reference": "PAY-2026-000001",
        "status": "confirmed",
        "amount": "1200.00",
        "currency": "BDT",
        "channel": "cash",
        "detail": "counter payment",
        "related_reference": None,
        "receipt_number": "RCP-2026-000001",
    }
    assert connection.fake_cursor.calls[0][1] == (tenant_id, subscriber_id)
    assert connection.fake_cursor.calls[1][1] == (tenant_id, subscriber_id) * 7
    assert connection.fake_cursor.calls[2][1] == (tenant_id, subscriber_id) * 7 + (21, 0)
    assert "p.subscriber_id = %s" in connection.fake_cursor.calls[2][0]
    assert "i.voided_at" in connection.fake_cursor.calls[2][0]
    assert "credit_notes" in connection.fake_cursor.calls[2][0]
    assert "debit_notes" in connection.fake_cursor.calls[2][0]
    assert "payment_refunds" in connection.fake_cursor.calls[2][0]
    assert "payment_allocation_reversals" in connection.fake_cursor.calls[2][0]


def test_billing_history_returns_none_for_subscriber_outside_tenant():
    connection = FakeConnection(exists=False)
    assert list_subscriber_billing_history(
        connection, tenant_id=str(uuid4()), subscriber_id=str(uuid4()),
    ) is None
    assert len(connection.fake_cursor.calls) == 1


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"tenant_id": "invalid"}, "UUID"),
        ({"subscriber_id": "invalid"}, "UUID"),
        ({"limit": 0}, "limit"),
        ({"limit": 101}, "limit"),
        ({"offset": -1}, "offset"),
        ({"offset": 1_000_001}, "offset"),
    ],
)
def test_billing_history_rejects_invalid_identifiers_and_pagination(kwargs, message):
    arguments = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        **kwargs,
    }
    with pytest.raises(ValueError, match=message):
        list_subscriber_billing_history(FakeConnection(), **arguments)
