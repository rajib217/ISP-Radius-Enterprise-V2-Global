from contextlib import nullcontext
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from isp_radius.billing.sslcommerz import (
    SSLCommerzTransactionQuery,
    SSLCommerzValidation,
)
from isp_radius.worker import sslcommerz_reconciliation


class _Result:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self, *, tenant_id, intent_id, account_key):
        self.tenant_id = tenant_id
        self.intent_id = intent_id
        self.account_key = account_key

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def transaction(self):
        return nullcontext()

    def execute(self, query, params):
        if "FROM payment_intents" in query:
            assert params == (self.tenant_id, self.intent_id)
            return _Result((
                "sslcommerz", self.account_key, "ISP-ORDER-123",
                Decimal("500.00"), "BDT",
            ))
        if "FROM payment_gateway_accounts" in query:
            assert params == (self.tenant_id, self.account_key)
            return _Result((
                self.tenant_id, 3, b"ciphertext", b"nonce", b"wrapped", "kms-key-v1",
            ))
        raise AssertionError("unexpected SQL in adapter test")


class _Pool:
    def __init__(self, connection):
        self._connection = connection

    def connection(self):
        return self._connection


class _Client:
    def __init__(self, *, status="VALID", risk_level=0):
        self.status = status
        self.risk_level = risk_level
        self.validation_calls = 0

    def query_transaction(self, *, transaction_id):
        assert transaction_id == "ISP-ORDER-123"
        return [
            SSLCommerzTransactionQuery(
                transaction_id=transaction_id,
                status=self.status,
                validation_id="validation-123" if self.status in {"VALID", "VALIDATED"} else None,
            )
        ]

    def validate_notification(self, *, notification):
        self.validation_calls += 1
        assert notification == {
            "status": "VALID",
            "tran_id": "ISP-ORDER-123",
            "val_id": "validation-123",
        }
        return SSLCommerzValidation(
            validation_id="validation-123",
            transaction_id="ISP-ORDER-123",
            bank_transaction_id="bank-transaction-123",
            status="VALID",
            amount=Decimal("500.00"),
            currency="BDT",
            risk_level=self.risk_level,
            transaction_at="2026-12-01 12:00:00",
        )


def _make_adapter(monkeypatch, *, status="VALID", risk_level=0):
    tenant_id, intent_id = str(uuid4()), str(uuid4())
    account_key = "merchant_12345678"
    connection = _Connection(
        tenant_id=tenant_id, intent_id=intent_id, account_key=account_key,
    )
    client = _Client(status=status, risk_level=risk_level)
    monkeypatch.setattr(
        sslcommerz_reconciliation,
        "decrypt_gateway_credentials",
        lambda *args, **kwargs: {
            "store_id": "test-store",
            "store_passwd": "test-password",
            "environment": "sandbox",
        },
    )
    adapter = sslcommerz_reconciliation.create_sslcommerz_reconciler(
        pool=_Pool(connection),
        credential_key_provider_factory=lambda: object(),
        client_factory=lambda credentials: client,
    )
    job = {
        "tenant_id": tenant_id,
        "intent_id": intent_id,
        "provider": "sslcommerz",
        "account_key": account_key,
    }
    return adapter, job, client


def test_sslcommerz_reconciler_queries_then_uses_canonical_payment_processor(monkeypatch):
    calls = []
    monkeypatch.setattr(
        sslcommerz_reconciliation,
        "process_verified_gateway_event",
        lambda connection, **kwargs: calls.append(kwargs) or {"outcome": "confirmed"},
    )
    adapter, job, client = _make_adapter(monkeypatch)

    result = adapter(job)

    assert result["outcome"] == "confirmed"
    assert result["provider_status"] == "VALID"
    assert client.validation_calls == 1
    assert len(calls) == 1
    assert calls[0]["provider"] == "sslcommerz"
    assert calls[0]["tenant_id"] == job["tenant_id"]
    assert calls[0]["event"].event_id == "validation-123"


def test_sslcommerz_pending_transaction_does_not_validate_or_post(monkeypatch):
    monkeypatch.setattr(
        sslcommerz_reconciliation,
        "process_verified_gateway_event",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not post")),
    )
    adapter, job, client = _make_adapter(monkeypatch, status="PENDING")

    result = adapter(job)

    assert result == {"outcome": "pending", "provider_status": "PENDING"}
    assert client.validation_calls == 0


def test_sslcommerz_risk_level_one_is_held_for_dual_control_review(monkeypatch):
    reviews = []
    monkeypatch.setattr(
        sslcommerz_reconciliation,
        "record_gateway_risk_review",
        lambda connection, **kwargs: reviews.append(kwargs),
    )
    monkeypatch.setattr(
        sslcommerz_reconciliation,
        "process_verified_gateway_event",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("risk hold must not post")),
    )
    adapter, job, _client = _make_adapter(monkeypatch, risk_level=1)

    result = adapter(job)

    assert result["outcome"] == "review_required"
    assert result["error_code"] == "provider_risk_review_required"
    assert len(reviews) == 1
    assert reviews[0]["provider"] == "sslcommerz"
    assert reviews[0]["tenant_id"] == job["tenant_id"]


def test_sslcommerz_adapter_rejects_other_provider():
    adapter = sslcommerz_reconciliation.create_sslcommerz_reconciler(
        pool=_Pool(None),
        credential_key_provider_factory=lambda: object(),
    )

    assert adapter({"provider": "stripe"}) == {
        "outcome": "unsupported",
        "error_code": "provider_not_supported",
    }
