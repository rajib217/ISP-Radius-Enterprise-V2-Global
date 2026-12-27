from starlette.requests import Request

from isp_radius.api.app import _rate_limit_source_ip
from isp_radius.persistence.operator_repository import (
    consume_api_rate_limit,
    prune_expired_api_rate_limits,
)


class FakeCursor:
    def __init__(self, *, row=None, rowcount=0):
        self.row = row
        self.rowcount = rowcount
        self.query = ""
        self.params = None
        self.closed = False

    def execute(self, query, params=None):
        self.query = query
        self.params = params

    def fetchone(self):
        return self.row

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


def test_api_rate_limit_uses_atomic_upsert_and_returns_remaining_budget():
    cursor = FakeCursor(row=(3, 42))
    allowed, remaining, retry_after = consume_api_rate_limit(
        FakeConnection(cursor), key_hash="a" * 64, limit=5, window_seconds=60,
    )
    assert (allowed, remaining, retry_after) == (True, 2, 42)
    assert "ON CONFLICT (key_hash) DO UPDATE" in cursor.query
    assert "FOR UPDATE" not in cursor.query
    assert "request_count + 1" in cursor.query
    assert cursor.params == ("a" * 64, 60, 6, 60)
    assert cursor.closed


def test_api_rate_limit_denies_requests_after_limit_is_exceeded():
    cursor = FakeCursor(row=(6, 17))
    allowed, remaining, retry_after = consume_api_rate_limit(
        FakeConnection(cursor), key_hash="b" * 64, limit=5, window_seconds=60,
    )
    assert (allowed, remaining, retry_after) == (False, 0, 17)


def test_api_rate_limit_rejects_invalid_keys_and_unbounded_policies():
    cursor = FakeCursor()
    connection = FakeConnection(cursor)
    for kwargs in (
        {"key_hash": "not-a-digest", "limit": 5, "window_seconds": 60},
        {"key_hash": "c" * 64, "limit": 0, "window_seconds": 60},
        {"key_hash": "c" * 64, "limit": 5, "window_seconds": 86401},
    ):
        try:
            consume_api_rate_limit(connection, **kwargs)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid rate-limit policy was accepted")
    assert cursor.query == ""


def test_expired_rate_limit_cleanup_is_bounded_and_concurrency_safe():
    cursor = FakeCursor(rowcount=7)
    removed = prune_expired_api_rate_limits(FakeConnection(cursor), batch_size=25)
    assert removed == 7
    assert "FOR UPDATE SKIP LOCKED" in cursor.query
    assert "LIMIT %s" in cursor.query
    assert cursor.params == (25,)
    assert cursor.closed



def _request_with_peer(client, headers=()):
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": [(key.lower().encode(), value.encode()) for key, value in headers],
        "client": client,
        "server": ("testserver", 80),
    })


def test_rate_limit_source_uses_canonical_direct_peer_and_ignores_forwarded_headers():
    request = _request_with_peer(
        ("2001:0db8:0000:0000:0000:0000:0000:0001", 1234),
        (("x-forwarded-for", "198.51.100.77"),),
    )
    assert _rate_limit_source_ip(request) == "2001:db8::1"


def test_rate_limit_source_falls_back_for_missing_or_non_ip_peer():
    assert _rate_limit_source_ip(_request_with_peer(("testclient", 1234))) == "unknown"
    assert _rate_limit_source_ip(_request_with_peer(None)) == "unknown"
