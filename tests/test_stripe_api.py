from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.stripe import create_stripe_router
from isp_radius.billing.gateways import VerifiedGatewayEvent
from isp_radius.billing.stripe import StripeError
from isp_radius.security.operator_auth import OperatorPrincipal


class FakeConnection:
    def __init__(self, *, session_id="cs_test_1234567890"):
        self.tenant_id = str(uuid4())
        self.intent_id = str(uuid4())
        self.session_id = session_id

    def transaction(self):
        return nullcontext()

    def execute(self, query, params=None):
        if "FROM payment_intents intent" in query:
            return _Cursor((
                self.intent_id, "stripe", "stripe-bd", "order-001",
                Decimal("125.50"), "BDT", datetime.now(UTC) + timedelta(minutes=10),
                "created", self.session_id, 2,
            ))
        raise AssertionError(f"Unexpected SQL in webhook test: {query}")


class _Cursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class FakeStripeClient:
    def __init__(self, verified_event):
        self.verified_event = verified_event
        self.calls = []

    def reconcile_checkout_event(self, **kwargs):
        self.calls.append(kwargs)
        return self.verified_event


def _setup(monkeypatch, *, stored_session_id="cs_test_1234567890"):
    connection = FakeConnection(session_id=stored_session_id)
    session_id = "cs_test_1234567890"
    account = {
        "tenant_id": UUID(connection.tenant_id),
        "provider": "stripe",
        "account_key": "stripe-bd",
        "credential_version": 2,
        "encrypted": object(),
    }
    verified = VerifiedGatewayEvent(
        event_id="evt_1234567890",
        order_reference="order-001",
        external_transaction_id="pi_1234567890",
        status="confirmed",
        amount=Decimal("125.50"),
        currency="BDT",
        occurred_at=datetime.now(UTC),
        payload_digest="a" * 64,
    )
    provider_client = FakeStripeClient(verified)
    observed = {}
    monkeypatch.setattr(
        "isp_radius.api.stripe._enforce_gateway_webhook_rate_limit",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "isp_radius.api.stripe.resolve_active_payment_gateway_credential",
        lambda *_args, **_kwargs: account,
    )
    monkeypatch.setattr(
        "isp_radius.api.stripe.decrypt_gateway_credentials",
        lambda *_args, **_kwargs: {
            "secret_key": "sk_test_" + "k" * 24,
            "webhook_signing_secret": "whsec_" + "s" * 24,
            "environment": "sandbox",
        },
    )
    def verify(**kwargs):
        observed["signature"] = kwargs
        return {
            "id": "evt_1234567890",
            "type": "checkout.session.completed",
            "created": 1_800_000_000,
            "data": {"object": {
                "id": session_id,
                "metadata": {
                    "intent_id": connection.intent_id,
                    "tenant_id": connection.tenant_id,
                },
            }},
        }
    monkeypatch.setattr("isp_radius.api.stripe.verify_webhook_signature", verify)

    def process(_connection, **kwargs):
        observed["processor"] = kwargs
        return {
            "outcome": "confirmed",
            "duplicate": False,
            "payment": {"id": str(uuid4())},
            "payment_intent_id": UUID(connection.intent_id),
        }
    monkeypatch.setattr("isp_radius.api.stripe.process_verified_gateway_event", process)

    application = FastAPI()

    def database_dependency():
        yield connection

    application.include_router(
        create_stripe_router(
            database_dependency=database_dependency,
            credential_key_provider_factory=lambda: object(),
            client_factory=lambda _credentials: provider_client,
        )
    )
    return TestClient(application), connection, provider_client, observed


def test_stripe_webhook_reconciles_provider_objects_then_uses_verified_payment_processor(monkeypatch):
    client, connection, provider_client, observed = _setup(monkeypatch)
    raw_body = (
        '{"id":"evt_1234567890","type":"checkout.session.completed",'
        '"data":{"object":{"id":"cs_test_1234567890"}}}'
    )
    response = client.post(
        "/webhooks/payments/stripe/stripe-bd",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "Stripe-Signature": "t=1800000000,v1=" + "0" * 64,
        },
    )
    assert response.status_code == 200
    assert response.json()["outcome"] == "confirmed"
    assert response.json()["payment_intent_id"] == connection.intent_id
    assert observed["signature"]["raw_body"] == raw_body.encode()
    assert observed["signature"]["signature_header"].startswith("t=")
    assert provider_client.calls[0]["intent"].intent_id == connection.intent_id
    assert provider_client.calls[0]["intent"].tenant_id == connection.tenant_id
    assert observed["processor"]["tenant_id"] == connection.tenant_id
    assert observed["processor"]["provider"] == "stripe"
    assert observed["processor"]["gateway_account_key"] == "stripe-bd"
    assert observed["processor"]["event"].external_transaction_id == "pi_1234567890"


def test_stripe_webhook_rejects_checkout_session_binding_mismatch(monkeypatch):
    client, _connection, provider_client, _observed = _setup(
        monkeypatch, stored_session_id="cs_test_other_session",
    )
    response = client.post(
        "/webhooks/payments/stripe/stripe-bd",
        content='{"id":"evt_1234567890"}',
        headers={
            "Content-Type": "application/json",
            "Stripe-Signature": "t=1800000000,v1=" + "0" * 64,
        },
    )
    assert response.status_code == 409
    assert provider_client.calls == []


def test_stripe_webhook_rejects_invalid_signature_before_database_reconciliation(monkeypatch):
    client, _connection, provider_client, _observed = _setup(monkeypatch)

    def reject(**_kwargs):
        raise StripeError("bad signature")

    monkeypatch.setattr("isp_radius.api.stripe.verify_webhook_signature", reject)
    response = client.post(
        "/webhooks/payments/stripe/stripe-bd",
        content='{"id":"evt_1234567890"}',
        headers={
            "Content-Type": "application/json",
            "Stripe-Signature": "invalid",
        },
    )
    assert response.status_code == 400
    assert provider_client.calls == []



def test_stripe_webhook_rejects_oversized_body_while_streaming(monkeypatch):
    client, _connection, provider_client, _observed = _setup(monkeypatch)
    response = client.post(
        "/webhooks/payments/stripe/stripe-bd",
        content=b"x" * 65_537,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
    assert provider_client.calls == []



def test_operator_stripe_checkout_rejects_client_supplied_payment_facts():
    connection = FakeConnection()
    principal = OperatorPrincipal(
        user_id=str(uuid4()),
        email="billing@example.test",
        tenant_id=connection.tenant_id,
        role="billing",
        session_id=str(uuid4()),
        csrf_token_hash="a" * 64,
    )
    application = FastAPI()

    def database_dependency():
        yield connection

    def require_permission(permission):
        assert permission == "billing:write"
        return lambda: principal

    application.include_router(
        create_stripe_router(
            database_dependency=database_dependency,
            require_permission=require_permission,
            csrf_guard=lambda *_args: None,
            origin_guard=lambda *_args: None,
        )
    )
    client = TestClient(application)
    response = client.post(
        f"/operator/payment-intents/{uuid4()}/stripe-checkout",
        json={"amount": "1.00", "currency": "BDT"},
        headers={
            "Origin": "https://operator.example",
            "X-CSRF-Token": "csrf-test-token",
        },
    )
    assert response.status_code == 400
    assert "must be empty" in response.json()["detail"]


def test_stripe_webhook_rejects_checkout_created_under_rotated_credentials(monkeypatch):
    client, _connection, provider_client, _observed = _setup(monkeypatch)
    monkeypatch.setattr(
        "isp_radius.api.stripe.resolve_active_payment_gateway_credential",
        lambda *_args, **_kwargs: {
            "tenant_id": UUID(_connection.tenant_id),
            "provider": "stripe",
            "account_key": "stripe-bd",
            "credential_version": 3,
            "encrypted": object(),
        },
    )
    response = client.post(
        "/webhooks/payments/stripe/stripe-bd",
        content=(
            '{"id":"evt_1234567890","type":"checkout.session.completed",'
            '"data":{"object":{"id":"cs_test_1234567890","metadata":{'
            '"intent_id":"' + _connection.intent_id + '","tenant_id":"' +
            _connection.tenant_id + '"}}}}'
        ),
        headers={
            "Content-Type": "application/json",
            "Stripe-Signature": "t=1800000000,v1=" + "0" * 64,
        },
    )
    assert response.status_code == 409
    assert "binding mismatch" in response.json()["detail"]
    assert provider_client.calls == []
