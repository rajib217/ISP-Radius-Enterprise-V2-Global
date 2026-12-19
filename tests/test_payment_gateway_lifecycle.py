from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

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
from isp_radius.billing.payments import (
    process_verified_gateway_event,
    record_gateway_risk_review,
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
        ("amount", Decimal(0), "positive Decimal"),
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



class _Cursor:
    def __init__(self, *, row=None, rows=()):
        self.row = row
        self.rows = list(rows)

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class _RiskReleaseConnection:
    def __init__(self, *, intent, review):
        self.intent = intent
        self.review = review
        self.calls = []

    def execute(self, query, params=None):
        self.calls.append((query, params))
        if "FROM payment_gateway_accounts" in query:
            return _Cursor(row=(1,))
        if "SELECT payload_digest, outcome, payment_intent_id, payment_id" in query:
            return _Cursor(row=None)
        if "FROM payment_intents" in query and "FOR UPDATE" in query:
            return _Cursor(row=self.intent)
        if "FROM payment_gateway_risk_reviews" in query and "FOR UPDATE" in query:
            return _Cursor(rows=[self.review])
        if "SELECT id, payment_intent_id FROM payments" in query:
            return _Cursor(row=None)
        if "UPDATE payment_gateway_risk_reviews" in query:
            return _Cursor(row=(self.review[0],))
        return _Cursor()


def _risk_release_facts():
    tenant_id = str(uuid4())
    intent_id = str(uuid4())
    review_id = str(uuid4())
    now = datetime.now(UTC)
    created_at = now - timedelta(minutes=2)
    expires_at = now + timedelta(minutes=10)
    occurred_at = now - timedelta(minutes=1)
    digest = "b" * 64
    intent = (
        intent_id, str(uuid4()), Decimal("125.00"), "BDT", "pending",
        expires_at, created_at, None,
    )
    review = (
        review_id, "sslcommerz", "merchant-a", "order-1", "validation-1",
        "transaction-1", Decimal("125.00"), "BDT", occurred_at,
        digest, "cleared", None, None,
    )
    event = VerifiedGatewayEvent(
        event_id=f"risk-review:{review_id}",
        order_reference="order-1",
        external_transaction_id="transaction-1",
        status="confirmed",
        amount=Decimal("125.00"),
        currency="BDT",
        occurred_at=occurred_at,
        payload_digest=digest,
    )
    return tenant_id, intent_id, review_id, intent, review, event


def test_ordinary_webhook_cannot_bypass_an_existing_risk_review(monkeypatch):
    tenant_id, _intent_id, _review_id, intent, review, event = _risk_release_facts()
    connection = _RiskReleaseConnection(intent=intent, review=review)
    posted = []
    monkeypatch.setattr(
        "isp_radius.billing.payments._post_confirmed_payment",
        lambda *_args, **_kwargs: posted.append(True),
    )

    result = process_verified_gateway_event(
        connection,
        tenant_id=tenant_id,
        provider="sslcommerz",
        gateway_account_key="merchant-a",
        event=event,
    )

    assert result["outcome"] == "rejected"
    assert "risk-review release" in result["reason"]
    assert posted == []
    assert any(
        "INSERT INTO payment_gateway_events" in query and params[7] == "rejected"
        for query, params in connection.calls
        if "INSERT INTO payment_gateway_events" in query
    )


def test_cleared_review_release_posts_only_matching_evidence_and_marks_release(monkeypatch):
    tenant_id, _intent_id, review_id, intent, review, event = _risk_release_facts()
    connection = _RiskReleaseConnection(intent=intent, review=review)
    payment = {"id": str(uuid4()), "payment_number": "PAY-2026-000001"}
    posted = []
    monkeypatch.setattr(
        "isp_radius.billing.payments._post_confirmed_payment",
        lambda *_args, **_kwargs: posted.append(True) or payment,
    )

    result = process_verified_gateway_event(
        connection,
        tenant_id=tenant_id,
        provider="sslcommerz",
        gateway_account_key="merchant-a",
        event=event,
        risk_review_id=review_id,
    )

    assert result["outcome"] == "confirmed"
    assert result["payment"] == payment
    assert posted == [True]
    release_update = next(
        (query, params) for query, params in connection.calls
        if "UPDATE payment_gateway_risk_reviews" in query
    )
    assert str(release_update[1][2]) == tenant_id
    assert str(release_update[1][3]) == review_id


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("payload_digest", "c" * 64),
        ("external_transaction_id", "different-transaction"),
    ],
)
def test_risk_release_rejects_evidence_that_differs_from_review(monkeypatch, field, value):
    tenant_id, _intent_id, review_id, intent, review, event = _risk_release_facts()
    review_values = list(review)
    index = {"external_transaction_id": 5, "payload_digest": 9}[field]
    review_values[index] = value
    connection = _RiskReleaseConnection(intent=intent, review=tuple(review_values))
    posted = []
    monkeypatch.setattr(
        "isp_radius.billing.payments._post_confirmed_payment",
        lambda *_args, **_kwargs: posted.append(True),
    )

    with pytest.raises(ValueError, match="immutable risk review evidence"):
        process_verified_gateway_event(
            connection,
            tenant_id=tenant_id,
            provider="sslcommerz",
            gateway_account_key="merchant-a",
            event=event,
            risk_review_id=review_id,
        )
    assert posted == []



class _RiskReviewInsertConnection:
    def __init__(self, *, intent, existing=None):
        self.intent = intent
        self.existing = existing
        self.calls = []

    def execute(self, query, params=None):
        self.calls.append((query, params))
        if "SELECT id, payload_digest, status, released_at, released_payment_id" in query:
            return _Cursor(row=self.existing)
        if "FROM payment_intents" in query and "FOR UPDATE" in query:
            return _Cursor(row=self.intent)
        if "FROM payments" in query:
            return _Cursor(row=None)
        return _Cursor()


def test_risk_level_one_validation_is_persisted_without_payment_posting():
    tenant_id = str(uuid4())
    intent_id = str(uuid4())
    now = datetime.now(UTC)
    occurred_at = now - timedelta(minutes=1)
    intent = (
        intent_id, Decimal("125.00"), "BDT", "pending",
        now - timedelta(minutes=3), now + timedelta(minutes=10),
    )
    connection = _RiskReviewInsertConnection(intent=intent)
    result = record_gateway_risk_review(
        connection,
        tenant_id=tenant_id,
        provider="sslcommerz",
        gateway_account_key="merchant-a",
        provider_order_reference="order-1",
        provider_validation_id="validation-1",
        external_transaction_id="bank-transaction-1",
        amount=Decimal("125.00"),
        currency="BDT",
        occurred_at=occurred_at,
        payload_digest="d" * 64,
    )

    insert_query, insert_params = next(
        (query, params) for query, params in connection.calls
        if "INSERT INTO payment_gateway_risk_reviews" in query
    )
    assert result["status"] == "pending"
    assert result["duplicate"] is False
    assert str(insert_params[1]) == tenant_id
    assert str(insert_params[4]) == intent_id
    assert insert_params[11] == "d" * 64
    assert "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, 'pending')" in insert_query
    assert not any("INSERT INTO payments" in query for query, _ in connection.calls)


def test_duplicate_risk_validation_returns_existing_review_without_reinserting():
    tenant_id = str(uuid4())
    review_id = str(uuid4())
    connection = _RiskReviewInsertConnection(
        intent=None,
        existing=(review_id, "d" * 64, "approval_pending", None, None),
    )
    result = record_gateway_risk_review(
        connection,
        tenant_id=tenant_id,
        provider="sslcommerz",
        gateway_account_key="merchant-a",
        provider_order_reference="order-1",
        provider_validation_id="validation-1",
        external_transaction_id="bank-transaction-1",
        amount=Decimal("125.00"),
        currency="BDT",
        occurred_at=datetime.now(UTC),
        payload_digest="d" * 64,
    )

    assert result == {
        "risk_review_id": review_id,
        "status": "approval_pending",
        "duplicate": True,
        "payment_id": None,
    }
    assert not any("INSERT INTO payment_gateway_risk_reviews" in query for query, _ in connection.calls)
