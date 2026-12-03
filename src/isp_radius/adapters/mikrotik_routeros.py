"""Read-only MikroTik RouterOS REST adapter for active PPP sessions.

The adapter uses HTTPS GET only. It never issues RouterOS POST/PUT/PATCH/DELETE
requests and never exposes device usernames as application subscriber identifiers.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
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

_ROUTEROS_PROPERTIES = ".id,name,service,address,uptime,session-id"
_UPTIME_PART = re.compile(r"(?P<value>\d+)(?P<unit>w|d|h|m|s)")
_UPTIME_UNITS = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}


class RouterOSTransport(Protocol):
    async def get(
        self,
        url: str,
        *,
        authorization: str,
        ssl_context: ssl.SSLContext,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> tuple[int, bytes]: ...


class UrllibRouterOSTransport:
    """Small stdlib HTTPS transport with a hard response-size ceiling."""

    async def get(
        self,
        url: str,
        *,
        authorization: str,
        ssl_context: ssl.SSLContext,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> tuple[int, bytes]:
        def request() -> tuple[int, bytes]:
            req = urllib.request.Request(
                url,
                headers={"Authorization": authorization, "Accept": "application/json"},
                method="GET",
            )
            try:
                with urllib.request.urlopen(
                    req, timeout=timeout_seconds, context=ssl_context
                ) as response:
                    return response.status, response.read(max_response_bytes + 1)
            except urllib.error.HTTPError as exc:
                return exc.code, b""

        return await asyncio.to_thread(request)


@dataclass(frozen=True, slots=True)
class _SessionSnapshot:
    tenant_id: str
    items: tuple[DeviceSession, ...]
    observed_at: datetime
    expires_at: float


@dataclass(slots=True)
class MikroTikRouterOSAdapter:
    """Tenant-bound, read-only active PPP session inventory adapter.

    subscriber_id_resolver must perform an exact tenant-scoped lookup and return
    an opaque application subscriber ID. It must not return the raw RouterOS name.
    """

    base_url: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    tenant_id: str
    nas_id: str
    subscriber_id_resolver: Callable[[str], str | None] = field(repr=False)
    ca_bundle: str | None = None
    timeout_seconds: float = 5.0
    max_response_bytes: int = 4 * 1024 * 1024
    max_sessions: int = 10_000
    snapshot_ttl_seconds: float = 60.0
    transport: RouterOSTransport = field(default_factory=UrllibRouterOSTransport, repr=False)
    _snapshots: OrderedDict[str, _SessionSnapshot] = field(
        default_factory=OrderedDict, init=False, repr=False
    )

    def __post_init__(self) -> None:
        parsed = urllib.parse.urlsplit(self.base_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or not parsed.path.rstrip("/").endswith("/rest")
        ):
            raise ValueError("base_url must be an HTTPS RouterOS REST URL ending in /rest")
        if not self.username or not self.password:
            raise ValueError("RouterOS credentials must not be empty")
        if not self.tenant_id.strip() or not self.nas_id.strip():
            raise ValueError("tenant_id and nas_id must not be empty")
        if not 0.1 <= self.timeout_seconds <= 30:
            raise ValueError("timeout_seconds must be between 0.1 and 30")
        if not 1024 <= self.max_response_bytes <= 32 * 1024 * 1024:
            raise ValueError("max_response_bytes must be between 1 KiB and 32 MiB")
        if not 1 <= self.max_sessions <= 50_000:
            raise ValueError("max_sessions must be between 1 and 50000")
        if not 1 <= self.snapshot_ttl_seconds <= 300:
            raise ValueError("snapshot_ttl_seconds must be between 1 and 300")

    @property
    def metadata(self) -> AdapterMetadata:
        return AdapterMetadata(
            adapter_id="mikrotik.routeros.rest",
            vendor="MikroTik",
            product_families=("RouterOS BNG/NAS",),
            family=AdapterFamily.BNG,
            adapter_version="0.1.0",
            supported_firmware=("RouterOS 7.1beta4+",),
        )

    @property
    def capabilities(self) -> frozenset[Capability]:
        return frozenset({Capability.DEVICE_HEALTH_READ, Capability.SESSION_LIST})

    async def health(self) -> AdapterHealth:
        # Health uses the same least-privilege session inventory request. It does
        # not request system secrets or broader device configuration.
        try:
            await self._fetch_active_sessions()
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
            sessions = snapshot.items
            observed_at = snapshot.observed_at
            offset = self._cursor_offset(query.cursor)
        else:
            observed_at = datetime.now(UTC)
            sessions = await self._fetch_active_sessions(observed_at=observed_at)
            if query.subscriber_id is not None:
                sessions = tuple(
                    item for item in sessions if item.subscriber_id == query.subscriber_id
                )
            offset = 0

        page_items = sessions[offset : offset + query.page_size]
        next_offset = offset + len(page_items)
        next_cursor = None
        if next_offset < len(sessions):
            next_cursor = self._store_snapshot(
                sessions=sessions,
                tenant_id=context.tenant_id,
                observed_at=observed_at,
                offset=next_offset,
            )
        return SessionPage(
            items=page_items,
            observed_at=observed_at,
            next_cursor=next_cursor,
        )

    async def _fetch_active_sessions(
        self, *, observed_at: datetime | None = None
    ) -> tuple[DeviceSession, ...]:
        context = ssl.create_default_context(cafile=self.ca_bundle)
        credentials = base64.b64encode(
            f"{self.username}:{self.password}".encode("utf-8")
        ).decode("ascii")
        query = urllib.parse.urlencode({".proplist": _ROUTEROS_PROPERTIES})
        url = f"{self.base_url.rstrip('/')}/ppp/active?{query}"
        try:
            status, body = await self.transport.get(
                url,
                authorization=f"Basic {credentials}",
                ssl_context=context,
                timeout_seconds=self.timeout_seconds,
                max_response_bytes=self.max_response_bytes,
            )
        except (TimeoutError, asyncio.TimeoutError):
            raise AdapterError(
                AdapterErrorCode.TIMEOUT, "RouterOS request timed out", retryable=True
            ) from None
        except ssl.SSLCertVerificationError:
            raise AdapterError(
                AdapterErrorCode.UNAVAILABLE, "RouterOS TLS certificate validation failed"
            ) from None
        except (ssl.SSLError, OSError, urllib.error.URLError):
            raise AdapterError(
                AdapterErrorCode.UNAVAILABLE, "RouterOS endpoint is unavailable", retryable=True
            ) from None
        except Exception:
            raise AdapterError(
                AdapterErrorCode.UNAVAILABLE, "RouterOS transport failed", retryable=True
            ) from None

        if status == 401:
            raise AdapterError(
                AdapterErrorCode.AUTHENTICATION_FAILED,
                "RouterOS rejected the configured read-only credentials",
            )
        if status == 403:
            raise AdapterError(
                AdapterErrorCode.PERMISSION_DENIED,
                "RouterOS read permission is not available",
            )
        if status == 429:
            raise AdapterError(
                AdapterErrorCode.RATE_LIMITED, "RouterOS rate limit was reached", retryable=True
            )
        if status >= 500:
            raise AdapterError(
                AdapterErrorCode.UNAVAILABLE, "RouterOS service returned an error", retryable=True
            )
        if status != 200:
            raise AdapterError(
                AdapterErrorCode.INVALID_RESPONSE, "RouterOS returned an unexpected HTTP status"
            )
        if len(body) > self.max_response_bytes:
            raise AdapterError(
                AdapterErrorCode.RATE_LIMITED,
                "RouterOS session response exceeded the configured size limit",
            )
        try:
            records = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise AdapterError(
                AdapterErrorCode.INVALID_RESPONSE, "RouterOS returned malformed JSON"
            ) from None
        if not isinstance(records, list) or len(records) > self.max_sessions:
            raise AdapterError(
                AdapterErrorCode.RATE_LIMITED,
                "RouterOS session inventory exceeded the configured record limit",
            )

        seen_session_ids: set[str] = set()
        sessions: list[DeviceSession] = []
        observed = observed_at or datetime.now(UTC)
        for record in records:
            if not isinstance(record, dict) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in record.items()
            ):
                raise AdapterError(
                    AdapterErrorCode.INVALID_RESPONSE,
                    "RouterOS session record has an unexpected shape",
                )
            username = record.get("name", "")
            session_id = record.get("session-id") or record.get(".id") or ""
            if not username or not session_id:
                raise AdapterError(
                    AdapterErrorCode.INVALID_RESPONSE,
                    "RouterOS session record is missing its identity fields",
                )
            if session_id in seen_session_ids:
                raise AdapterError(
                    AdapterErrorCode.INVALID_RESPONSE,
                    "RouterOS returned duplicate active session identifiers",
                )
            seen_session_ids.add(session_id)
            try:
                subscriber_id = self.subscriber_id_resolver(username)
            except Exception:
                raise AdapterError(
                    AdapterErrorCode.UNAVAILABLE,
                    "Tenant-scoped subscriber mapping lookup failed",
                    retryable=True,
                ) from None
            if not subscriber_id or not subscriber_id.strip():
                raise AdapterError(
                    AdapterErrorCode.INVALID_RESPONSE,
                    "An active RouterOS user has no tenant-scoped subscriber mapping",
                )
            uptime = _parse_routeros_uptime(record.get("uptime", ""))
            try:
                address = ip_address(record["address"]) if record.get("address") else None
            except ValueError:
                raise AdapterError(
                    AdapterErrorCode.INVALID_RESPONSE,
                    "RouterOS returned an invalid subscriber IP address",
                ) from None
            sessions.append(
                DeviceSession(
                    session_id=session_id,
                    subscriber_id=subscriber_id,
                    nas_id=self.nas_id,
                    state=SessionState.ACTIVE,
                    # RouterOS exposes elapsed uptime, not an authoritative start
                    # timestamp. This is an estimate at the inventory observation.
                    started_at=observed - uptime,
                    framed_ip_address=address,
                )
            )
        return tuple(sessions)

    def _store_snapshot(
        self,
        *,
        sessions: tuple[DeviceSession, ...],
        tenant_id: str,
        observed_at: datetime,
        offset: int,
    ) -> str:
        self._expire_snapshots()
        token = base64.urlsafe_b64encode(
            __import__("secrets").token_bytes(32)
        ).decode("ascii").rstrip("=")
        self._snapshots[token] = _SessionSnapshot(
            tenant_id=tenant_id,
            items=sessions,
            observed_at=observed_at,
            expires_at=time.monotonic() + self.snapshot_ttl_seconds,
        )
        self._snapshots.move_to_end(token)
        while len(self._snapshots) > 16:
            self._snapshots.popitem(last=False)
        # Offset is kept in a second token component and is validated separately.
        return f"{token}.{offset}"

    def _take_snapshot(self, cursor: str, tenant_id: str) -> _SessionSnapshot:
        self._expire_snapshots()
        token, offset = self._split_cursor(cursor)
        snapshot = self._snapshots.get(token)
        if snapshot is None or snapshot.tenant_id != tenant_id:
            raise AdapterError(
                AdapterErrorCode.CONFLICT,
                "RouterOS pagination cursor is expired or invalid",
            )
        self._snapshots.move_to_end(token)
        # A cursor is single-use to prevent concurrent replay and offset confusion.
        self._snapshots.pop(token, None)
        self._snapshots[token] = snapshot
        return snapshot

    @staticmethod
    def _split_cursor(cursor: str) -> tuple[str, int]:
        try:
            token, raw_offset = cursor.rsplit(".", 1)
            offset = int(raw_offset)
            if not token or offset < 1:
                raise ValueError
            return token, offset
        except (ValueError, TypeError):
            raise AdapterError(
                AdapterErrorCode.CONFLICT, "RouterOS pagination cursor is invalid"
            ) from None

    def _cursor_offset(self, cursor: str) -> int:
        return self._split_cursor(cursor)[1]

    def _expire_snapshots(self) -> None:
        now = time.monotonic()
        for token in tuple(self._snapshots):
            if self._snapshots[token].expires_at <= now:
                self._snapshots.pop(token, None)


def _parse_routeros_uptime(value: str) -> timedelta:
    if not value or not isinstance(value, str):
        raise AdapterError(
            AdapterErrorCode.INVALID_RESPONSE, "RouterOS session uptime is missing"
        )
    position = 0
    seconds = 0
    for match in _UPTIME_PART.finditer(value):
        if match.start() != position:
            raise AdapterError(
                AdapterErrorCode.INVALID_RESPONSE, "RouterOS session uptime is malformed"
            )
        seconds += int(match.group("value")) * _UPTIME_UNITS[match.group("unit")]
        position = match.end()
    if position != len(value) or position == 0:
        raise AdapterError(
            AdapterErrorCode.INVALID_RESPONSE, "RouterOS session uptime is malformed"
        )
    return timedelta(seconds=seconds)
