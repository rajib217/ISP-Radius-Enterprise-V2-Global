from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from isp_radius.billing.bkash import BkashToken
from isp_radius.billing.gateways import VerifiedGatewayEvent
from isp_radius.security.payment_gateway_credentials import encrypt_gateway_credentials
from isp_radius.worker import bkash_reconciliation

TENANT_ID = "123e4567-e89b-12d3-a456-426614174000"
INTENT_ID = "123e4567-e89b-12d3-a456-426614174001"
SESSION_ID = "123e4567-e89b-12d3-a456-426614174002"


class _KeyProvider:
    def generate_data_key(self):
        return b"k" * 32, b"wrapped-bkash-key", "test-kms-v1"

    def decrypt_data_key(self, *, wrapped_key, key_version):
        assert wrapped_key == b"wrapped-bkash-key"
        assert key_version == "test-kms-v1"
        return b"k" * 32


class _Cursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self, row):
        self.row = row
        self.calls = []

    def execute(self, query, params):
        self.calls.append((query, params))
        return _Cursor(self.row)

    def transaction(self):
        return nullcontext()


class _Pool:
    def __init__(self, row):
        self.row = row
        self.connections = []

    def connection(self):
        connection = _Connection(self.row)
        self.connections.append(connection)
        return nullcontext(connection)


def _row(*, environment="sandbox", checkout_status="created", payment_id="PAYMENT123456"):
    key_provider = _KeyProvider()
    encrypted = encrypt_gateway_credentials(
        {
            "app_key": "bkash-app-key",
            "app_secret": "bkash-app-secret",
            "username": "bkash-user",
            "password": "bkash-password",
            "environment": environment,
        },
        tenant_id=TENANT_ID,
        provider="bkash",
        account_key="bkash-account",
        credential_version=1,
        key_provider=key_provider,
    )
    return (
        "bkash",
        "bkash-account",
        "ORDER-123",
        Decimal("125.50"),
        "BDT",
        datetime.now(UTC) + timedelta(minutes=35),
        "pending",
        SESSION_ID,
        checkout_status,
        payment_id,
        "bkash-account",
        1,
        1,
        1,
        encrypted.ciphertext,
        encrypted.nonce,
        encrypted.wrapped_data_key,
        encrypted.key_version,
    ), key_provider


def _job():
    return {
        "provider": "bkash",
        "tenant_id": TENANT_ID,
        "intent_id": INTENT_ID,
        "account_key": "bkash-account",
    }


def _token():
    now = datetime.now(UTC)
    return BkashToken(
        id_token="access-token-value-12345",
        refresh_token="refresh-token-value-12345",
        expires_at=now + timedelta(hours=1),
        refresh_expires_at=now + timedelta(days=28),
    )


def test_bkash_reconciler_queries_authoritative_status_and_hands_event_to_canonical_processor(monkeypatch):
    row, key_provider = _row()
    pool = _Pool(row)
    event = VerifiedGatewayEvent(
        event_id="bkash:" + "a" * 64,
        order_reference="ORDER-123",
        external_transaction_id="TRX123456789",
        status="confirmed",
        amount=Decimal("125.50"),
        currency="BDT",
        occurred_at=datetime.now(UTC),
        payload_digest="b" * 64,
    )
    observed = []

    class _Client:
        def query_payment(self, *, token, payment_id):
            observed.append(("query", payment_id))
            return {"transactionStatus": "Completed"}

        def reconcile_completed_payment(self, *, payment_id, provider_status, intent):
            observed.append(("event", payment_id, intent.intent_id))
            return event

    monkeypatch.setattr(
        bkash_reconciliation,
        "get_bkash_access_token",
        lambda *args, **kwargs: _token(),
    )
    monkeypatch.setattr(
        bkash_reconciliation,
        "process_verified_gateway_event",
        lambda connection, **kwargs: {"outcome": "confirmed", "payment_id": str(uuid4())},
    )
    completed = []
    monkeypatch.setattr(
        bkash_reconciliation,
        "mark_bkash_checkout_completed",
        lambda connection, **kwargs: completed.append(kwargs),
    )
    reconciler = bkash_reconciliation.create_bkash_reconciler(
        pool=pool,
        credential_key_provider_factory=lambda: key_provider,
        client_factory=lambda credentials: _Client(),
    )

    result = reconciler(_job())

    assert result["outcome"] == "confirmed"
    assert result["provider_status"] == "Completed"
    assert observed == [
        ("query", "PAYMENT123456"),
        ("event", "PAYMENT123456", INTENT_ID),
    ]
    assert completed == [{"tenant_id": TENANT_ID, "session_id": SESSION_ID}]


def test_bkash_reconciler_retries_incomplete_and_rejects_unknown_provider_status(monkeypatch):
    row, key_provider = _row()
    pool = _Pool(row)

    class _Client:
        def query_payment(self, *, token, payment_id):
            return {"transactionStatus": "InProgress"}

    monkeypatch.setattr(
        bkash_reconciliation,
        "get_bkash_access_token",
        lambda *args, **kwargs: _token(),
    )
    reconciler = bkash_reconciliation.create_bkash_reconciler(
        pool=pool,
        credential_key_provider_factory=lambda: key_provider,
        client_factory=lambda credentials: _Client(),
    )
    result = reconciler(_job())
    assert result == {"outcome": "pending", "provider_status": "InProgress"}


def test_bkash_reconciler_does_not_query_missing_payment_id_or_live_disabled(monkeypatch):
    row, key_provider = _row(payment_id=None)
    pool = _Pool(row)
    reconciler = bkash_reconciliation.create_bkash_reconciler(
        pool=pool,
        credential_key_provider_factory=lambda: key_provider,
        client_factory=lambda credentials: (_ for _ in ()).throw(AssertionError("must not query")),
    )
    result = reconciler(_job())
    assert result["outcome"] == "unknown"

    live_row, live_key_provider = _row(environment="live")
    live_pool = _Pool(live_row)
    live_reconciler = bkash_reconciliation.create_bkash_reconciler(
        pool=live_pool,
        credential_key_provider_factory=lambda: live_key_provider,
        client_factory=lambda credentials: (_ for _ in ()).throw(AssertionError("must not query")),
    )
    live_result = live_reconciler(_job())
    assert live_result == {"outcome": "unsupported", "error_code": "live_processing_disabled"}


def test_bkash_reconciler_rejects_other_providers():
    reconciler = bkash_reconciliation.create_bkash_reconciler(pool=_Pool(None))
    assert reconciler({"provider": "stripe"}) == {
        "outcome": "unsupported",
        "error_code": "provider_not_supported",
    }



@pytest.mark.parametrize(
    ("provider_status", "expected"),
    [
        ("Failed", {"outcome": "failed", "provider_status": "Failed"}),
        ("Cancelled", {"outcome": "failed", "provider_status": "Cancelled"}),
        ("Unexpected", {"outcome": "review_required", "error_code": "bkash_transaction_status_unknown"}),
    ],
)
def test_bkash_reconciler_routes_terminal_and_unknown_provider_statuses(
    monkeypatch, provider_status, expected
):
    row, key_provider = _row()
    pool = _Pool(row)

    class _Client:
        def query_payment(self, *, token, payment_id):
            return {"transactionStatus": provider_status}

    monkeypatch.setattr(
        bkash_reconciliation,
        "get_bkash_access_token",
        lambda *args, **kwargs: _token(),
    )
    reconciler = bkash_reconciliation.create_bkash_reconciler(
        pool=pool,
        credential_key_provider_factory=lambda: key_provider,
        client_factory=lambda credentials: _Client(),
    )
    assert reconciler(_job()) == expected


def test_bkash_reconciler_rejects_checkout_account_or_credential_version_mismatch(monkeypatch):
    row, key_provider = _row()
    wrong_account = list(row)
    wrong_account[10] = "another-account"
    wrong_version = list(row)
    wrong_version[11] = 2

    for invalid_row in (tuple(wrong_account), tuple(wrong_version)):
        pool = _Pool(invalid_row)
        reconciler = bkash_reconciliation.create_bkash_reconciler(
            pool=pool,
            credential_key_provider_factory=lambda: key_provider,
            client_factory=lambda credentials: (_ for _ in ()).throw(
                AssertionError("must not query")
            ),
        )
        result = reconciler(_job())
        assert result == {
            "outcome": "review_required",
            "error_code": "checkout_binding_mismatch",
        }
