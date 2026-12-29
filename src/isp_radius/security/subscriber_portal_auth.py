"""Cryptographic primitives for the isolated subscriber browser portal."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

_TOKEN_TTL = timedelta(hours=12)
_IDLE_TTL = timedelta(minutes=30)
_CHALLENGE_TTL = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class SubscriberPortalTokens:
    session_token: str
    csrf_token: str
    session_hash: str
    csrf_hash: str
    expires_at: datetime


def _digest(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError("token must contain 1 to 512 characters")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_subscriber_portal_token(token: str) -> str:
    return _digest(token)


def issue_subscriber_portal_tokens(
    *, now: datetime | None = None,
) -> SubscriberPortalTokens:
    issued_at = now or datetime.now(UTC)
    if issued_at.tzinfo is None:
        raise ValueError("subscriber portal token time must be timezone-aware")
    session = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    return SubscriberPortalTokens(
        session_token=session,
        csrf_token=csrf,
        session_hash=_digest(session),
        csrf_hash=_digest(csrf),
        expires_at=issued_at + _TOKEN_TTL,
    )


def generate_subscriber_portal_code() -> str:
    return f"{secrets.randbelow(100_000_000):08d}"


def hash_subscriber_portal_code(
    code: object, *, pepper: bytes, tenant_id: str, subscriber_id: str,
    identity_id: str, challenge_id: str, contact_version: int,
) -> str:
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{8}", code):
        raise ValueError("subscriber portal code must contain eight digits")
    if not isinstance(pepper, bytes) or len(pepper) < 32:
        raise ValueError("subscriber portal pepper must contain at least 32 bytes")
    tenant, subscriber = str(UUID(tenant_id)), str(UUID(subscriber_id))
    identity, challenge = str(UUID(identity_id)), str(UUID(challenge_id))
    if isinstance(contact_version, bool) or not isinstance(contact_version, int) or contact_version < 1:
        raise ValueError("subscriber contact version is invalid")
    message = (
        f"isp-radius:subscriber-portal-login:v1:{tenant}:{subscriber}:"
        f"{identity}:{challenge}:{contact_version}:{code}"
    ).encode("ascii")
    return hmac.new(pepper, message, hashlib.sha256).hexdigest()


def verify_subscriber_portal_code(
    code: object, *, expected_digest: str, pepper: bytes, tenant_id: str,
    subscriber_id: str, identity_id: str, challenge_id: str, contact_version: int,
) -> bool:
    try:
        supplied = hash_subscriber_portal_code(
            code, pepper=pepper, tenant_id=tenant_id, subscriber_id=subscriber_id,
            identity_id=identity_id, challenge_id=challenge_id,
            contact_version=contact_version,
        )
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(supplied, expected_digest)


def subscriber_portal_csrf_matches(
    *, supplied_header: str | None, csrf_cookie: str | None, stored_hash: str,
) -> bool:
    if (
        not isinstance(supplied_header, str)
        or not isinstance(csrf_cookie, str)
        or not isinstance(stored_hash, str)
        or not supplied_header
        or not csrf_cookie
        or len(supplied_header) > 512
        or len(csrf_cookie) > 512
        or not supplied_header.isascii()
        or not csrf_cookie.isascii()
        or not stored_hash.isascii()
    ):
        return False
    try:
        return (
            hmac.compare_digest(supplied_header, csrf_cookie)
            and hmac.compare_digest(_digest(supplied_header), stored_hash)
        )
    except (TypeError, ValueError):
        return False


def subscriber_portal_idle_cutoff(*, now: datetime | None = None) -> datetime:
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("subscriber portal time must be timezone-aware")
    return current - _IDLE_TTL


def subscriber_portal_challenge_expiry(*, now: datetime | None = None) -> datetime:
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("subscriber portal time must be timezone-aware")
    return current + _CHALLENGE_TTL
