from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from isp_radius.billing.gateways import VerifiedGatewayEvent
from isp_radius.security.payment_gateway_credentials import encrypt_gateway_credentials
from isp_radius.worker import stripe_reconciliation


class _KeyProvider:
    def generate_data_key(self):
        return b"k" * 32, b"wrapped-stripe-key", "test-kms-v1"

    def decrypt_data_key(self, *, wrapped_key, key_version):
        assert wrapped_key == b"wrapped-stripe-key"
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


def _encrypted_credentials(*, environment="sandbox"):
    provider = _KeyProvider()
    encrypted = encrypt_gateway_credentials(
        {
            "secret_key": "sk_test_" + "k" * 24 if environment == "sandbox" else "sk_live_" + "k" * 24,
            "webhook_signing_secret": "whsec_" + "s" * 24,
            "environment": environment,
        },
        tenant_id="123e4567-e89b-12d3-a456-426614174000",
        provider="stripe",
        account_key="stripe-account",
        credential_version=1,
        key_provider=provider,
    )
    return provider, encrypted


def _row(*, environment="sandbox", checkout_status="created", provider_session_id="cs_test_1234567890"):
    provider, encrypted = _encrypted_credentials(environment=environment)
    return (
        "stripe",
        "stripe-account",
        "ORDER-123",
        Decimal("125.50"),
        "BDT",
        datetime.now(UTC) + timedelta(minutes=35),
        "pending",
        checkout_status,
        provider_session_id,
        "stripe-account",
        1,
        1,
        1,
        encrypted.ciphertext,
        encrypted.nonce,
        encrypted.wrapped_data_key,
        encrypted.key_version,
    ), provider


def test_stripe_reconciler_queries_exact_session_and_hands_event_to_canonical_processor(monkeypatch):
    row, key_provider = _row()
    pool = _Pool(row)
    observed = []
    event = VerifiedGatewayEvent(
        event_id="stripe-reconcile:" + "a" * 64,
        order_reference="ORDER-123",
        external_transaction_id="pi_1234567890",
        status="confirmed",
        amount=Decimal("125.50"),
        currency="BDT",
        occurred_at=datetime.now(UTC),
        payload_digest="b" * 64,
    )

    class _Client:
        def reconcile_checkout_session(self, *, session_id, intent):
            observed.append((session_id, intent))
            return event

    monkeypatch.setattr(
        stripe_reconciliation,
        "process_verified_gateway_event",
        lambda connection, **kwargs: {"outcome": "confirmed", "payment_id": str(uuid4())},
    )
    reconciler = stripe_reconciliation.create_stripe_reconciler(
        pool=pool,
        credential_key_provider_factory=lambda: key_provider,
        client_factory=lambda credentials: _Client(),
    )

    result = reconciler({
        "provider": "stripe",
        "tenant_id": "123e4567-e89b-12d3-a456-426614174000",
        "intent_id": "123e4567-e89b-12d3-a456-426614174001",
        "account_key": "stripe-account",
    })

    assert result["outcome"] == "confirmed"
    assert result["provider_status"] == "paid"
    assert observed[0][0] == "cs_test_1234567890"
    assert observed[0][1].intent_id == "123e4567-e89b-12d3-a456-426614174001"
    assert observed[0][1].environment == "sandbox"


def test_stripe_reconciler_does_not_query_unready_or_live_disabled_checkout(monkeypatch):
    row, key_provider = _row(checkout_status="unknown", provider_session_id=None)
    pool = _Pool(row)
    reconciler = stripe_reconciliation.create_stripe_reconciler(
        pool=pool,
        credential_key_provider_factory=lambda: key_provider,
        client_factory=lambda credentials: (_ for _ in ()).throw(AssertionError("must not query")),
    )
    result = reconciler({
        "provider": "stripe",
        "tenant_id": "123e4567-e89b-12d3-a456-426614174000",
        "intent_id": "123e4567-e89b-12d3-a456-426614174001",
        "account_key": "stripe-account",
    })
    assert result["outcome"] == "unknown"

    live_row, live_key_provider = _row(environment="live")
    live_pool = _Pool(live_row)
    live_reconciler = stripe_reconciliation.create_stripe_reconciler(
        pool=live_pool,
        credential_key_provider_factory=lambda: live_key_provider,
        client_factory=lambda credentials: (_ for _ in ()).throw(AssertionError("must not query")),
    )
    live_result = live_reconciler({
        "provider": "stripe",
        "tenant_id": "123e4567-e89b-12d3-a456-426614174000",
        "intent_id": "123e4567-e89b-12d3-a456-426614174001",
        "account_key": "stripe-account",
    })
    assert live_result == {"outcome": "unsupported", "error_code": "live_processing_disabled"}
