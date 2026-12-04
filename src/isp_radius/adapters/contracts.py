"""Stable contracts shared by vendor-specific network adapters.

Concrete drivers must be capability-gated and tested against exact device/firmware
versions. Read-only inventory contracts are defined first; device mutations require
a separate reviewed contract.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from ipaddress import IPv4Address, IPv6Address
from typing import Protocol


class AdapterFamily(StrEnum):
    BNG = "bng"
    OLT = "olt"
    TRANSPORT = "transport"


class Capability(StrEnum):
    DEVICE_HEALTH_READ = "device.health.read"
    SESSION_LIST = "session.list"
    SESSION_DISCONNECT = "session.disconnect"
    ONU_DISCOVER = "onu.discover"
    ONU_INVENTORY_READ = "onu.inventory.read"
    PON_PORT_READ = "pon.port.read"
    OPTICAL_METRICS_READ = "optical.metrics.read"
    ALARM_LIST = "alarm.list"
    ONU_OPTICAL_READ = "onu.optical.read"
    ONU_PROVISION = "onu.provision"


class AdapterErrorCode(StrEnum):
    UNAVAILABLE = "unavailable"
    TIMEOUT = "timeout"
    AUTHENTICATION_FAILED = "authentication_failed"
    PERMISSION_DENIED = "permission_denied"
    RATE_LIMITED = "rate_limited"
    INVALID_RESPONSE = "invalid_response"
    CONFLICT = "conflict"


class AdapterError(RuntimeError):
    """Sanitized adapter failure; never attach credentials or raw device output."""

    def __init__(
        self,
        code: AdapterErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> None:
        safe_message = message.strip()
        if not safe_message or len(safe_message) > 240:
            raise ValueError("adapter error message must contain 1..240 characters")
        if any(ord(char) < 32 for char in safe_message):
            raise ValueError("adapter error message must not contain control characters")
        self.code = code
        self.retryable = retryable
        super().__init__(safe_message)


@dataclass(frozen=True, slots=True)
class AdapterMetadata:
    adapter_id: str
    vendor: str
    product_families: tuple[str, ...]
    family: AdapterFamily
    adapter_version: str
    supported_firmware: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AdapterHealth:
    reachable: bool
    observed_at: str
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class AdapterRequestContext:
    """Server-derived request context; it contains no device credentials."""

    tenant_id: str
    correlation_id: str
    actor_id: str | None = None

    def __post_init__(self) -> None:
        for field_name, value in (
            ("tenant_id", self.tenant_id),
            ("correlation_id", self.correlation_id),
        ):
            if not value.strip() or len(value) > 128:
                raise ValueError(f"{field_name} must contain 1..128 characters")
        if self.actor_id is not None and (
            not self.actor_id.strip() or len(self.actor_id) > 128
        ):
            raise ValueError("actor_id must contain 1..128 characters")


@dataclass(frozen=True, slots=True)
class SessionQuery:
    """Bounded read-only session inventory query using opaque application IDs."""

    page_size: int = 100
    cursor: str | None = None
    nas_id: str | None = None
    subscriber_id: str | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.page_size <= 500:
            raise ValueError("page_size must be between 1 and 500")
        for field_name, value in (
            ("cursor", self.cursor),
            ("nas_id", self.nas_id),
            ("subscriber_id", self.subscriber_id),
        ):
            if value is not None and (not value.strip() or len(value) > 512):
                raise ValueError(f"{field_name} must contain 1..512 characters")


class SessionState(StrEnum):
    ACTIVE = "active"
    IDLE = "idle"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class DeviceSession:
    session_id: str
    subscriber_id: str
    nas_id: str
    state: SessionState
    started_at: datetime
    framed_ip_address: IPv4Address | IPv6Address | None = None

    def __post_init__(self) -> None:
        for field_name, value in (
            ("session_id", self.session_id),
            ("subscriber_id", self.subscriber_id),
            ("nas_id", self.nas_id),
        ):
            if not value.strip() or len(value) > 256:
                raise ValueError(f"{field_name} must contain 1..256 characters")
        if self.started_at.tzinfo is None or self.started_at.utcoffset() is None:
            raise ValueError("started_at must be timezone-aware")


@dataclass(frozen=True, slots=True)
class SessionPage:
    items: tuple[DeviceSession, ...]
    observed_at: datetime
    next_cursor: str | None = None

    def __post_init__(self) -> None:
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware")
        if len(self.items) > 500:
            raise ValueError("session page cannot contain more than 500 items")
        if self.next_cursor is not None and (
            not self.next_cursor.strip() or len(self.next_cursor) > 512
        ):
            raise ValueError("next_cursor must contain 1..512 characters")


@dataclass(frozen=True, slots=True)
class DeviceInventoryQuery:
    """Bounded OLT inventory query using opaque, server-owned device identifiers."""

    page_size: int = 100
    cursor: str | None = None
    device_id: str | None = None
    pon_port_id: str | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.page_size <= 500:
            raise ValueError("page_size must be between 1 and 500")
        for field_name, value in (
            ("cursor", self.cursor),
            ("device_id", self.device_id),
            ("pon_port_id", self.pon_port_id),
        ):
            if value is not None and (not value.strip() or len(value) > 512):
                raise ValueError(f"{field_name} must contain 1..512 characters")


class OnuOperationalState(StrEnum):
    ONLINE = "online"
    OFFLINE = "offline"
    LOS = "loss_of_signal"
    UNKNOWN = "unknown"


class PortOperationalState(StrEnum):
    UP = "up"
    DOWN = "down"
    UNKNOWN = "unknown"


class AlarmSeverity(StrEnum):
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"
    WARNING = "warning"
    INDETERMINATE = "indeterminate"


@dataclass(frozen=True, slots=True)
class OnuInventoryItem:
    onu_id: str
    device_id: str
    pon_port_id: str
    vendor_serial: str | None
    operational_state: OnuOperationalState
    observed_at: datetime

    def __post_init__(self) -> None:
        for field_name, value in (
            ("onu_id", self.onu_id),
            ("device_id", self.device_id),
            ("pon_port_id", self.pon_port_id),
        ):
            if not value.strip() or len(value) > 256:
                raise ValueError(f"{field_name} must contain 1..256 characters")
        if self.vendor_serial is not None and (
            not self.vendor_serial.strip() or len(self.vendor_serial) > 128
        ):
            raise ValueError("vendor_serial must contain 1..128 characters when supplied")
        _require_aware(self.observed_at, "observed_at")


@dataclass(frozen=True, slots=True)
class PonPortInventoryItem:
    pon_port_id: str
    device_id: str
    operational_state: PortOperationalState
    observed_at: datetime

    def __post_init__(self) -> None:
        for field_name, value in (
            ("pon_port_id", self.pon_port_id),
            ("device_id", self.device_id),
        ):
            if not value.strip() or len(value) > 256:
                raise ValueError(f"{field_name} must contain 1..256 characters")
        _require_aware(self.observed_at, "observed_at")


@dataclass(frozen=True, slots=True)
class OpticalMetric:
    onu_id: str
    metric_name: str
    value: Decimal
    unit: str
    observed_at: datetime

    def __post_init__(self) -> None:
        for field_name, value in (
            ("onu_id", self.onu_id),
            ("metric_name", self.metric_name),
            ("unit", self.unit),
        ):
            if not value.strip() or len(value) > 64:
                raise ValueError(f"{field_name} must contain 1..64 characters")
        if not self.value.is_finite():
            raise ValueError("optical metric value must be finite")
        _require_aware(self.observed_at, "observed_at")


@dataclass(frozen=True, slots=True)
class DeviceAlarm:
    alarm_id: str
    device_id: str
    severity: AlarmSeverity
    source_code: str
    observed_at: datetime
    cleared_at: datetime | None = None

    def __post_init__(self) -> None:
        for field_name, value in (
            ("alarm_id", self.alarm_id),
            ("device_id", self.device_id),
            ("source_code", self.source_code),
        ):
            if not value.strip() or len(value) > 256:
                raise ValueError(f"{field_name} must contain 1..256 characters")
        _require_aware(self.observed_at, "observed_at")
        if self.cleared_at is not None:
            _require_aware(self.cleared_at, "cleared_at")
            if self.cleared_at < self.observed_at:
                raise ValueError("cleared_at cannot be earlier than observed_at")


@dataclass(frozen=True, slots=True)
class DeviceInventoryPage:
    items: tuple[OnuInventoryItem, ...]
    observed_at: datetime
    next_cursor: str | None = None

    def __post_init__(self) -> None:
        _validate_page(self.items, self.observed_at, self.next_cursor)


@dataclass(frozen=True, slots=True)
class PonPortInventoryPage:
    items: tuple[PonPortInventoryItem, ...]
    observed_at: datetime
    next_cursor: str | None = None

    def __post_init__(self) -> None:
        _validate_page(self.items, self.observed_at, self.next_cursor)


@dataclass(frozen=True, slots=True)
class OpticalMetricPage:
    items: tuple[OpticalMetric, ...]
    observed_at: datetime
    next_cursor: str | None = None

    def __post_init__(self) -> None:
        _validate_page(self.items, self.observed_at, self.next_cursor)


@dataclass(frozen=True, slots=True)
class DeviceAlarmPage:
    items: tuple[DeviceAlarm, ...]
    observed_at: datetime
    next_cursor: str | None = None

    def __post_init__(self) -> None:
        _validate_page(self.items, self.observed_at, self.next_cursor)


def _require_aware(value: datetime, field_name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")


def _validate_page(items: tuple[object, ...], observed_at: datetime, next_cursor: str | None) -> None:
    _require_aware(observed_at, "observed_at")
    if len(items) > 500:
        raise ValueError("inventory page cannot contain more than 500 items")
    if next_cursor is not None and (
        not next_cursor.strip() or len(next_cursor) > 512
    ):
        raise ValueError("next_cursor must contain 1..512 characters")


class NetworkAdapter(Protocol):
    @property
    def metadata(self) -> AdapterMetadata: ...

    @property
    def capabilities(self) -> frozenset[Capability]: ...

    async def health(self) -> AdapterHealth: ...


class SessionInventoryAdapter(NetworkAdapter, Protocol):
    """Optional read-only BNG/NAS session inventory capability."""

    async def list_sessions(
        self,
        query: SessionQuery,
        context: AdapterRequestContext,
    ) -> SessionPage: ...


class DeviceInventoryAdapter(NetworkAdapter, Protocol):
    """Optional read-only OLT inventory capability; not a RADIUS session source."""

    async def list_onus(
        self,
        query: DeviceInventoryQuery,
        context: AdapterRequestContext,
    ) -> DeviceInventoryPage: ...

    async def list_pon_ports(
        self,
        query: DeviceInventoryQuery,
        context: AdapterRequestContext,
    ) -> PonPortInventoryPage: ...

    async def list_optical_metrics(
        self,
        query: DeviceInventoryQuery,
        context: AdapterRequestContext,
    ) -> OpticalMetricPage: ...

    async def list_alarms(
        self,
        query: DeviceInventoryQuery,
        context: AdapterRequestContext,
    ) -> DeviceAlarmPage: ...


def require_capability(adapter: NetworkAdapter, capability: Capability) -> None:
    """Fail closed when an adapter has not explicitly declared a capability."""
    if capability not in adapter.capabilities:
        raise NotImplementedError(
            f"Adapter {adapter.metadata.adapter_id!r} does not support {capability.value!r}"
        )


def require_session_inventory(adapter: NetworkAdapter) -> SessionInventoryAdapter:
    """Return a session-capable adapter or fail closed before any device call."""
    require_capability(adapter, Capability.SESSION_LIST)
    if not hasattr(adapter, "list_sessions"):
        raise TypeError(
            f"Adapter {adapter.metadata.adapter_id!r} declares session.list "
            "but does not implement list_sessions"
        )
    return adapter  # type: ignore[return-value]


def require_device_inventory(adapter: NetworkAdapter) -> DeviceInventoryAdapter:
    """Return an OLT inventory adapter only when all declared read methods exist."""
    required = {
        Capability.ONU_INVENTORY_READ: "list_onus",
        Capability.PON_PORT_READ: "list_pon_ports",
        Capability.OPTICAL_METRICS_READ: "list_optical_metrics",
        Capability.ALARM_LIST: "list_alarms",
    }
    declared = adapter.capabilities.intersection(required)
    if not declared:
        raise NotImplementedError("Adapter does not declare an OLT inventory capability")
    missing = [
        method_name
        for capability, method_name in required.items()
        if capability in declared and not hasattr(adapter, method_name)
    ]
    if missing:
        raise TypeError(
            f"Adapter {adapter.metadata.adapter_id!r} declares inventory capability "
            f"without implementing: {', '.join(sorted(missing))}"
        )
    return adapter  # type: ignore[return-value]


def utc_now() -> datetime:
    """Small utility for adapters to timestamp observations consistently."""
    return datetime.now(UTC)
