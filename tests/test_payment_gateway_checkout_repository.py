from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from isp_radius.persistence.payment_gateway_checkout_repository import (
    complete_sslcommerz_checkout,
    fail_sslcommerz_checkout,
    reserve_sslcommerz_checkout,
)


class _Cursor:
    def __init__(self, row=None, rowcount=1):
        self.row = row
        self.rowcount = rowcount

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self, *, existing=None, lease_expiry=None):
        self.tenant_id = str(uuid4())
        self.intent_id = str(uuid4())
        self.actor_id = str(uuid4())
        self.existing = existing
        self.lease_expiry = lease_expiry
        self.contact_row = (1, datetime.now(UTC), datetime.now(UTC))
        self.calls = []

    def execute(self, query, params=None):
        self.calls.append((query, params))
        if "FROM subscriber_contact_profiles" in query:
            return _Cursor(self.contact_row)
        if "FROM payment_intents intent" in query:
            return _Cursor((
                self.intent_id,
                str(uuid4()),
                "sslcommerz",
                "merchant-bd-01",
                "ISPORDER1001",
                Decimal("125.00"),
                "BDT",
                "pending",
                datetime.now(UTC) + timedelta(minutes=10),
                "Subscriber Name",
                1,
            ))
        if "FROM payment_gateway_checkout_sessions" in query:
            return _Cursor(self.existing)
        return _Cursor()


def _reserve(connection, digest="a" * 64):
    return reserve_sslcommerz_checkout(
        connection,
        tenant_id=connection.tenant_id,
        intent_id=connection.intent_id,
        actor_user_id=connection.actor_id,
        credential_version=1,
        customer_data_digest=digest,
        subscriber_contact_version=1,
    )


def test_reserve_creates_one_checkout_attempt_without_contact_pii():
    connection = _Connection()
    result = _reserve(connection)

    insert = next(
        (query, params)
        for query, params in connection.calls
        if "INSERT INTO payment_gateway_checkout_sessions" in query
    )
    assert result["status"] == "creating"
    assert result["duplicate"] is False
    assert result["customer_name"] == "Subscriber Name"
    assert result["amount"] == Decimal("125.00")
    assert result["order_reference"] == "ISPORDER1001"
    assert insert[1][4] == 1
    assert insert[1][5] == "a" * 64
    assert insert[1][6] == 1
    assert "email" not in str(insert[1]).lower()
    assert "phone" not in str(insert[1]).lower()


def test_created_checkout_retry_returns_same_session_without_new_insert():
    session_id = str(uuid4())
    connection = _Connection(
        existing=(
            session_id,
            "created",
            "a" * 64,
            "session-123",
            "https://sandbox.sslcommerz.com/gwprocess/v4/example",
            None,
            1,
        )
    )
    result = _reserve(connection)

    assert result["status"] == "created"
    assert result["duplicate"] is True
    assert result["session_key"] == "session-123"
    assert result["checkout_url"].endswith("/example")
    assert not any(
        "INSERT INTO payment_gateway_checkout_sessions" in query
        for query, _params in connection.calls
    )


def test_expired_checkout_creation_lease_becomes_unknown_not_retryable():
    session_id = str(uuid4())
    connection = _Connection(
        existing=(
            session_id,
            "creating",
            "a" * 64,
            None,
            None,
            datetime.now(UTC) - timedelta(seconds=1),
            1,
        )
    )
    result = _reserve(connection)

    assert result["status"] == "unknown"
    assert result["duplicate"] is True
    assert any(
        "SET status = 'unknown'" in query
        for query, _params in connection.calls
    )


def test_checkout_contact_digest_cannot_change_after_reservation():
    connection = _Connection(
        existing=(
            str(uuid4()),
            "created",
            "a" * 64,
            "session-123",
            "https://sandbox.sslcommerz.com/gwprocess/v4/example",
            None,
            1,
        )
    )
    try:
        _reserve(connection, digest="b" * 64)
    except ValueError as exc:
        assert "different customer contact data" in str(exc)
    else:
        raise AssertionError("changing checkout contact data must be rejected")


def test_checkout_completion_and_uncertain_failure_are_durable():
    connection = _Connection()
    complete_sslcommerz_checkout(
        connection,
        tenant_id=connection.tenant_id,
        session_id=str(uuid4()),
        provider_session_key="session-123",
        checkout_url="https://sandbox.sslcommerz.com/gwprocess/v4/example",
    )
    fail_sslcommerz_checkout(
        connection,
        tenant_id=connection.tenant_id,
        session_id=str(uuid4()),
        uncertain=True,
    )

    assert any("SET status = 'created'" in query for query, _params in connection.calls)
    assert any("SET status = %s" in query for query, _params in connection.calls)


def test_reserve_rejects_unverified_or_changed_subscriber_contact_version():
    connection = _Connection()
    connection.contact_row = (1, None, datetime.now(UTC))
    try:
        _reserve(connection)
    except ValueError as exc:
        assert "unverified" in str(exc)
    else:
        raise AssertionError("unverified subscriber contacts must be rejected")

    connection = _Connection()
    connection.contact_row = (2, datetime.now(UTC), datetime.now(UTC))
    try:
        _reserve(connection)
    except ValueError as exc:
        assert "unverified" in str(exc)
    else:
        raise AssertionError("a changed subscriber contact version must be rejected")
