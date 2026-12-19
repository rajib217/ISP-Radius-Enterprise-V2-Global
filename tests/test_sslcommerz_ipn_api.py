from contextlib import nullcontext
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.sslcommerz import create_sslcommerz_webhook_router
from isp_radius.billing.sslcommerz import SSLCommerzValidation


class FakeConnection:
    def transaction(self):
        return nullcontext()


class FakeSSLCommerzClient:
    def __init__(self, validation):
        self.validation = validation
        self.notifications = []

    def validate_notification(self, *, notification):
        self.notifications.append(notification)
        return self.validation


def _validation(*, risk_level):
    return SSLCommerzValidation(
        validation_id="validation-001",
        transaction_id="order-001",
        bank_transaction_id="bank-transaction-001",
        status="VALID",
        amount=Decimal("125.00"),
        currency="BDT",
        risk_level=risk_level,
        transaction_at="2026-12-19 11:30:00",
    )


def _client(monkeypatch, validation):
    connection = FakeConnection()
    tenant_id = str(uuid4())
    account = {
        "tenant_id": tenant_id,
        "provider": "sslcommerz",
        "account_key": "merchant-a",
        "credential_version": 1,
        "encrypted": object(),
    }
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz._enforce_gateway_webhook_rate_limit",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.resolve_active_payment_gateway_credential",
        lambda *_args, **_kwargs: account,
    )
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.decrypt_gateway_credentials",
        lambda *_args, **_kwargs: {
            "store_id": "test-store",
            "store_passwd": "test-password",
            "environment": "sandbox",
        },
    )
    provider_client = FakeSSLCommerzClient(validation)
    application = FastAPI()

    def database_dependency():
        yield connection

    application.include_router(
        create_sslcommerz_webhook_router(
            database_dependency=database_dependency,
            credential_key_provider_factory=lambda: object(),
            client_factory=lambda _credentials: provider_client,
        )
    )
    return TestClient(application), connection, tenant_id, provider_client


def test_risk_level_one_ipn_creates_review_without_calling_payment_processor(monkeypatch):
    client, _connection, tenant_id, provider_client = _client(
        monkeypatch, _validation(risk_level=1),
    )
    recorded = {}
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.record_gateway_risk_review",
        lambda _connection, **kwargs: recorded.update(kwargs) or {
            "risk_review_id": str(uuid4()),
            "status": "pending",
            "duplicate": False,
            "payment_id": None,
        },
    )
    posted = []
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.process_verified_gateway_event",
        lambda *_args, **_kwargs: posted.append(True),
    )

    response = client.post(
        "/webhooks/payments/sslcommerz/merchant-a",
        content="status=VALID&tran_id=order-001&val_id=validation-001",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == 202
    assert response.json()["outcome"] == "risk_review_required"
    assert recorded["tenant_id"] == tenant_id
    assert recorded["provider"] == "sslcommerz"
    assert recorded["gateway_account_key"] == "merchant-a"
    assert recorded["provider_order_reference"] == "order-001"
    assert recorded["provider_validation_id"] == "validation-001"
    assert recorded["external_transaction_id"] == "bank-transaction-001"
    assert recorded["amount"] == Decimal("125.00")
    assert recorded["currency"] == "BDT"
    assert len(recorded["payload_digest"]) == 64
    assert posted == []
    assert provider_client.notifications[0]["val_id"] == "validation-001"


def test_risk_level_zero_ipn_uses_existing_verified_payment_processor(monkeypatch):
    client, _connection, tenant_id, _provider_client = _client(
        monkeypatch, _validation(risk_level=0),
    )
    observed = {}

    def process(_connection, **kwargs):
        observed.update(kwargs)
        return {
            "outcome": "confirmed",
            "duplicate": False,
            "payment": {"id": str(uuid4())},
        }

    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.process_verified_gateway_event", process,
    )

    response = client.post(
        "/webhooks/payments/sslcommerz/merchant-a",
        content="status=VALID&tran_id=order-001&val_id=validation-001",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == 200
    assert response.json()["outcome"] == "confirmed"
    assert observed["tenant_id"] == tenant_id
    assert observed["provider"] == "sslcommerz"
    assert observed["gateway_account_key"] == "merchant-a"
    assert observed["event"].event_id == "validation-001"
    assert observed["event"].order_reference == "order-001"
    assert observed["event"].external_transaction_id == "bank-transaction-001"
    assert observed["event"].amount == Decimal("125.00")
    assert observed["event"].currency == "BDT"
    assert observed["event"].status == "confirmed"


def test_ipn_rejects_wrong_content_type_before_provider_validation(monkeypatch):
    client, _connection, _tenant_id, provider_client = _client(
        monkeypatch, _validation(risk_level=0),
    )
    response = client.post(
        "/webhooks/payments/sslcommerz/merchant-a",
        content='{"status":"VALID"}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 415
    assert provider_client.notifications == []


def test_ipn_rejects_invalid_provider_callback_status(monkeypatch):
    client, _connection, _tenant_id, provider_client = _client(
        monkeypatch, _validation(risk_level=0),
    )
    response = client.post(
        "/webhooks/payments/sslcommerz/merchant-a",
        content="status=FAILED&tran_id=order-001&val_id=validation-001",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 422
    assert provider_client.notifications == []
