"""Tests for the read-only Juniper Junos subscriber adapter."""
from __future__ import annotations

import asyncio


import pytest

from isp_radius.adapters.contracts import (
    AdapterError,
    AdapterErrorCode,
    AdapterRequestContext,
    SessionQuery,
)
from isp_radius.adapters.juniper_junos import JuniperJunosAdapter


_XML = b"""<?xml version="1.0"?>
<rpc-reply xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">
  <subscribers-information>
    <subscriber>
      <type>PPPoE</type>
      <user-name>alice@example.test</user-name>
      <ip-address>192.0.2.10</ip-address>
      <state>Active</state>
      <radius-accounting-id>4101</radius-accounting-id>
      <session-id>4101</session-id>
      <login-time>2026-12-04 10:00:00 PDT</login-time>
    </subscriber>
    <subscriber>
      <type>PPPoE</type>
      <user-name>bob@example.test</user-name>
      <ip-address>2001:db8::20/128</ip-address>
      <state>Active</state>
      <session-id>4102</session-id>
    </subscriber>
    <subscriber>
      <type>DHCP</type>
      <user-name>offline@example.test</user-name>
      <state>Terminated</state>
      <session-id>4103</session-id>
    </subscriber>
  </subscribers-information>
</rpc-reply>
"""


class FakeJunosTransport:
    def __init__(self, payload: bytes = _XML, error: Exception | None = None):
        self.payload = payload
        self.error = error
        self.calls = []

    async def get_subscribers(self, **kwargs) -> bytes:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.payload


def make_adapter(*, transport=None, resolver=None, **kwargs):
    return JuniperJunosAdapter(
        host="mx.example.test",
        username="radius-readonly",
        password="not-a-real-secret",
        tenant_id="tenant-a",
        nas_id="nas-mx-a",
        known_hosts=kwargs.pop("known_hosts", "/etc/isp-radius/junos_known_hosts"),
        subscriber_id_resolver=resolver or (lambda name: f"sub-{name.split('@')[0]}"),
        transport=transport or FakeJunosTransport(),
        **kwargs,
    )


def context(tenant_id="tenant-a"):
    return AdapterRequestContext(tenant_id=tenant_id, correlation_id="corr-1")


def test_junos_metadata_and_capabilities_are_read_only():
    adapter = make_adapter()
    assert adapter.metadata.adapter_id == "juniper.junos.netconf"
    assert {cap.value for cap in adapter.capabilities} == {
        "device.health.read",
        "session.list",
    }


def test_list_sessions_maps_active_pppoe_and_ipv6_sessions():
    adapter = make_adapter()
    page = asyncio.run(adapter.list_sessions(SessionQuery(page_size=10), context()))
    assert len(page.items) == 2
    assert page.items[0].session_id == "4101"
    assert page.items[0].subscriber_id == "sub-alice"
    assert str(page.items[0].framed_ip_address) == "192.0.2.10"
    assert str(page.items[1].framed_ip_address) == "2001:db8::20"
    assert all(item.nas_id == "nas-mx-a" for item in page.items)
    assert all(item.started_at == page.observed_at for item in page.items)


def test_transport_is_configured_for_verified_known_hosts():
    transport = FakeJunosTransport()
    adapter = make_adapter(transport=transport)
    asyncio.run(adapter.list_sessions(SessionQuery(), context()))
    assert transport.calls[0]["host"] == "mx.example.test"
    assert transport.calls[0]["port"] == 830
    assert transport.calls[0]["known_hosts"] == "/etc/isp-radius/junos_known_hosts"
    assert transport.calls[0]["username"] == "radius-readonly"


def test_tenant_mismatch_fails_before_device_call():
    transport = FakeJunosTransport()
    adapter = make_adapter(transport=transport)
    with pytest.raises(AdapterError) as exc:
        asyncio.run(adapter.list_sessions(SessionQuery(), context("tenant-b")))
    assert exc.value.code == AdapterErrorCode.PERMISSION_DENIED
    assert transport.calls == []


def test_nonmatching_nas_filter_returns_empty_without_device_call():
    transport = FakeJunosTransport()
    adapter = make_adapter(transport=transport)
    page = asyncio.run(
        adapter.list_sessions(SessionQuery(nas_id="another-nas"), context())
    )
    assert page.items == ()
    assert transport.calls == []


def test_unknown_subscriber_mapping_fails_closed():
    adapter = make_adapter(resolver=lambda _name: None)
    with pytest.raises(AdapterError) as exc:
        asyncio.run(adapter.list_sessions(SessionQuery(), context()))
    assert exc.value.code == AdapterErrorCode.INVALID_RESPONSE
    assert "alice@example.test" not in str(exc.value)


def test_resolver_exception_is_sanitized():
    def broken(_name):
        raise RuntimeError("database password must not leak")

    adapter = make_adapter(resolver=broken)
    with pytest.raises(AdapterError) as exc:
        asyncio.run(adapter.list_sessions(SessionQuery(), context()))
    assert exc.value.code == AdapterErrorCode.UNAVAILABLE
    assert "database password" not in str(exc.value)


def test_pagination_cursor_is_single_use_and_returns_consistent_snapshot():
    adapter = make_adapter()
    first = asyncio.run(adapter.list_sessions(SessionQuery(page_size=1), context()))
    assert len(first.items) == 1
    assert first.next_cursor
    second = asyncio.run(
        adapter.list_sessions(
            SessionQuery(page_size=1, cursor=first.next_cursor), context()
        )
    )
    assert len(second.items) == 1
    assert second.items[0].session_id == "4102"
    with pytest.raises(AdapterError) as exc:
        asyncio.run(
            adapter.list_sessions(
                SessionQuery(page_size=1, cursor=first.next_cursor), context()
            )
        )
    assert exc.value.code == AdapterErrorCode.CONFLICT


def test_malformed_xml_is_rejected():
    adapter = make_adapter(transport=FakeJunosTransport(payload=b"<rpc-reply>"))
    with pytest.raises(AdapterError) as exc:
        asyncio.run(adapter.list_sessions(SessionQuery(), context()))
    assert exc.value.code == AdapterErrorCode.INVALID_RESPONSE


def test_duplicate_session_ids_are_rejected():
    duplicate = _XML.replace(
        b"<session-id>4102</session-id>", b"<session-id>4101</session-id>"
    )
    adapter = make_adapter(transport=FakeJunosTransport(payload=duplicate))
    with pytest.raises(AdapterError) as exc:
        asyncio.run(adapter.list_sessions(SessionQuery(), context()))
    assert exc.value.code == AdapterErrorCode.INVALID_RESPONSE


def test_timeout_is_retryable_and_sanitized():
    adapter = make_adapter(transport=FakeJunosTransport(error=TimeoutError()))
    with pytest.raises(AdapterError) as exc:
        asyncio.run(adapter.list_sessions(SessionQuery(), context()))
    assert exc.value.code == AdapterErrorCode.TIMEOUT
    assert exc.value.retryable


def test_response_size_limit_is_enforced():
    adapter = make_adapter(
        transport=FakeJunosTransport(payload=_XML + (b" " * 2048)),
        max_response_bytes=1024,
    )
    with pytest.raises(AdapterError) as exc:
        asyncio.run(adapter.list_sessions(SessionQuery(), context()))
    assert exc.value.code == AdapterErrorCode.RATE_LIMITED


def test_missing_known_hosts_is_rejected():
    with pytest.raises(ValueError, match="known_hosts"):
        make_adapter(known_hosts="")



def test_xml_document_declarations_are_rejected():
    payload = b'<!DOCTYPE x [<!ENTITY y "expanded">]><rpc-reply>&y;</rpc-reply>'
    adapter = make_adapter(transport=FakeJunosTransport(payload=payload))
    with pytest.raises(AdapterError) as exc:
        asyncio.run(adapter.list_sessions(SessionQuery(), context()))
    assert exc.value.code == AdapterErrorCode.INVALID_RESPONSE


def test_netconf_rpc_error_is_not_reported_as_success():
    payload = b"<rpc-reply><rpc-error><error-message>permission denied</error-message></rpc-error></rpc-reply>"
    adapter = make_adapter(transport=FakeJunosTransport(payload=payload))
    with pytest.raises(AdapterError) as exc:
        asyncio.run(adapter.list_sessions(SessionQuery(), context()))
    assert exc.value.code == AdapterErrorCode.PERMISSION_DENIED
