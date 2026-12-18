"""Lifecycle-oriented payment gateway contracts.

Checkout, notification authentication and settlement reconciliation are separate
operations. Provider adapters never post ledger entries; only a reconciled
VerifiedGatewayEvent may cross the existing payment processor boundary.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol
from urllib.parse import urlsplit

from isp_radius.billing.gateways import VerifiedGatewayEvent


class GatewayLifecycleError(ValueError):
    """A provider lifecycle operation failed validation or reconciliation."""


def _identifier(value: object, field: str, maximum: int = 160) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > maximum
    ):
        raise ValueError(f"{field} is invalid")
    return value


def _aware(value: object, field: str) -> datetime:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError(f"{field} must be timezone-aware")
    return value


@dataclass(frozen=True, slots=True)
class GatewayPaymentIntent:
    """Immutable server-owned intent facts supplied to a provider adapter."""

    intent_id: str
    tenant_id: str
    provider: str
    account_key: str
    order_reference: str
    amount: Decimal
    currency: str
    expires_at: datetime
    environment: str

    def __post_init__(self) -> None:
        _identifier(self.intent_id, "intent ID", 64)
        _identifier(self.tenant_id, "tenant ID", 64)
        _identifier(self.provider, "provider", 64)
        _identifier(self.account_key, "gateway account key", 64)
        _identifier(self.order_reference, "order reference", 128)
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount <= 0:
            raise ValueError("intent amount must be a finite positive Decimal")
        if not isinstance(self.currency, str) or not re.fullmatch(r"[A-Z]{3}", self.currency):
            raise ValueError("intent currency must be three uppercase letters")
        _aware(self.expires_at, "intent expiry")
        if self.environment not in {"sandbox", "live"}:
            raise ValueError("gateway environment must be sandbox or live")


@dataclass(frozen=True, slots=True)
class GatewayCheckoutSession:
    """Safe checkout details returned to the API caller; never contains credentials."""

    provider_session_id: str
    redirect_url: str
    expires_at: datetime | None = None

    def __post_init__(self) -> None:
        _identifier(self.provider_session_id, "provider session ID", 200)
        parsed = urlsplit(self.redirect_url) if isinstance(self.redirect_url, str) else None
        if (
            parsed is None
            or parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("provider checkout URL must be an absolute HTTPS URL")
        if self.expires_at is not None:
            _aware(self.expires_at, "checkout session expiry")


@dataclass(frozen=True, slots=True)
class GatewayNotification:
    """Ephemeral provider callback input. Raw bytes must never be persisted or logged."""

    raw_body: bytes
    content_type: str
    headers: Mapping[str, str]
    query: Mapping[str, str]

    def __post_init__(self) -> None:
        if not isinstance(self.raw_body, bytes) or len(self.raw_body) > 65_536:
            raise ValueError("gateway notification body is invalid or too large")
        if not isinstance(self.content_type, str) or len(self.content_type) > 128:
            raise ValueError("gateway notification content type is invalid")
        if len(self.headers) > 64 or len(self.query) > 64:
            raise ValueError("gateway notification metadata is too large")


@dataclass(frozen=True, slots=True)
class AuthenticatedGatewayNotification:
    """Provider-authenticated notification facts, not yet settlement evidence."""

    event_id: str
    order_reference: str
    provider_transaction_id: str
    provider_status: str
    occurred_at: datetime
    validation_reference: str | None = None

    def __post_init__(self) -> None:
        _identifier(self.event_id, "provider event ID", 128)
        _identifier(self.order_reference, "provider order reference", 128)
        _identifier(self.provider_transaction_id, "provider transaction ID", 160)
        _identifier(self.provider_status, "provider status", 64)
        _aware(self.occurred_at, "provider event timestamp")
        if self.validation_reference is not None:
            _identifier(self.validation_reference, "provider validation reference", 200)


class PaymentGatewayLifecycleAdapter(Protocol):
    """Complete provider integration contract, implemented only by server code."""

    def create_checkout(
        self, *, credentials: Mapping[str, str], intent: GatewayPaymentIntent
    ) -> GatewayCheckoutSession: ...

    def authenticate_notification(
        self, *, credentials: Mapping[str, str], notification: GatewayNotification
    ) -> AuthenticatedGatewayNotification: ...

    def reconcile_settlement(
        self,
        *,
        credentials: Mapping[str, str],
        notification: AuthenticatedGatewayNotification,
        intent: GatewayPaymentIntent,
    ) -> VerifiedGatewayEvent | None:
        """Return None while pending/unknown; return an event only after provider confirmation."""
        ...


class PaymentGatewayLifecycleAdapterFactory(Protocol):
    """Server-owned factory; tenants provide data credentials, never executable code."""

    def create_adapter(
        self,
        *,
        credentials: Mapping[str, str],
        tenant_id: str,
        provider: str,
        account_key: str,
        credential_version: int,
        environment: str,
    ) -> PaymentGatewayLifecycleAdapter: ...


def validate_reconciled_event(
    event: VerifiedGatewayEvent, *, intent: GatewayPaymentIntent
) -> None:
    """Fail closed if provider reconciliation does not match the immutable intent."""
    if not isinstance(event, VerifiedGatewayEvent):
        raise GatewayLifecycleError("adapter did not return a canonical verified event")
    if event.order_reference != intent.order_reference:
        raise GatewayLifecycleError("provider order does not match payment intent")
    if event.amount != intent.amount:
        raise GatewayLifecycleError("provider amount does not match payment intent")
    if event.currency != intent.currency:
        raise GatewayLifecycleError("provider currency does not match payment intent")
    if event.status not in {"pending", "confirmed", "failed", "cancelled"}:
        raise GatewayLifecycleError("provider status is not canonical")
