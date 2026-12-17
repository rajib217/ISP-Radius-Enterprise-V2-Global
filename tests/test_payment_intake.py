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


def _event(**overrides):
    values = {
        "event_id": "event-1",
        "order_reference": "order-1",
        "external_transaction_id": "txn-1",
        "status": "confirmed",
        "amount": Decimal("10.00"),
        "currency": "BDT",
        "occurred_at": datetime.now(UTC),
        "payload_digest": "a" * 64,
    }
    values.update(overrides)
    return VerifiedGatewayEvent(**values)


def test_verified_gateway_event_accepts_canonical_values():
    event = _event()
    assert event.status == "confirmed"
    assert event.currency == "BDT"


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("event_id", "", "event ID"),
        ("event_id", " event-1", "event ID"),
        ("order_reference", "order-1 ", "order reference"),
        ("external_transaction_id", "x" * 161, "transaction ID"),
        ("status", [], "status"),
        ("status", "success", "status"),
        ("amount", Decimal(0), "positive Decimal"),
        ("amount", Decimal("NaN"), "positive Decimal"),
        ("amount", 10.0, "positive Decimal"),
        ("currency", "bdt", "currency"),
        ("currency", "BD", "currency"),
        ("occurred_at", "2026-12-05T10:00:00Z", "timezone-aware"),
        ("occurred_at", datetime(2026, 12, 5), "timezone-aware"),
        ("payload_digest", "not-a-digest", "SHA-256"),
    ],
)
def test_verified_gateway_event_rejects_noncanonical_values(field, value, message):
    with pytest.raises((TypeError, ValueError), match=message):
        _event(**{field: value})


def test_verified_gateway_event_rejects_oversized_identifiers():
    with pytest.raises(ValueError, match="event ID"):
        _event(event_id="e" * 129)
    with pytest.raises(ValueError, match="order reference"):
        _event(order_reference="o" * 129)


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
    assert registry.resolve([]) is None
    with pytest.raises(ValueError, match="already registered"):
        registry.register(provider="testgateway", tenant_id=tenant_id, verifier=verifier)
    with pytest.raises(ValueError, match="lowercase provider slug"):
        registry.register(provider="TestGateway", tenant_id=tenant_id, verifier=verifier)


def test_gateway_registry_rejects_verifiers_without_contract():
    registry = PaymentGatewayRegistry()
    with pytest.raises(TypeError, match="verify_and_parse"):
        registry.register(
            provider="testgateway",
            tenant_id="00000000-0000-4000-8000-000000000001",
            verifier=object(),
        )


def test_gateway_factory_registry_is_server_owned_and_tenant_credential_aware():
    from isp_radius.billing.gateways import PaymentGatewayAdapterFactoryRegistry

    class _Factory:
        def create_verifier(
            self, *, credentials, tenant_id, provider, account_key, credential_version
        ):
            assert credentials == {"merchant_id": "merchant-a"}
            assert tenant_id == "00000000-0000-4000-8000-000000000001"
            assert provider == "testgateway"
            assert account_key == "tenant-a-merchant"
            assert credential_version == 3
            return _AcceptingVerifier()

    registry = PaymentGatewayAdapterFactoryRegistry()
    registry.register(provider="testgateway", factory=_Factory())
    verifier = registry.create_verifier(
        provider="testgateway",
        credentials={"merchant_id": "merchant-a"},
        tenant_id="00000000-0000-4000-8000-000000000001",
        account_key="tenant-a-merchant",
        credential_version=3,
    )
    assert isinstance(verifier, _AcceptingVerifier)
    assert registry.create_verifier(
        provider="unconfigured",
        credentials={},
        tenant_id="00000000-0000-4000-8000-000000000001",
        account_key="tenant-a-merchant",
        credential_version=3,
    ) is None
    with pytest.raises(ValueError, match="already registered"):
        registry.register(provider="testgateway", factory=_Factory())
    with pytest.raises(TypeError, match="must implement create_verifier"):
        registry.register(provider="badfactory", factory=object())


def test_gateway_credential_management_permission_is_limited_to_billing_and_owner():
    from isp_radius.security.operator_auth import permissions_for_role

    assert "billing:gateway:manage" in permissions_for_role("billing")
    assert "*" in permissions_for_role("owner")
    assert "billing:gateway:manage" not in permissions_for_role("viewer")
    assert "billing:gateway:manage" not in permissions_for_role("support")
