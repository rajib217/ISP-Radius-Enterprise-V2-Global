from datetime import UTC, datetime, timedelta
from decimal import Decimal
from ipaddress import IPv4Address

import pytest

from isp_radius.adapters.contracts import (
    AdapterError,
    AdapterErrorCode,
    AdapterFamily,
    AdapterHealth,
    AdapterMetadata,
    AdapterRequestContext,
    AlarmSeverity,
    Capability,
    DeviceAlarm,
    DeviceAlarmPage,
    DeviceInventoryPage,
    DeviceInventoryQuery,
    DeviceSession,
    OpticalMetric,
    OpticalMetricPage,
    OnuInventoryItem,
    OnuOperationalState,
    PonPortInventoryItem,
    PonPortInventoryPage,
    PortOperationalState,
    SessionPage,
    SessionQuery,
    SessionState,
    require_capability,
    require_device_inventory,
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
        return SessionPage(items=(), observed_at=datetime.now(UTC))


class OltInventoryAdapter(FakeAdapter):
    metadata = AdapterMetadata(
        adapter_id="test.fake-olt",
        vendor="Example",
        product_families=("Lab OLT",),
        family=AdapterFamily.OLT,
        adapter_version="0.1.0",
    )
    capabilities = frozenset(
        {
            Capability.DEVICE_HEALTH_READ,
            Capability.ONU_INVENTORY_READ,
            Capability.PON_PORT_READ,
            Capability.OPTICAL_METRICS_READ,
            Capability.ALARM_LIST,
        }
    )

    async def list_onus(self, query, context):
        return DeviceInventoryPage(items=(), observed_at=datetime.now(UTC))

    async def list_pon_ports(self, query, context):
        return PonPortInventoryPage(items=(), observed_at=datetime.now(UTC))

    async def list_optical_metrics(self, query, context):
        return OpticalMetricPage(items=(), observed_at=datetime.now(UTC))

    async def list_alarms(self, query, context):
        return DeviceAlarmPage(items=(), observed_at=datetime.now(UTC))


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
        started_at=datetime(2026, 12, 3, tzinfo=UTC),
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


def test_olt_inventory_contract_is_separate_and_capability_gated():
    adapter = require_device_inventory(OltInventoryAdapter())
    assert callable(adapter.list_onus)
    assert callable(adapter.list_pon_ports)
    assert callable(adapter.list_optical_metrics)
    assert callable(adapter.list_alarms)


def test_olt_inventory_contract_does_not_treat_onu_discovery_as_inventory():
    class DiscoveryOnlyAdapter(FakeAdapter):
        capabilities = frozenset({Capability.ONU_DISCOVER})

    with pytest.raises(NotImplementedError, match="OLT inventory capability"):
        require_device_inventory(DiscoveryOnlyAdapter())


def test_olt_declared_capability_requires_its_method():
    class IncompleteOltAdapter(FakeAdapter):
        capabilities = frozenset({Capability.ONU_INVENTORY_READ})

    with pytest.raises(TypeError, match="list_onus"):
        require_device_inventory(IncompleteOltAdapter())


@pytest.mark.parametrize("page_size", [0, -1, 501])
def test_olt_inventory_query_rejects_unbounded_page_sizes(page_size):
    with pytest.raises(ValueError, match="page_size"):
        DeviceInventoryQuery(page_size=page_size)


def test_olt_inventory_query_accepts_opaque_device_and_port_ids():
    query = DeviceInventoryQuery(
        page_size=200,
        device_id="device-opaque-1",
        pon_port_id="pon-opaque-1",
    )
    assert query.device_id == "device-opaque-1"
    assert query.pon_port_id == "pon-opaque-1"


def test_onu_inventory_requires_timezone_aware_observation_and_opaque_ids():
    item = OnuInventoryItem(
        onu_id="onu-opaque-1",
        device_id="olt-opaque-1",
        pon_port_id="pon-opaque-1",
        vendor_serial="VENDOR123456",
        operational_state=OnuOperationalState.ONLINE,
        observed_at=datetime(2026, 12, 4, tzinfo=UTC),
    )
    assert item.vendor_serial == "VENDOR123456"

    with pytest.raises(ValueError, match="timezone-aware"):
        OnuInventoryItem(
            onu_id="onu-1",
            device_id="olt-1",
            pon_port_id="pon-1",
            vendor_serial=None,
            operational_state=OnuOperationalState.UNKNOWN,
            observed_at=datetime(2026, 12, 4),
        )


def test_pon_port_inventory_uses_distinct_operational_state():
    item = PonPortInventoryItem(
        pon_port_id="pon-1",
        device_id="olt-1",
        operational_state=PortOperationalState.UP,
        observed_at=datetime(2026, 12, 4, tzinfo=UTC),
    )
    assert item.operational_state is PortOperationalState.UP


def test_optical_metric_requires_finite_decimal_and_explicit_unit():
    metric = OpticalMetric(
        onu_id="onu-1",
        metric_name="rx_power",
        value=Decimal("-21.75"),
        unit="dBm",
        observed_at=datetime(2026, 12, 4, tzinfo=UTC),
    )
    assert metric.value == Decimal("-21.75")
    assert metric.unit == "dBm"

    with pytest.raises(ValueError, match="finite"):
        OpticalMetric(
            onu_id="onu-1",
            metric_name="rx_power",
            value=Decimal("NaN"),
            unit="dBm",
            observed_at=datetime(2026, 12, 4, tzinfo=UTC),
        )


def test_alarm_preserves_vendor_severity_and_validates_time_order():
    observed_at = datetime(2026, 12, 4, tzinfo=UTC)
    alarm = DeviceAlarm(
        alarm_id="alarm-1",
        device_id="olt-1",
        severity=AlarmSeverity.MAJOR,
        source_code="VENDOR-LOS-001",
        observed_at=observed_at,
        cleared_at=observed_at + timedelta(minutes=5),
    )
    assert alarm.severity is AlarmSeverity.MAJOR

    with pytest.raises(ValueError, match="earlier"):
        DeviceAlarm(
            alarm_id="alarm-2",
            device_id="olt-1",
            severity=AlarmSeverity.INDETERMINATE,
            source_code="VENDOR-UNKNOWN",
            observed_at=observed_at,
            cleared_at=observed_at - timedelta(seconds=1),
        )


@pytest.mark.parametrize(
    "page_type,item_type",
    [
        (DeviceInventoryPage, OnuInventoryItem),
        (PonPortInventoryPage, PonPortInventoryItem),
        (OpticalMetricPage, OpticalMetric),
        (DeviceAlarmPage, DeviceAlarm),
    ],
)
def test_olt_pages_enforce_maximum_item_count_and_timezone(page_type, item_type):
    observed_at = datetime(2026, 12, 4, tzinfo=UTC)
    with pytest.raises(ValueError, match="more than 500"):
        page_type(items=tuple(object() for _ in range(501)), observed_at=observed_at)

    with pytest.raises(ValueError, match="timezone-aware"):
        page_type(items=(), observed_at=datetime(2026, 12, 4))
