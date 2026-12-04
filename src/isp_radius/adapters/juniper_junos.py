"""Read-only Juniper Junos MX subscriber inventory over NETCONF/SSH.

Only the fixed get-subscribers operational RPC is issued. No arbitrary RPC,
CLI command, configuration, commit, or subscriber mutation is exposed.
"""
from __future__ import annotations

import asyncio
import secrets
import time
import xml.etree.ElementTree as ET
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from ipaddress import ip_address, ip_interface
from typing import Protocol

from isp_radius.adapters.contracts import (
    AdapterError,
    AdapterErrorCode,
    AdapterFamily,
    AdapterHealth,
    AdapterMetadata,
    AdapterRequestContext,
    Capability,
    DeviceSession,
    SessionPage,
    SessionQuery,
    SessionState,
)


class JunosTransport(Protocol):
    async def get_subscribers(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        known_hosts: str,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> bytes: ...


class NcclientJunosTransport:
    """NETCONF/SSH transport with mandatory known-host verification."""

    async def get_subscribers(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        known_hosts: str,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> bytes:
        def request() -> bytes:
            try:
                from ncclient import manager
                from ncclient.xml_ import new_ele, sub_ele
            except ImportError:
                raise RuntimeError("The optional ncclient dependency is not installed") from None

            with manager.connect(
                host=host,
                port=port,
                username=username,
                password=password,
                hostkey_verify=True,
                known_hosts=known_hosts,
                allow_agent=False,
                look_for_keys=False,
                device_params={"name": "junos"},
                timeout=timeout_seconds,
            ) as device:
                rpc = new_ele("get-subscribers")
                sub_ele(rpc, "detail")
                reply = device.dispatch(rpc)
                payload = reply.xml.encode("utf-8")
                if len(payload) > max_response_bytes:
                    raise OverflowError("NETCONF subscriber response exceeded configured limit")
                return payload

        return await asyncio.to_thread(request)


@dataclass(frozen=True, slots=True)
class _Snapshot:
    tenant_id: str
    items: tuple[DeviceSession, ...]
    observed_at: datetime
    expires_at: float
    offset: int


@dataclass(slots=True)
class JuniperJunosAdapter:
    """Tenant-bound, read-only Juniper MX active subscriber inventory."""

    host: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    tenant_id: str
    nas_id: str
    subscriber_id_resolver: Callable[[str], str | None] = field(repr=False)
    known_hosts: str
    port: int = 830
    timeout_seconds: float = 10.0
    max_response_bytes: int = 8 * 1024 * 1024
    max_sessions: int = 10_000
    snapshot_ttl_seconds: float = 60.0
    transport: JunosTransport = field(default_factory=NcclientJunosTransport, repr=False)
    _snapshots: OrderedDict[str, _Snapshot] = field(
        default_factory=OrderedDict, init=False, repr=False
    )

    def __post_init__(self) -> None:
        if (
            not self.host.strip()
            or any(char.isspace() for char in self.host)
            or "/" in self.host
            or "@" in self.host
        ):
            raise ValueError("host must be a hostname or IP address")
        if (
            not self.username
            or not self.password
            or any(ord(char) < 32 for char in self.username + self.password)
        ):
            raise ValueError("Junos credentials are invalid")
        if not self.tenant_id.strip() or not self.nas_id.strip():
            raise ValueError("tenant_id and nas_id must not be empty")
        if not self.known_hosts.strip():
            raise ValueError("known_hosts must reference a trusted SSH known-hosts file")
        if not 1 <= self.port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        if not 0.1 <= self.timeout_seconds <= 60:
            raise ValueError("timeout_seconds must be between 0.1 and 60")
        if not 1024 <= self.max_response_bytes <= 32 * 1024 * 1024:
            raise ValueError("max_response_bytes must be between 1 KiB and 32 MiB")
        if not 1 <= self.max_sessions <= 50_000:
            raise ValueError("max_sessions must be between 1 and 50000")
        if not 1 <= self.snapshot_ttl_seconds <= 300:
            raise ValueError("snapshot_ttl_seconds must be between 1 and 300")

    @property
    def metadata(self) -> AdapterMetadata:
        return AdapterMetadata(
            adapter_id="juniper.junos.netconf",
            vendor="Juniper Networks",
            product_families=("MX Series BNG",),
            family=AdapterFamily.BNG,
            adapter_version="0.1.0",
            supported_firmware=("Junos OS release to be lab-validated",),
        )

    @property
    def capabilities(self) -> frozenset[Capability]:
        return frozenset({Capability.DEVICE_HEALTH_READ, Capability.SESSION_LIST})

    async def health(self) -> AdapterHealth:
        try:
            await self._fetch_xml()
        except AdapterError:
            return AdapterHealth(reachable=False, observed_at=datetime.now(UTC).isoformat())
        return AdapterHealth(reachable=True, observed_at=datetime.now(UTC).isoformat())

    async def list_sessions(
        self,
        query: SessionQuery,
        context: AdapterRequestContext,
    ) -> SessionPage:
        if context.tenant_id != self.tenant_id:
            raise AdapterError(
                AdapterErrorCode.PERMISSION_DENIED,
                "Adapter tenant context does not match configured NAS tenant",
            )
        if query.nas_id is not None and query.nas_id != self.nas_id:
            return SessionPage(items=(), observed_at=datetime.now(UTC))

        if query.cursor is not None:
            snapshot = self._take_snapshot(query.cursor, context.tenant_id)
            sessions, observed_at, offset = (
                snapshot.items,
                snapshot.observed_at,
                snapshot.offset,
            )
        else:
            observed_at = datetime.now(UTC)
            sessions = await self._fetch_active_sessions(observed_at)
            if query.subscriber_id is not None:
                sessions = tuple(
                    item for item in sessions if item.subscriber_id == query.subscriber_id
                )
            offset = 0

        page = sessions[offset : offset + query.page_size]
        next_offset = offset + len(page)
        cursor = None
        if next_offset < len(sessions):
            cursor = self._store_snapshot(
                sessions=sessions,
                tenant_id=context.tenant_id,
                observed_at=observed_at,
                offset=next_offset,
            )
        return SessionPage(items=page, observed_at=observed_at, next_cursor=cursor)

    async def _fetch_xml(self) -> bytes:
        try:
            payload = await self.transport.get_subscribers(
                host=self.host,
                port=self.port,
                username=self.username,
                password=self.password,
                known_hosts=self.known_hosts,
                timeout_seconds=self.timeout_seconds,
                max_response_bytes=self.max_response_bytes,
            )
        except TimeoutError:
            raise AdapterError(
                AdapterErrorCode.TIMEOUT, "Junos NETCONF request timed out", retryable=True
            ) from None
        except OverflowError:
            raise AdapterError(
                AdapterErrorCode.RATE_LIMITED,
                "Junos subscriber response exceeded the configured size limit",
            ) from None
        except Exception:  # noqa: BLE001 - sanitize ncclient, SSH and transport failures
            raise AdapterError(
                AdapterErrorCode.UNAVAILABLE,
                "Junos NETCONF endpoint is unavailable or rejected the connection",
                retryable=True,
            ) from None
        if not isinstance(payload, bytes) or len(payload) > self.max_response_bytes:
            raise AdapterError(
                AdapterErrorCode.RATE_LIMITED,
                "Junos subscriber response exceeded the configured size limit",
            )
        _parse_junos_xml(payload)
        return payload

    async def _fetch_active_sessions(self, observed_at: datetime) -> tuple[DeviceSession, ...]:
        payload = await self._fetch_xml()
        root = _parse_junos_xml(payload)

        records: list[dict[str, str]] = []
        for element in root.iter():
            fields = {
                _local_name(child.tag): (child.text or "").strip()
                for child in list(element)
                if isinstance(child.tag, str)
            }
            if (
                ("session-id" in fields or "radius-accounting-id" in fields)
                and "user-name" in fields
            ):
                records.append(fields)
        if len(records) > self.max_sessions:
            raise AdapterError(
                AdapterErrorCode.RATE_LIMITED,
                "Junos subscriber inventory exceeded the configured record limit",
            )

        sessions: list[DeviceSession] = []
        seen_ids: set[str] = set()
        for record in records:
            state = record.get("state", "Active").strip().lower()
            if state not in {"active", "active, tunneled"}:
                continue
            username = record.get("user-name", "")
            session_id = record.get("session-id") or record.get("radius-accounting-id") or ""
            if not username or not session_id:
                raise AdapterError(
                    AdapterErrorCode.INVALID_RESPONSE,
                    "Junos subscriber record is missing identity fields",
                )
            if session_id in seen_ids:
                raise AdapterError(
                    AdapterErrorCode.INVALID_RESPONSE,
                    "Junos returned duplicate active subscriber session identifiers",
                )
            seen_ids.add(session_id)
            try:
                subscriber_id = self.subscriber_id_resolver(username)
            except Exception:  # noqa: BLE001 - never expose resolver/database details
                raise AdapterError(
                    AdapterErrorCode.UNAVAILABLE,
                    "Tenant-scoped subscriber mapping lookup failed",
                    retryable=True,
                ) from None
            if not isinstance(subscriber_id, str) or not subscriber_id.strip():
                raise AdapterError(
                    AdapterErrorCode.INVALID_RESPONSE,
                    "An active Junos user has no tenant-scoped subscriber mapping",
                )
            address = _parse_address(
                record.get("ip-address") or record.get("ipv6-address", "")
            )
            sessions.append(
                DeviceSession(
                    session_id=session_id,
                    subscriber_id=subscriber_id,
                    nas_id=self.nas_id,
                    state=SessionState.ACTIVE,
                    # Junos login-time can be rendered with ambiguous timezone
                    # abbreviations. Use observation time, never guess a zone.
                    started_at=observed_at,
                    framed_ip_address=address,
                )
            )
        return tuple(sorted(sessions, key=lambda item: item.session_id))

    def _store_snapshot(
        self,
        *,
        sessions: tuple[DeviceSession, ...],
        tenant_id: str,
        observed_at: datetime,
        offset: int,
    ) -> str:
        self._expire_snapshots()
        token = secrets.token_urlsafe(32)
        self._snapshots[token] = _Snapshot(
            tenant_id=tenant_id,
            items=sessions,
            observed_at=observed_at,
            expires_at=time.monotonic() + self.snapshot_ttl_seconds,
            offset=offset,
        )
        self._snapshots.move_to_end(token)
        while len(self._snapshots) > 16:
            self._snapshots.popitem(last=False)
        return token

    def _take_snapshot(self, cursor: str, tenant_id: str) -> _Snapshot:
        self._expire_snapshots()
        snapshot = self._snapshots.get(cursor)
        if snapshot is None or snapshot.tenant_id != tenant_id:
            raise AdapterError(
                AdapterErrorCode.CONFLICT, "Junos pagination cursor is expired or invalid"
            )
        self._snapshots.pop(cursor, None)
        return snapshot

    def _expire_snapshots(self) -> None:
        now = time.monotonic()
        for token in tuple(self._snapshots):
            if self._snapshots[token].expires_at <= now:
                self._snapshots.pop(token, None)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].replace("_", "-").lower()


def _parse_address(value: str):
    if not value or value.lower() in {"tunnel-switched", "none", "n/a"}:
        return None
    try:
        if "/" in value:
            return ip_interface(value).ip
        return ip_address(value)
    except ValueError:
        raise AdapterError(
            AdapterErrorCode.INVALID_RESPONSE, "Junos returned an invalid subscriber IP address"
        ) from None


def _parse_junos_xml(payload: bytes) -> ET.Element:
    upper_payload = payload.upper()
    if b"<!DOCTYPE" in upper_payload or b"<!ENTITY" in upper_payload:
        raise AdapterError(
            AdapterErrorCode.INVALID_RESPONSE,
            "Junos XML response contains a prohibited document declaration",
        )
    try:
        root = ET.fromstring(payload)
    except ET.ParseError:
        raise AdapterError(
            AdapterErrorCode.INVALID_RESPONSE, "Junos returned malformed subscriber XML"
        ) from None
    if any(_local_name(element.tag) == "rpc-error" for element in root.iter()):
        raise AdapterError(
            AdapterErrorCode.PERMISSION_DENIED,
            "Junos rejected the read-only subscriber inventory RPC",
        )
    return root
