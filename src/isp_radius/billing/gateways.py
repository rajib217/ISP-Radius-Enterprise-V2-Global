"""Provider-neutral payment gateway verification contracts.

Concrete provider adapters must verify signatures, signed timestamps, replay windows
and provider-specific payloads before returning a canonical event. Raw webhook bodies
are never persisted.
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
        for field_name, value, maximum in (
            ("provider event ID", self.event_id, 128),
            ("provider order reference", self.order_reference, 128),
            ("provider transaction ID", self.external_transaction_id, 160),
        ):
            if (
                not isinstance(value, str)
                or not value
                or value != value.strip()
                or len(value) > maximum
            ):
                raise ValueError(f"{field_name} is invalid")

        if not isinstance(self.status, str) or self.status not in {
            "pending", "confirmed", "failed", "cancelled"
        }:
            raise ValueError("provider event status is invalid")
        if (
            not isinstance(self.amount, Decimal)
            or not self.amount.is_finite()
            or self.amount <= 0
        ):
            raise ValueError("provider event amount must be a positive Decimal")
        if not isinstance(self.currency, str) or not re.fullmatch(
            r"[A-Z]{3}", self.currency
        ):
            raise ValueError("provider event currency must be three uppercase letters")
        if (
            not isinstance(self.occurred_at, datetime)
            or self.occurred_at.tzinfo is None
            or self.occurred_at.utcoffset() is None
        ):
            raise ValueError("provider event timestamp must be timezone-aware")
        if not isinstance(self.payload_digest, str) or not re.fullmatch(
            r"[0-9a-f]{64}", self.payload_digest
        ):
            raise ValueError("provider payload digest must be a SHA-256 hex digest")


class PaymentGatewayVerifier(Protocol):
    """Provider-specific authenticity adapter.

    Implementations must authenticate the exact raw bytes, authenticate the
    timestamp as part of the provider's documented signing scheme, enforce a
    bounded replay window, reject malformed/duplicate JSON keys where relevant,
    and return only a canonical VerifiedGatewayEvent.
    """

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
            raise TypeError("gateway verifier must implement verify_and_parse")
        if provider in self._bindings:
            raise ValueError("payment gateway provider is already registered")
        self._bindings[provider] = PaymentGatewayBinding(tenant, verifier)

    def resolve(self, provider: str) -> PaymentGatewayBinding | None:
        if not isinstance(provider, str):
            return None
        return self._bindings.get(provider)


payment_gateway_registry = PaymentGatewayRegistry()


class PaymentGatewayVerifierFactory(Protocol):
    """Server-owned adapter factory for one provider's tenant-specific credentials."""

    def create_verifier(
        self,
        *,
        credentials: dict[str, str],
        tenant_id: str,
        provider: str,
        account_key: str,
        credential_version: int,
    ) -> PaymentGatewayVerifier: ...


class PaymentGatewayAdapterFactoryRegistry:
    """Provider code registry; tenants can supply credentials, never executable adapters."""

    def __init__(self) -> None:
        self._factories: dict[str, PaymentGatewayVerifierFactory] = {}

    def register(self, *, provider: str, factory: PaymentGatewayVerifierFactory) -> None:
        if not isinstance(provider, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9._-]{1,63}", provider
        ):
            raise ValueError("provider key must be a lowercase provider slug")
        if not callable(getattr(factory, "create_verifier", None)):
            raise TypeError("gateway factory must implement create_verifier")
        if provider in self._factories:
            raise ValueError("payment gateway factory is already registered")
        self._factories[provider] = factory

    def has_factory(self, provider: str) -> bool:
        """Return whether server code registered a verifier factory for this provider."""
        return isinstance(provider, str) and provider in self._factories

    def create_verifier(
        self,
        *,
        provider: str,
        credentials: dict[str, str],
        tenant_id: str,
        account_key: str,
        credential_version: int,
    ) -> PaymentGatewayVerifier | None:
        factory = self._factories.get(provider)
        if factory is None:
            return None
        verifier = factory.create_verifier(
            credentials=credentials,
            tenant_id=tenant_id,
            provider=provider,
            account_key=account_key,
            credential_version=credential_version,
        )
        if not callable(getattr(verifier, "verify_and_parse", None)):
            raise TypeError("gateway factory returned an invalid verifier")
        return verifier


payment_gateway_adapter_factories = PaymentGatewayAdapterFactoryRegistry()
