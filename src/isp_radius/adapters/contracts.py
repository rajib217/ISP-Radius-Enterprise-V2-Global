"""Stable contracts shared by vendor-specific network adapters.

Concrete drivers must be capability-gated and tested against exact device/firmware
versions. This module deliberately defines read-only inventory contracts first;
mutating device operations require a separate reviewed contract.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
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


def utc_now() -> datetime:
    """Small utility for adapters to timestamp observations consistently."""
    return datetime.now(timezone.utc)
