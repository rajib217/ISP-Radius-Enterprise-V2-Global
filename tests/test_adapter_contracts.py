from datetime import datetime, timezone
from ipaddress import IPv4Address

import pytest

from isp_radius.adapters.contracts import (
    AdapterError,
    AdapterErrorCode,
    AdapterFamily,
    AdapterMetadata,
    AdapterRequestContext,
    Capability,
    DeviceSession,
    SessionPage,
    SessionQuery,
    SessionState,
    require_capability,
    require_session_inventory,
)


class FakeAdapter:
    metadata = AdapterMetadata(
        adapter_id="test.fake-bng",
        vendor="Example",
        product_families=("Lab BNG",),
        family=AdapterFamily.BNG,
        adapter_version="0.1.0",
    )
    capabilities = frozenset({Capability.DEVICE_HEALTH_READ})


class SessionAdapter(FakeAdapter):
    capabilities = frozenset({Capability.DEVICE_HEALTH_READ, Capability.SESSION_LIST})

    async def list_sessions(self, query, context):
        return SessionPage(
            items=(),
            observed_at=datetime.now(timezone.utc),
        )


def test_declared_capability_is_accepted():
    require_capability(FakeAdapter(), Capability.DEVICE_HEALTH_READ)


def test_undeclared_capability_fails_closed():
    with pytest.raises(NotImplementedError):
        require_capability(FakeAdapter(), Capability.SESSION_DISCONNECT)


def test_session_capability_requires_protocol_implementation():
    class DeclaredButIncompleteAdapter(FakeAdapter):
        capabilities = frozenset({Capability.DEVICE_HEALTH_READ, Capability.SESSION_LIST})

    with pytest.raises(TypeError, match="does not implement list_sessions"):
        require_session_inventory(DeclaredButIncompleteAdapter())


def test_session_inventory_contract_is_capability_gated():
    adapter = require_session_inventory(SessionAdapter())
    assert callable(adapter.list_sessions)


@pytest.mark.parametrize("page_size", [0, -1, 501])
def test_session_query_rejects_unbounded_page_sizes(page_size):
    with pytest.raises(ValueError, match="page_size"):
        SessionQuery(page_size=page_size)


def test_session_query_accepts_bounded_opaque_filters():
    query = SessionQuery(page_size=250, nas_id="nas-opaque-1", subscriber_id="sub-opaque-1")
    assert query.page_size == 250
    assert query.nas_id == "nas-opaque-1"


def test_request_context_requires_server_scoped_tenant_and_correlation():
    with pytest.raises(ValueError, match="tenant_id"):
        AdapterRequestContext(tenant_id=" ", correlation_id="req-1")

    context = AdapterRequestContext(
        tenant_id="tenant-opaque-1",
        correlation_id="req-1",
        actor_id="operator-opaque-1",
    )
    assert context.tenant_id == "tenant-opaque-1"


def test_device_session_requires_timezone_aware_timestamp():
    with pytest.raises(ValueError, match="timezone-aware"):
        DeviceSession(
            session_id="session-1",
            subscriber_id="subscriber-1",
            nas_id="nas-1",
            state=SessionState.ACTIVE,
            started_at=datetime(2026, 12, 3),
        )


def test_device_session_accepts_ip_address_and_aware_timestamp():
    session = DeviceSession(
        session_id="session-1",
        subscriber_id="subscriber-1",
        nas_id="nas-1",
        state=SessionState.ACTIVE,
        started_at=datetime(2026, 12, 3, tzinfo=timezone.utc),
        framed_ip_address=IPv4Address("192.0.2.10"),
    )
    assert str(session.framed_ip_address) == "192.0.2.10"


def test_session_page_rejects_naive_observation_time():
    with pytest.raises(ValueError, match="timezone-aware"):
        SessionPage(items=(), observed_at=datetime(2026, 12, 3))


def test_adapter_error_exposes_stable_code_and_retryability():
    error = AdapterError(
        AdapterErrorCode.TIMEOUT,
        "Device request timed out",
        retryable=True,
    )
    assert error.code is AdapterErrorCode.TIMEOUT
    assert error.retryable is True
    assert str(error) == "Device request timed out"


def test_adapter_error_rejects_control_characters():
    with pytest.raises(ValueError, match="control characters"):
        AdapterError(AdapterErrorCode.INVALID_RESPONSE, "bad\nraw response")
