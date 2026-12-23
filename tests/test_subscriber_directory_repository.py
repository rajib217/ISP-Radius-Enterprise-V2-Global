from uuid import uuid4

import pytest

from isp_radius.persistence.subscriber_directory_repository import list_subscriber_directory


class FakeCursor:
    def __init__(self, rows, total):
        self.rows = rows
        self.total = total
        self.calls = []

    def execute(self, statement, parameters):
        self.calls.append((statement, parameters))

    def fetchone(self):
        return (self.total,)

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class FakeConnection:
    def __init__(self, rows, total):
        self.fake_cursor = FakeCursor(rows, total)

    def cursor(self):
        return self.fake_cursor


def test_directory_query_is_tenant_scoped_and_returns_total_and_has_more():
    tenant_id = str(uuid4())
    row = (
        str(uuid4()), "subscriber-001", "Subscriber One", "active",
        str(uuid4()), "HOME-50", "Home 50 Mbps", 500, "BDT",
        30, 50_000_000, 10_000_000, None,
    )
    connection = FakeConnection([row], 2)
    result = list_subscriber_directory(
        connection, tenant_id=tenant_id, status="active",
        search="subscriber", limit=1, offset=0,
    )
    assert result["total"] == 2
    assert result["has_more"] is True
    assert result["items"][0]["username"] == "subscriber-001"
    assert connection.fake_cursor.calls[0][1][0] == tenant_id
    assert connection.fake_cursor.calls[1][1][0] == tenant_id
    assert connection.fake_cursor.calls[1][1][-2:] == (1, 0)
    assert "lower(s.username) LIKE" in connection.fake_cursor.calls[1][0]


def test_directory_query_returns_no_more_when_last_page_is_reached():
    connection = FakeConnection([], 3)
    result = list_subscriber_directory(connection, tenant_id=str(uuid4()), limit=2, offset=3)
    assert result["items"] == []
    assert result["has_more"] is False
    assert result["total"] == 3


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"tenant_id": "not-a-uuid"}, "tenant_id"),
        ({"status": "unknown"}, "status"),
        ({"limit": 0}, "limit"),
        ({"limit": 101}, "limit"),
        ({"offset": -1}, "offset"),
        ({"offset": 1_000_001}, "offset"),
        ({"search": "x" * 129}, "search"),
    ],
)
def test_directory_query_rejects_invalid_filters(kwargs, message):
    values = {"tenant_id": str(uuid4()), **kwargs}
    with pytest.raises(ValueError, match=message):
        list_subscriber_directory(FakeConnection([], 0), **values)
