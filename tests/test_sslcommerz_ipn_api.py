import asyncio
from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from isp_radius.api.sslcommerz import create_sslcommerz_webhook_router
from isp_radius.billing.sslcommerz import SSLCommerzCheckout, SSLCommerzValidation
from isp_radius.security.operator_auth import OperatorPrincipal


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
            subscriber_contact_key_provider_factory=lambda: object(),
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



class _CheckoutConnection(FakeConnection):
    def __init__(self, *, tenant_id, intent_id, subscriber_id):
        self.tenant_id = tenant_id
        self.intent_id = intent_id
        self.subscriber_id = subscriber_id
        self.executed = []

    def execute(self, query, params=None):
        self.executed.append((query, params))
        if "SELECT provider, gateway_account_key, subscriber_id" in query:
            return SimpleNamespace(
                fetchone=lambda: ("sslcommerz", "merchant-bd-01", self.subscriber_id),
                rowcount=1,
            )
        if "SELECT status" in query and "payment_gateway_checkout_sessions" in query:
            return SimpleNamespace(fetchone=lambda: ("creating",), rowcount=1)
        return SimpleNamespace(fetchone=lambda: None, rowcount=1)


class _FakeCheckoutClient:
    def __init__(self):
        self.calls = []

    def create_checkout(self, **kwargs):
        self.calls.append(kwargs)
        return SSLCommerzCheckout(
            session_key="session-123",
            gateway_page_url="https://sandbox.sslcommerz.com/gwprocess/v4/example",
        )


def _checkout_app(monkeypatch, *, reservation, contact_verified=True):
    tenant_id = str(uuid4())
    intent_id = str(uuid4())
    subscriber_id = str(uuid4())
    actor_id = str(uuid4())
    connection = _CheckoutConnection(
        tenant_id=tenant_id, intent_id=intent_id, subscriber_id=subscriber_id,
    )
    principal = OperatorPrincipal(
        user_id=actor_id,
        email="operator@example.test",
        tenant_id=tenant_id,
        role="owner",
        session_id=str(uuid4()),
        csrf_token_hash="c" * 64,
    )
    provider_client = _FakeCheckoutClient()
    observed = {}

    def database_dependency():
        yield connection

    def require_permission(_permission):
        return lambda: principal

    def reserve(_connection, **kwargs):
        observed["reservation_args"] = kwargs
        return reservation

    monkeypatch.setenv("SSLCOMMERZ_PUBLIC_BASE_URL", "https://api.example.test")
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.resolve_active_payment_gateway_credential",
        lambda *_args, **_kwargs: {
            "tenant_id": tenant_id,
            "provider": "sslcommerz",
            "account_key": "merchant-bd-01",
            "credential_version": 1,
            "encrypted": object(),
        },
    )
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.decrypt_gateway_credentials",
        lambda *_args, **_kwargs: {
            "store_id": "store-id",
            "store_passwd": "store-password",
            "environment": "sandbox",
        },
    )
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.reserve_sslcommerz_checkout", reserve,
    )
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.get_subscriber_contact_profile_metadata",
        lambda *_args, **_kwargs: {
            "contact_version": 4,
            "email_verified_at": object() if contact_verified else None,
            "phone_verified_at": object(),
            "encrypted": object(),
        },
    )
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.decrypt_subscriber_contact_profile",
        lambda *_args, **_kwargs: {
            "email": "customer@example.com",
            "phone": "+8801700000000",
        },
    )
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.complete_sslcommerz_checkout",
        lambda _connection, **kwargs: observed.update({"completed": kwargs}),
    )
    app = FastAPI()
    app.include_router(
        create_sslcommerz_webhook_router(
            database_dependency=database_dependency,
            credential_key_provider_factory=lambda: object(),
            subscriber_contact_key_provider_factory=lambda: object(),
            client_factory=lambda _credentials: provider_client,
            require_permission=require_permission,
            csrf_guard=lambda *_args, **_kwargs: None,
            origin_guard=lambda *_args, **_kwargs: None,
        )
    )
    return (
        TestClient(app), connection, tenant_id, intent_id,
        provider_client, observed,
    )


def test_operator_checkout_uses_server_owned_intent_and_platform_callbacks(monkeypatch):
    reservation = {
        "status": "creating",
        "session_id": str(uuid4()),
        "intent_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "customer_name": "Subscriber Name",
        "amount": Decimal("125.00"),
        "currency": "BDT",
        "account_key": "merchant-bd-01",
        "order_reference": "ISPORDER1001",
        "duplicate": False,
    }
    client, connection, tenant_id, intent_id, provider_client, observed = _checkout_app(
        monkeypatch, reservation=reservation,
    )
    response = client.post(
        f"/operator/payment-intents/{intent_id}/sslcommerz-checkout",
        json={},
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )

    assert response.status_code == 201
    assert response.json()["checkout_url"] == (
        "https://sandbox.sslcommerz.com/gwprocess/v4/example"
    )
    assert observed["reservation_args"]["tenant_id"] == tenant_id
    assert observed["reservation_args"]["intent_id"] == intent_id
    assert observed["reservation_args"]["subscriber_contact_version"] == 4
    assert len(observed["reservation_args"]["customer_data_digest"]) == 64
    assert observed["completed"]["provider_session_key"] == "session-123"
    checkout_args = provider_client.calls[0]
    assert checkout_args["transaction_id"] == "ISPORDER1001"
    assert checkout_args["customer_name"] == "Subscriber Name"
    assert checkout_args["customer_email"] == "customer@example.com"
    assert checkout_args["customer_phone"] == "+8801700000000"
    assert checkout_args["success_url"] == (
        f"https://api.example.test/payments/sslcommerz/return/success?intent_id={intent_id}"
    )
    assert checkout_args["fail_url"].endswith(
        f"/payments/sslcommerz/return/fail?intent_id={intent_id}"
    )
    assert checkout_args["cancel_url"].endswith(
        f"/payments/sslcommerz/return/cancel?intent_id={intent_id}"
    )
    assert checkout_args["ipn_url"] == (
        "https://api.example.test/webhooks/payments/sslcommerz/merchant-bd-01"
    )
    audit_params = next(
        params for query, params in connection.executed
        if "subscriber_contact_version" in query and "operator_audit_events" in query
    )
    assert audit_params[-1] == 4
    assert "customer@example.com" not in str(audit_params)
    assert "+8801700000000" not in str(audit_params)
    assert not any(
        "Customer@Example.com" in str(params) or "+880170000000" in str(params)
        for _query, params in connection.executed
    )


def test_checkout_retry_returns_existing_session_without_provider_call(monkeypatch):
    reservation = {
        "status": "created",
        "session_id": str(uuid4()),
        "checkout_url": "https://sandbox.sslcommerz.com/gwprocess/v4/existing",
        "intent_id": str(uuid4()),
        "duplicate": True,
    }
    client, _connection, _tenant_id, intent_id, provider_client, _observed = _checkout_app(
        monkeypatch, reservation=reservation,
    )
    response = client.post(
        f"/operator/payment-intents/{intent_id}/sslcommerz-checkout",
        json={},
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )
    assert response.status_code == 200
    assert response.json()["duplicate"] is True
    assert response.json()["checkout_url"] == reservation["checkout_url"]
    assert provider_client.calls == []


def test_checkout_rejects_legacy_customer_contact_overrides(monkeypatch):
    reservation = {
        "status": "created",
        "session_id": str(uuid4()),
        "checkout_url": "https://sandbox.sslcommerz.com/gwprocess/v4/existing",
        "intent_id": str(uuid4()),
        "duplicate": True,
    }
    client, _connection, _tenant_id, intent_id, provider_client, _observed = _checkout_app(
        monkeypatch, reservation=reservation,
    )
    response = client.post(
        f"/operator/payment-intents/{intent_id}/sslcommerz-checkout",
        content='{"customer_email":"a@example.com"}',
        headers={
            "Origin": "https://operator.example.test",
            "X-CSRF-Token": "csrf",
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 400
    assert provider_client.calls == []



def test_checkout_creation_in_progress_is_not_started_twice(monkeypatch):
    reservation = {
        "status": "creating",
        "session_id": str(uuid4()),
        "intent_id": str(uuid4()),
        "duplicate": True,
    }
    client, _connection, _tenant_id, intent_id, provider_client, _observed = _checkout_app(
        monkeypatch, reservation=reservation,
    )
    response = client.post(
        f"/operator/payment-intents/{intent_id}/sslcommerz-checkout",
        json={},
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )
    assert response.status_code == 409
    assert response.headers["Retry-After"] == "5"
    assert provider_client.calls == []


def test_unknown_checkout_outcome_is_not_retried(monkeypatch):
    reservation = {
        "status": "unknown",
        "session_id": str(uuid4()),
        "intent_id": str(uuid4()),
        "duplicate": True,
    }
    client, _connection, _tenant_id, intent_id, provider_client, _observed = _checkout_app(
        monkeypatch, reservation=reservation,
    )
    response = client.post(
        f"/operator/payment-intents/{intent_id}/sslcommerz-checkout",
        json={},
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )
    assert response.status_code == 409
    assert "uncertain" in response.json()["detail"]
    assert provider_client.calls == []


def test_browser_success_return_is_not_payment_confirmation(monkeypatch):
    reservation = {
        "status": "created",
        "session_id": str(uuid4()),
        "checkout_url": "https://sandbox.sslcommerz.com/gwprocess/v4/existing",
        "intent_id": str(uuid4()),
        "duplicate": True,
    }
    client, connection, _tenant_id, _intent_id, _provider_client, _observed = _checkout_app(
        monkeypatch, reservation=reservation,
    )
    response = client.get("/payments/sslcommerz/return/success?status=VALID&amount=125.00")
    assert response.status_code == 200
    assert response.json()["status"] == "received"
    assert "server-side" in response.json()["message"]
    assert not any("UPDATE payment_intents" in query for query, _params in connection.executed)


def test_live_sslcommerz_ipn_is_blocked_by_default(monkeypatch):
    client, _connection, _tenant_id, provider_client = _client(
        monkeypatch, _validation(risk_level=0),
    )
    monkeypatch.delenv("SSLCOMMERZ_LIVE_ENABLED", raising=False)
    monkeypatch.setattr(
        "isp_radius.api.sslcommerz.decrypt_gateway_credentials",
        lambda *_args, **_kwargs: {
            "store_id": "test-store",
            "store_passwd": "test-password",
            "environment": "live",
        },
    )
    response = client.post(
        "/webhooks/payments/sslcommerz/merchant-a",
        content="status=VALID&tran_id=order-001&val_id=validation-001",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 503
    assert provider_client.notifications == []


def test_checkout_rejects_unverified_subscriber_contact_profile(monkeypatch):
    reservation = {
        "status": "creating",
        "session_id": str(uuid4()),
        "intent_id": str(uuid4()),
        "duplicate": False,
    }
    client, _connection, _tenant_id, intent_id, provider_client, observed = _checkout_app(
        monkeypatch, reservation=reservation, contact_verified=False,
    )
    response = client.post(
        f"/operator/payment-intents/{intent_id}/sslcommerz-checkout",
        json={},
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )
    assert response.status_code == 409
    assert "both be verified" in response.json()["detail"]
    assert provider_client.calls == []
    assert "reservation_args" not in observed


def test_checkout_rejects_contact_override_in_request_body(monkeypatch):
    reservation = {
        "status": "created",
        "session_id": str(uuid4()),
        "checkout_url": "https://sandbox.sslcommerz.com/gwprocess/v4/existing",
        "intent_id": str(uuid4()),
        "duplicate": True,
    }
    client, _connection, _tenant_id, intent_id, provider_client, _observed = _checkout_app(
        monkeypatch, reservation=reservation,
    )
    response = client.post(
        f"/operator/payment-intents/{intent_id}/sslcommerz-checkout",
        json={"customer_email": "attacker@example.com", "customer_phone": "+8801700000000"},
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )
    assert response.status_code == 400
    assert provider_client.calls == []



def test_ipn_rejects_oversized_streamed_body_before_provider_validation(monkeypatch):
    client, _connection, _tenant_id, provider_client = _client(
        monkeypatch, _validation(risk_level=0),
    )
    response = client.post(
        "/webhooks/payments/sslcommerz/merchant-a",
        content=b"x" * 32_769,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 413
    assert provider_client.notifications == []



def test_bounded_body_reader_stops_chunked_request_without_content_length():
    from isp_radius.api.sslcommerz import _read_bounded_request_body

    class _ChunkedRequest:
        @property
        def headers(self):
            return {}

        async def stream(self):
            yield b"x" * 16_384
            yield b"y" * 16_385

    with pytest.raises(HTTPException) as exc:
        asyncio.run(_read_bounded_request_body(_ChunkedRequest(), max_bytes=32_768))
    assert exc.value.status_code == 413
