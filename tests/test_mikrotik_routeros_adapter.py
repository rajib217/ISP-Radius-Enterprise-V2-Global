import asyncio
import json
import ssl
from datetime import UTC, datetime
from urllib.request import Request

import pytest

from isp_radius.adapters.contracts import (
    AdapterError,
    AdapterErrorCode,
    AdapterRequestContext,
    Capability,
    SessionQuery,
)
from isp_radius.adapters.mikrotik_routeros import (
    MikroTikRouterOSAdapter,
    _NoRedirectHandler,
)


class FakeTransport:
    def __init__(self, status=200, body=None, error=None):
        self.status = status
        self.body = json.dumps(body if body is not None else []).encode()
        self.error = error
        self.calls = []

    async def get(
        self,
        url,
        *,
        authorization,
        ssl_context,
        timeout_seconds,
        max_response_bytes,
    ):
        self.calls.append(
            {
                "url": url,
                "authorization": authorization,
                "ssl_context": ssl_context,
                "timeout_seconds": timeout_seconds,
                "max_response_bytes": max_response_bytes,
            }
        )
        assert ssl_context.verify_mode == ssl.CERT_REQUIRED
        if self.error:
            raise self.error
        return self.status, self.body


def record(session_id, username="alice", uptime="1d2h3m4s", address="192.0.2.10"):
    return {
        ".id": f"*{session_id}",
        "session-id": str(session_id),
        "name": username,
        "service": "pppoe",
        "address": address,
        "uptime": uptime,
    }


def make_adapter(transport=None, records=None, **kwargs):
    fake = transport or FakeTransport(body=records or [])
    config = {
        "base_url": "https://router.example/rest",
        "username": "readonly-user",
        "password": "never-log-this-password",
        "tenant_id": "tenant-1",
        "nas_id": "nas-1",
        "subscriber_id_resolver": {
            "alice": "subscriber-1",
            "bob": "subscriber-2",
        }.get,
        "transport": fake,
    }
    config.update(kwargs)
    adapter = MikroTikRouterOSAdapter(**config)
    return adapter, fake


def context(tenant_id="tenant-1"):
    return AdapterRequestContext(tenant_id=tenant_id, correlation_id="request-1")


def run(coro):
    return asyncio.run(coro)


def test_adapter_requires_https_rest_endpoint_and_credentials():
    with pytest.raises(ValueError, match="HTTPS"):
        make_adapter(base_url="http://router.example/rest")
    with pytest.raises(ValueError, match="HTTPS"):
        make_adapter(base_url="https://router.example/")
    with pytest.raises(ValueError, match="credentials"):
        make_adapter(username="", password="secret")
    with pytest.raises(ValueError, match="credentials"):
        make_adapter(username="readonly-user", password="")


def test_adapter_declares_only_read_capabilities():
    adapter, _ = make_adapter()
    assert adapter.metadata.vendor == "MikroTik"
    assert "RouterOS 7.1beta4+" in adapter.metadata.supported_firmware
    assert adapter.capabilities == {
        Capability.DEVICE_HEALTH_READ,
        Capability.SESSION_LIST,
    }


def test_requests_only_https_get_with_small_property_list_and_basic_auth():
    adapter, transport = make_adapter(records=[])
    run(adapter.list_sessions(SessionQuery(), context()))
    call = transport.calls[0]
    assert call["url"].startswith("https://router.example/rest/ppp/active?")
    assert ".proplist" in call["url"]
    assert call["authorization"].startswith("Basic ")
    assert "never-log-this-password" not in repr(adapter)
    assert call["timeout_seconds"] == 5.0


def test_maps_routeros_session_fields_and_estimates_start_time():
    adapter, _ = make_adapter(records=[record(77)])
    page = run(adapter.list_sessions(SessionQuery(), context()))
    session = page.items[0]
    assert session.session_id == "77"
    assert session.subscriber_id == "subscriber-1"
    assert session.nas_id == "nas-1"
    assert str(session.framed_ip_address) == "192.0.2.10"
    assert session.started_at.tzinfo is UTC
    assert (page.observed_at - session.started_at).total_seconds() == 93784


def test_paginates_from_bounded_in_memory_snapshot_without_refetching_router():
    adapter, transport = make_adapter(records=[record(1), record(2, "bob"), record(3)])
    first = run(adapter.list_sessions(SessionQuery(page_size=2), context()))
    assert [item.session_id for item in first.items] == ["1", "2"]
    assert first.next_cursor
    second = run(
        adapter.list_sessions(
            SessionQuery(page_size=2, cursor=first.next_cursor), context()
        )
    )
    assert [item.session_id for item in second.items] == ["3"]
    assert second.next_cursor is None
    assert second.observed_at == first.observed_at
    assert len(transport.calls) == 1


def test_cursor_is_single_use_and_tenant_bound():
    adapter, _ = make_adapter(records=[record(1), record(2)])
    first = run(adapter.list_sessions(SessionQuery(page_size=1), context()))
    with pytest.raises(AdapterError) as error:
        run(
            adapter.list_sessions(
                SessionQuery(page_size=1, cursor=first.next_cursor), context("tenant-2")
            )
        )
    assert error.value.code is AdapterErrorCode.PERMISSION_DENIED
    second = run(
        adapter.list_sessions(
            SessionQuery(page_size=1, cursor=first.next_cursor), context()
        )
    )
    assert second.items[0].session_id == "2"
    with pytest.raises(AdapterError) as replay:
        run(
            adapter.list_sessions(
                SessionQuery(page_size=1, cursor=first.next_cursor), context()
            )
        )
    assert replay.value.code is AdapterErrorCode.CONFLICT


def test_tenant_mismatch_fails_before_device_request():
    adapter, transport = make_adapter(records=[record(1)])
    with pytest.raises(AdapterError) as error:
        run(adapter.list_sessions(SessionQuery(), context("other-tenant")))
    assert error.value.code is AdapterErrorCode.PERMISSION_DENIED
    assert transport.calls == []


def test_nas_and_subscriber_filters_are_tenant_scoped():
    adapter, transport = make_adapter(records=[record(1), record(2, "bob")])
    no_match = run(
        adapter.list_sessions(SessionQuery(nas_id="another-nas"), context())
    )
    assert no_match.items == ()
    assert transport.calls == []
    match = run(
        adapter.list_sessions(SessionQuery(subscriber_id="subscriber-2"), context())
    )
    assert [item.session_id for item in match.items] == ["2"]


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, AdapterErrorCode.AUTHENTICATION_FAILED),
        (403, AdapterErrorCode.PERMISSION_DENIED),
        (429, AdapterErrorCode.RATE_LIMITED),
        (500, AdapterErrorCode.UNAVAILABLE),
        (404, AdapterErrorCode.INVALID_RESPONSE),
    ],
)
def test_http_errors_are_mapped_to_sanitized_adapter_errors(status, code):
    adapter, _ = make_adapter(transport=FakeTransport(status=status))
    with pytest.raises(AdapterError) as error:
        run(adapter.list_sessions(SessionQuery(), context()))
    assert error.value.code is code
    assert "never-log-this-password" not in str(error.value)


def test_timeout_is_retryable_and_sanitized():
    adapter, _ = make_adapter(transport=FakeTransport(error=TimeoutError()))
    with pytest.raises(AdapterError) as error:
        run(adapter.list_sessions(SessionQuery(), context()))
    assert error.value.code is AdapterErrorCode.TIMEOUT
    assert error.value.retryable


def test_tls_verification_failure_fails_closed():
    adapter, _ = make_adapter(
        transport=FakeTransport(error=ssl.SSLCertVerificationError("private detail"))
    )
    with pytest.raises(AdapterError) as error:
        run(adapter.list_sessions(SessionQuery(), context()))
    assert error.value.code is AdapterErrorCode.UNAVAILABLE
    assert "private detail" not in str(error.value)


def test_malformed_json_and_oversized_response_are_rejected():
    malformed = FakeTransport()
    malformed.body = b"not-json"
    adapter, _ = make_adapter(transport=malformed)
    with pytest.raises(AdapterError) as error:
        run(adapter.list_sessions(SessionQuery(), context()))
    assert error.value.code is AdapterErrorCode.INVALID_RESPONSE

    oversized = FakeTransport()
    oversized.body = b"x" * 2048
    adapter, _ = make_adapter(transport=oversized, max_response_bytes=1024)
    with pytest.raises(AdapterError) as too_large:
        run(adapter.list_sessions(SessionQuery(), context()))
    assert too_large.value.code is AdapterErrorCode.RATE_LIMITED


@pytest.mark.parametrize(
    "bad_record",
    [
        {"name": "alice", "uptime": "3s"},
        record(1, uptime="bad uptime"),
        record(1, address="not-an-ip"),
        record(1, username="unknown-user"),
        record(1, username="alice", uptime="3s") | {"name": "alice", "session-id": 1},
    ],
)
def test_malformed_or_unmapped_session_records_fail_closed(bad_record):
    adapter, _ = make_adapter(records=[bad_record])
    with pytest.raises(AdapterError) as error:
        run(adapter.list_sessions(SessionQuery(), context()))
    assert error.value.code is AdapterErrorCode.INVALID_RESPONSE


def test_duplicate_session_ids_are_rejected():
    adapter, _ = make_adapter(records=[record(1), record(1, "bob")])
    with pytest.raises(AdapterError) as error:
        run(adapter.list_sessions(SessionQuery(), context()))
    assert error.value.code is AdapterErrorCode.INVALID_RESPONSE


def test_invalid_cursor_is_rejected():
    adapter, _ = make_adapter(records=[])
    with pytest.raises(AdapterError) as error:
        run(adapter.list_sessions(SessionQuery(cursor="not-a-valid-cursor"), context()))
    assert error.value.code is AdapterErrorCode.CONFLICT


def test_health_reports_reachability_without_exposing_details():
    adapter, _ = make_adapter(records=[])
    health = run(adapter.health())
    assert health.reachable is True
    assert datetime.fromisoformat(health.observed_at).tzinfo is not None


def test_redirect_handler_never_forwards_basic_credentials():
    handler = _NoRedirectHandler()
    request = Request("https://router.example/rest/ppp/active")
    assert handler.redirect_request(
        request, None, 302, "Found", {}, "https://attacker.example/collect"
    ) is None
