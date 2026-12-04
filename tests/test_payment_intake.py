from datetime import UTC, datetime
from decimal import Decimal

import pytest

from isp_radius.billing.gateways import (
    PaymentGatewayRegistry,
    PaymentVerificationError,
    VerifiedGatewayEvent,
)


class _AcceptingVerifier:
    def verify_and_parse(self, *, raw_body: bytes, signature: str, timestamp: str):
        raise PaymentVerificationError("test verifier only")


def test_verified_gateway_event_requires_timezone_and_digest():
    with pytest.raises(ValueError, match="timezone-aware"):
        VerifiedGatewayEvent(
            event_id="event-1",
            order_reference="order-1",
            external_transaction_id="txn-1",
            status="confirmed",
            amount=Decimal("10.00"),
            currency="BDT",
            occurred_at=datetime(2026, 12, 5),
            payload_digest="a" * 64,
        )
    with pytest.raises(ValueError, match="SHA-256"):
        VerifiedGatewayEvent(
            event_id="event-1",
            order_reference="order-1",
            external_transaction_id="txn-1",
            status="confirmed",
            amount=Decimal("10.00"),
            currency="BDT",
            occurred_at=datetime.now(UTC),
            payload_digest="not-a-digest",
        )


def test_gateway_registry_binds_provider_to_server_owned_tenant():
    registry = PaymentGatewayRegistry()
    tenant_id = "00000000-0000-4000-8000-000000000001"
    verifier = _AcceptingVerifier()
    registry.register(provider="testgateway", tenant_id=tenant_id, verifier=verifier)
    binding = registry.resolve("testgateway")
    assert binding is not None
    assert binding.tenant_id == tenant_id
    assert binding.verifier is verifier
    assert registry.resolve("unconfigured") is None
    with pytest.raises(ValueError, match="already registered"):
        registry.register(provider="testgateway", tenant_id=tenant_id, verifier=verifier)
    with pytest.raises(ValueError, match="lowercase provider slug"):
        registry.register(provider="TestGateway", tenant_id=tenant_id, verifier=verifier)


def test_verified_gateway_event_rejects_invalid_status_and_amount():
    with pytest.raises(ValueError, match="status"):
        VerifiedGatewayEvent(
            event_id="event-1",
            order_reference="order-1",
            external_transaction_id="txn-1",
            status="success",
            amount=Decimal("10"),
            currency="BDT",
            occurred_at=datetime.now(UTC),
            payload_digest="a" * 64,
        )
    with pytest.raises(ValueError, match="positive Decimal"):
        VerifiedGatewayEvent(
            event_id="event-1",
            order_reference="order-1",
            external_transaction_id="txn-1",
            status="confirmed",
            amount=Decimal("0"),
            currency="BDT",
            occurred_at=datetime.now(UTC),
            payload_digest="a" * 64,
        )
