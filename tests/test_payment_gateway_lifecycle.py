from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from isp_radius.billing.gateways import VerifiedGatewayEvent
from isp_radius.billing.payment_gateway_lifecycle import (
    AuthenticatedGatewayNotification,
    GatewayCheckoutSession,
    GatewayLifecycleError,
    GatewayNotification,
    GatewayPaymentIntent,
    validate_reconciled_event,
)


def _intent(**overrides):
    values = {
        "intent_id": "intent-1",
        "tenant_id": "tenant-1",
        "provider": "sslcommerz",
        "account_key": "merchant-bd-01",
        "order_reference": "order-1001",
        "amount": Decimal("125.00"),
        "currency": "BDT",
        "expires_at": datetime.now(UTC) + timedelta(minutes=15),
        "environment": "sandbox",
    }
    values.update(overrides)
    return GatewayPaymentIntent(**values)


def _event(**overrides):
    values = {
        "event_id": "provider-event-1",
        "order_reference": "order-1001",
        "external_transaction_id": "provider-txn-1",
        "status": "confirmed",
        "amount": Decimal("125.00"),
        "currency": "BDT",
        "occurred_at": datetime.now(UTC),
        "payload_digest": "a" * 64,
    }
    values.update(overrides)
    return VerifiedGatewayEvent(**values)


def test_gateway_intent_accepts_server_owned_payment_facts():
    intent = _intent()
    assert intent.provider == "sslcommerz"
    assert intent.amount == Decimal("125.00")
    assert intent.environment == "sandbox"


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("amount", Decimal("0"), "positive Decimal"),
        ("amount", Decimal("NaN"), "positive Decimal"),
        ("amount", 125.0, "positive Decimal"),
        ("currency", "bdt", "currency"),
        ("environment", "https://attacker.example", "environment"),
        ("expires_at", datetime(2026, 12, 18), "timezone-aware"),
        ("order_reference", " order-1", "order reference"),
    ],
)
def test_gateway_intent_rejects_invalid_facts(field, value, message):
    with pytest.raises(ValueError, match=message):
        _intent(**{field: value})


def test_checkout_session_requires_absolute_https_redirect_without_userinfo():
    session = GatewayCheckoutSession(
        provider_session_id="session-1",
        redirect_url="https://sandbox.example/checkout/session-1",
    )
    assert session.provider_session_id == "session-1"
    for url in (
        "http://sandbox.example/checkout",
        "//sandbox.example/checkout",
        "https://user:pass@sandbox.example/checkout",
        "javascript:alert(1)",
    ):
        with pytest.raises(ValueError, match="HTTPS"):
            GatewayCheckoutSession(provider_session_id="session-1", redirect_url=url)


def test_notification_is_bounded_and_keeps_raw_body_ephemeral():
    notification = GatewayNotification(
        raw_body=b"status=VALID",
        content_type="application/x-www-form-urlencoded",
        headers={"content-type": "application/x-www-form-urlencoded"},
        query={},
    )
    assert notification.raw_body == b"status=VALID"
    with pytest.raises(ValueError, match="too large"):
        GatewayNotification(
            raw_body=b"x" * 65_537,
            content_type="application/json",
            headers={},
            query={},
        )


def test_authenticated_notification_requires_bounded_provider_facts():
    notification = AuthenticatedGatewayNotification(
        event_id="event-1",
        order_reference="order-1",
        provider_transaction_id="txn-1",
        provider_status="VALID",
        occurred_at=datetime.now(UTC),
        validation_reference="validation-1",
    )
    assert notification.validation_reference == "validation-1"
    with pytest.raises(ValueError, match="timezone-aware"):
        AuthenticatedGatewayNotification(
            event_id="event-1",
            order_reference="order-1",
            provider_transaction_id="txn-1",
            provider_status="VALID",
            occurred_at=datetime(2026, 12, 18),
        )


def test_reconciled_event_must_match_immutable_intent_exactly():
    intent = _intent()
    validate_reconciled_event(_event(), intent=intent)
    with pytest.raises(GatewayLifecycleError, match="order"):
        validate_reconciled_event(_event(order_reference="other-order"), intent=intent)
    with pytest.raises(GatewayLifecycleError, match="amount"):
        validate_reconciled_event(_event(amount=Decimal("124.99")), intent=intent)
    with pytest.raises(GatewayLifecycleError, match="currency"):
        validate_reconciled_event(_event(currency="USD"), intent=intent)
