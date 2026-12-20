from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from isp_radius.persistence.stripe_checkout_repository import (
    complete_stripe_checkout,
    fail_stripe_checkout,
    reserve_stripe_checkout,
)


class _Cursor:
    def __init__(self, row=None, rowcount=1):
        self.row = row
        self.rowcount = rowcount

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self, *, existing=None):
        self.tenant_id = str(uuid4())
        self.intent_id = str(uuid4())
        self.actor_id = str(uuid4())
        self.existing = existing
        self.intent_expires_at = datetime.now(UTC) + timedelta(minutes=35)
        self.contact_row = (3, datetime.now(UTC), datetime.now(UTC))
        self.calls = []

    def execute(self, query, params=None):
        self.calls.append((query, params))
        if "FROM payment_intents intent" in query:
            return _Cursor((
                self.intent_id,
                str(uuid4()),
                "stripe",
                "stripe-bd",
                "ISPORDER1001",
                Decimal("125.50"),
                "BDT",
                "pending",
                self.intent_expires_at,
                "Subscriber Name",
                2,
            ))
        if "FROM subscriber_contact_profiles" in query:
            return _Cursor(self.contact_row)
        if "FROM stripe_checkout_sessions" in query:
            return _Cursor(self.existing)
        return _Cursor()


def _reserve(connection, digest="a" * 64):
    return reserve_stripe_checkout(
        connection,
        tenant_id=connection.tenant_id,
        intent_id=connection.intent_id,
        actor_user_id=connection.actor_id,
        credential_version=2,
        customer_data_digest=digest,
        subscriber_contact_version=3,
    )


def test_reserve_creates_one_stripe_checkout_attempt_without_contact_pii():
    connection = _Connection()
    result = _reserve(connection)
    insert = next(
        (query, params)
        for query, params in connection.calls
        if "INSERT INTO stripe_checkout_sessions" in query
    )
    assert result["status"] == "creating"
    assert result["duplicate"] is False
    assert result["amount"] == Decimal("125.50")
    assert result["currency"] == "BDT"
    assert result["order_reference"] == "ISPORDER1001"
    assert insert[1][5] == 3
    assert insert[1][6] == "a" * 64
    assert "email" not in str(insert[1]).lower()
    assert "phone" not in str(insert[1]).lower()


def test_created_stripe_checkout_retry_returns_same_url_without_new_insert():
    session_id = str(uuid4())
    connection = _Connection(existing=(
        session_id, "created", "a" * 64, "cs_test_1234567890",
        "https://checkout.stripe.com/c/pay/cs_test_1234567890", None, 3,
    ))
    result = _reserve(connection)
    assert result["status"] == "created"
    assert result["duplicate"] is True
    assert result["provider_session_id"] == "cs_test_1234567890"
    assert result["checkout_url"].startswith("https://checkout.stripe.com/")
    assert not any("INSERT INTO stripe_checkout_sessions" in query for query, _ in connection.calls)


def test_expired_stripe_checkout_lease_becomes_unknown_and_is_not_retried():
    connection = _Connection(existing=(
        str(uuid4()), "creating", "a" * 64, None, None,
        datetime.now(UTC) - timedelta(seconds=1), 3,
    ))
    result = _reserve(connection)
    assert result["status"] == "unknown"
    assert result["duplicate"] is True
    assert any("SET status = 'unknown'" in query for query, _ in connection.calls)


def test_stripe_checkout_rejects_changed_contact_digest_and_unverified_contact():
    connection = _Connection(existing=(
        str(uuid4()), "created", "a" * 64, "cs_test_1234567890",
        "https://checkout.stripe.com/c/pay/cs_test_1234567890", None, 3,
    ))
    with pytest.raises(ValueError, match="different contact data"):
        _reserve(connection, digest="b" * 64)

    connection = _Connection()
    connection.contact_row = (3, None, datetime.now(UTC))
    with pytest.raises(ValueError, match="unverified"):
        _reserve(connection)


def test_stripe_checkout_completion_validates_provider_session_and_fixed_host():
    connection = _Connection()
    session_id = str(uuid4())
    with pytest.raises(ValueError, match="Checkout Session ID"):
        complete_stripe_checkout(
            connection, tenant_id=connection.tenant_id, session_id=session_id,
            provider_session_id="session-untrusted",
            checkout_url="https://checkout.stripe.com/c/pay/session",
        )
    with pytest.raises(ValueError, match="Checkout URL"):
        complete_stripe_checkout(
            connection, tenant_id=connection.tenant_id, session_id=session_id,
            provider_session_id="cs_test_1234567890",
            checkout_url="https://evil.example/redirect",
        )
    complete_stripe_checkout(
        connection, tenant_id=connection.tenant_id, session_id=session_id,
        provider_session_id="cs_test_1234567890",
        checkout_url="https://checkout.stripe.com/c/pay/cs_test_1234567890",
    )
    fail_stripe_checkout(
        connection, tenant_id=connection.tenant_id, session_id=str(uuid4()), uncertain=True,
    )
    assert any("SET status = 'created'" in query for query, _ in connection.calls)
    assert any("SET status = %s" in query for query, _ in connection.calls)



def test_stripe_checkout_reservation_rejects_intent_expiring_before_session_window():
    connection = _Connection()
    connection.intent_expires_at = datetime.now(UTC) + timedelta(minutes=10)
    with pytest.raises(ValueError, match="between 31 minutes and 24 hours"):
        _reserve(connection)
    assert not any(
        "INSERT INTO stripe_checkout_sessions" in query
        for query, _ in connection.calls
    )
