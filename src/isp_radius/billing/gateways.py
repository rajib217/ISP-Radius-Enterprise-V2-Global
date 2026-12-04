"""Provider-neutral payment gateway verification contracts.

Concrete provider adapters must verify their own signature and timestamp format
before returning a canonical event. Raw webhook bodies are never persisted.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID


class PaymentVerificationError(ValueError):
    """A gateway callback failed provider-specific authenticity validation."""


@dataclass(frozen=True, slots=True)
class VerifiedGatewayEvent:
    event_id: str
    order_reference: str
    external_transaction_id: str
    status: str
    amount: Decimal
    currency: str
    occurred_at: datetime
    payload_digest: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.event_id, str)
            or not 1 <= len(self.event_id.strip()) <= 128
        ):
            raise ValueError("provider event ID is invalid")
        if (
            not isinstance(self.order_reference, str)
            or not 1 <= len(self.order_reference.strip()) <= 128
        ):
            raise ValueError("provider order reference is invalid")
        if (
            not isinstance(self.external_transaction_id, str)
            or not 1 <= len(self.external_transaction_id.strip()) <= 160
        ):
            raise ValueError("provider transaction ID is invalid")
        if self.status not in {"pending", "confirmed", "failed", "cancelled"}:
            raise ValueError("provider event status is invalid")
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount <= 0:
            raise ValueError("provider event amount must be a positive Decimal")
        if not isinstance(self.currency, str) or not re.fullmatch(r"[A-Z]{3}", self.currency):
            raise ValueError("provider event currency must be three uppercase letters")
        if self.occurred_at.tzinfo is None or self.occurred_at.utcoffset() is None:
            raise ValueError("provider event timestamp must be timezone-aware")
        if not isinstance(self.payload_digest, str) or not re.fullmatch(
            r"[0-9a-f]{64}", self.payload_digest
        ):
            raise ValueError("provider payload digest must be a SHA-256 hex digest")


class PaymentGatewayVerifier(Protocol):
    def verify_and_parse(
        self, *, raw_body: bytes, signature: str, timestamp: str
    ) -> VerifiedGatewayEvent: ...


@dataclass(frozen=True, slots=True)
class PaymentGatewayBinding:
    tenant_id: str
    verifier: PaymentGatewayVerifier


class PaymentGatewayRegistry:
    """Server-owned provider-to-tenant verifier bindings; never populated from webhook data."""

    def __init__(self) -> None:
        self._bindings: dict[str, PaymentGatewayBinding] = {}

    def register(
        self, *, provider: str, tenant_id: str, verifier: PaymentGatewayVerifier
    ) -> None:
        if not isinstance(provider, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9._-]{1,63}", provider
        ):
            raise ValueError("provider key must be a lowercase provider slug")
        tenant = str(UUID(tenant_id))
        if not callable(getattr(verifier, "verify_and_parse", None)):
            raise ValueError("gateway verifier must implement verify_and_parse")
        if provider in self._bindings:
            raise ValueError("payment gateway provider is already registered")
        self._bindings[provider] = PaymentGatewayBinding(tenant, verifier)

    def resolve(self, provider: str) -> PaymentGatewayBinding | None:
        return self._bindings.get(provider)


payment_gateway_registry = PaymentGatewayRegistry()
