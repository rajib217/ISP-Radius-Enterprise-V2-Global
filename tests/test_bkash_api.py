from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.bkash import create_bkash_router
from isp_radius.billing.bkash import BkashCheckout, BkashRejected, BkashToken
from isp_radius.billing.gateways import VerifiedGatewayEvent
from isp_radius.security.operator_auth import OperatorPrincipal


class Cursor:
    def __init__(self, row=None):
        self.row = row
        self.rowcount = 1

    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self):
        self.tenant_id = str(uuid4())
        self.intent_id = str(uuid4())
        self.session_id = str(uuid4())
        self.actor_id = str(uuid4())
        self.calls = []

    def transaction(self):
        return nullcontext()

    def execute(self, query, params=None):
        self.calls.append((query, params))
        if "SELECT provider, gateway_account_key, subscriber_id" in query:
            return Cursor(("bkash", "bkash-bd", str(uuid4())))
        if "FROM bkash_checkout_sessions" in query and "SELECT status" in query:
            return Cursor(("creating",))
        if "JOIN bkash_checkout_sessions" in query:
            return Cursor((
                self.intent_id, "bkash", "bkash-bd", "INV-2026-0001",
                Decimal("125.50"), "BDT", datetime.now(UTC) + timedelta(hours=1),
                self.session_id, "created", "TR0001VK1565072365492", 2, 3,
            ))
        return Cursor()


class FakeBkashClient:
    def __init__(self, *, status="Completed"):
        self.status = status
        self.execute_calls = []
        self.query_calls = []
        self.create_calls = []

    def create_payment(self, **kwargs):
        self.create_calls.append(kwargs)
        return BkashCheckout(
            "TR0001VK1565072365492",
            "https://merchantdemo.sandbox.bka.sh/checkout?paymentId=TR0001VK1565072365492",
            "Initiated",
        )

    def execute_payment(self, **kwargs):
        self.execute_calls.append(kwargs)
        return {"statusCode": "0000", "transactionStatus": "Completed"}

    def query_payment(self, **kwargs):
        self.query_calls.append(kwargs)
        if self.status == "Completed":
            return {
                "statusCode": "0000",
                "paymentID": "TR0001VK1565072365492",
                "transactionStatus": "Completed",
                "currency": "BDT",
                "amount": "125.50",
                "intent": "sale",
                "merchantInvoice": "INV-2026-0001",
                "trxID": "8J7A9B2C3D",
                "userVerificationStatus": "Complete",
                "paymentExecuteTime": "2026-12-20T12:00:00 GMT+0600",
            }
        return {
            "statusCode": "0000",
            "paymentID": "TR0001VK1565072365492",
            "transactionStatus": "Initiated",
        }

    def reconcile_completed_payment(self, **kwargs):
        return VerifiedGatewayEvent(
            event_id="bkash:" + "a" * 64,
            order_reference="INV-2026-0001",
            external_transaction_id="8J7A9B2C3D",
            status="confirmed",
            amount=Decimal("125.50"),
            currency="BDT",
            occurred_at=datetime.now(UTC),
            payload_digest="b" * 64,
        )


def _setup(monkeypatch, *, callback_status="Completed"):
    connection = FakeConnection()
    account = {
        "tenant_id": UUID(connection.tenant_id),
        "provider": "bkash",
        "account_key": "bkash-bd",
        "credential_version": 2,
        "encrypted": object(),
    }
    contact = {
        "email_verified_at": datetime.now(UTC),
        "phone_verified_at": datetime.now(UTC),
        "contact_version": 3,
        "encrypted": object(),
    }
    client = FakeBkashClient(status=callback_status)
    token = BkashToken(
        id_token="access-token-value-0123456789",
        refresh_token="refresh-token-value-0123456789",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        refresh_expires_at=datetime.now(UTC) + timedelta(days=28),
    )
    observed = {}
    monkeypatch.setattr(
        "isp_radius.api.bkash._enforce_gateway_webhook_rate_limit",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "isp_radius.api.bkash.resolve_active_payment_gateway_credential",
        lambda *_args, **_kwargs: account,
    )
    monkeypatch.setattr(
        "isp_radius.api.bkash.decrypt_gateway_credentials",
        lambda *_args, **_kwargs: {
            "app_key": "app-key",
            "app_secret": "app-secret",
            "username": "merchant-user",
            "password": "merchant-password",
            "environment": "sandbox",
        },
    )
    monkeypatch.setattr(
        "isp_radius.api.bkash.get_subscriber_contact_profile_metadata",
        lambda *_args, **_kwargs: contact,
    )
    monkeypatch.setattr(
        "isp_radius.api.bkash.reserve_bkash_checkout",
        lambda *_args, **kwargs: {
            "status": "creating",
            "session_id": connection.session_id,
            "account_key": "bkash-bd",
            "order_reference": "INV-2026-0001",
            "amount": Decimal("125.50"),
            "currency": "BDT",
            "expires_at": datetime.now(UTC) + timedelta(hours=1),
            "duplicate": False,
        },
    )
    monkeypatch.setattr(
        "isp_radius.api.bkash.complete_bkash_checkout",
        lambda *_args, **kwargs: observed.setdefault("checkout_complete", kwargs),
    )
    monkeypatch.setattr(
        "isp_radius.api.bkash.fail_bkash_checkout",
        lambda *_args, **kwargs: observed.setdefault("checkout_failed", kwargs),
    )
    def process(_connection, **kwargs):
        observed["processor"] = kwargs
        return {
            "outcome": "confirmed",
            "duplicate": False,
            "payment": {"id": str(uuid4())},
            "payment_intent_id": UUID(connection.intent_id),
        }

    monkeypatch.setattr(
        "isp_radius.api.bkash.process_verified_gateway_event", process,
    )
    monkeypatch.setattr(
        "isp_radius.api.bkash.mark_bkash_checkout_completed",
        lambda *_args, **kwargs: observed.setdefault("checkout_settled", kwargs),
    )

    app = FastAPI()

    def database_dependency():
        yield connection

    principal = OperatorPrincipal(
        user_id=connection.actor_id,
        email="billing@example.test",
        tenant_id=connection.tenant_id,
        role="billing",
        session_id=str(uuid4()),
        csrf_token_hash="a" * 64,
    )

    def require_permission(permission):
        assert permission == "billing:write"
        return lambda: principal

    app.include_router(
        create_bkash_router(
            database_dependency=database_dependency,
            credential_key_provider_factory=lambda: object(),
            client_factory=lambda _credentials: client,
            token_resolver=lambda *_args: token,
            require_permission=require_permission,
            csrf_guard=lambda *_args: None,
            origin_guard=lambda *_args: None,
        )
    )
    return TestClient(app), connection, client, observed


def test_operator_checkout_creates_server_owned_bkash_payment(monkeypatch):
    monkeypatch.setenv("BKASH_PUBLIC_BASE_URL", "https://radius.example.com")
    client, connection, provider, observed = _setup(monkeypatch)
    response = client.post(
        f"/operator/payment-intents/{connection.intent_id}/bkash-checkout",
        json={},
        headers={
            "Origin": "https://operator.example",
            "X-CSRF-Token": "csrf-test-token",
        },
    )
    assert response.status_code == 201
    assert response.json()["status"] == "created"
    assert response.json()["checkout_url"].startswith("https://merchantdemo.sandbox.bka.sh/")
    assert provider.create_calls[0]["intent"].tenant_id == connection.tenant_id
    assert provider.create_calls[0]["intent"].currency == "BDT"
    assert provider.create_calls[0]["callback_url"] == (
        "https://radius.example.com/payments/bkash/callback/bkash-bd"
    )
    assert observed["checkout_complete"]["provider_payment_id"] == "TR0001VK1565072365492"


def test_operator_checkout_rejects_client_supplied_amount_and_currency(monkeypatch):
    monkeypatch.setenv("BKASH_PUBLIC_BASE_URL", "https://radius.example.com")
    client, connection, provider, _observed = _setup(monkeypatch)
    response = client.post(
        f"/operator/payment-intents/{connection.intent_id}/bkash-checkout",
        json={"amount": "1.00", "currency": "BDT"},
        headers={
            "Origin": "https://operator.example",
            "X-CSRF-Token": "csrf-test-token",
        },
    )
    assert response.status_code == 400
    assert "must be empty" in response.json()["detail"]
    assert provider.create_calls == []


def test_bkash_callback_uses_execute_and_query_before_ledger_settlement(monkeypatch):
    client, connection, provider, observed = _setup(monkeypatch)
    response = client.get(
        "/payments/bkash/callback/bkash-bd",
        params={"paymentID": "TR0001VK1565072365492", "status": "success"},
    )
    assert response.status_code == 200
    assert response.json()["outcome"] == "confirmed"
    assert len(provider.execute_calls) == 1
    assert len(provider.query_calls) == 1
    assert observed["processor"]["tenant_id"] == connection.tenant_id
    assert observed["processor"]["provider"] == "bkash"
    assert observed["processor"]["gateway_account_key"] == "bkash-bd"
    assert observed["checkout_settled"]["session_id"] == connection.session_id


def test_bkash_forged_success_callback_does_not_settle_initiated_payment(monkeypatch):
    client, _connection, provider, observed = _setup(monkeypatch, callback_status="Initiated")
    response = client.get(
        "/payments/bkash/callback/bkash-bd",
        params={"paymentID": "TR0001VK1565072365492", "status": "success"},
    )
    assert response.status_code == 202
    assert response.json()["outcome"] == "pending"
    assert len(provider.execute_calls) == 1
    assert len(provider.query_calls) == 1
    assert "processor" not in observed


def test_bkash_failure_callback_still_queries_provider_before_deciding(monkeypatch):
    client, _connection, provider, observed = _setup(monkeypatch, callback_status="Initiated")
    response = client.get(
        "/payments/bkash/callback/bkash-bd",
        params={"paymentID": "TR0001VK1565072365492", "status": "failure"},
    )
    assert response.status_code == 202
    assert provider.execute_calls == []
    assert len(provider.query_calls) == 1
    assert "processor" not in observed


def test_bkash_callback_rejects_duplicate_payment_id_parameters(monkeypatch):
    client, _connection, provider, _observed = _setup(monkeypatch)
    response = client.get(
        "/payments/bkash/callback/bkash-bd?paymentID=TR0001VK1565072365492"
        "&paymentID=TR0001VK1565072365492&status=success",
    )
    assert response.status_code == 400
    assert provider.execute_calls == []


def test_bkash_callback_rejects_rotated_credential_binding(monkeypatch):
    client, _connection, provider, _observed = _setup(monkeypatch)
    monkeypatch.setattr(
        "isp_radius.api.bkash.resolve_active_payment_gateway_credential",
        lambda *_args, **_kwargs: {
            "tenant_id": UUID(_connection.tenant_id),
            "provider": "bkash",
            "account_key": "bkash-bd",
            "credential_version": 3,
            "encrypted": object(),
        },
    )
    response = client.get(
        "/payments/bkash/callback/bkash-bd",
        params={"paymentID": "TR0001VK1565072365492", "status": "success"},
    )
    assert response.status_code == 409
    assert provider.execute_calls == []



def test_bkash_callback_rejects_ambiguous_payment_id_aliases(monkeypatch):
    client, _connection, provider, _observed = _setup(monkeypatch)
    response = client.get(
        "/payments/bkash/callback/bkash-bd?paymentID=TR0001VK1565072365492"
        "&paymentId=TR0001VK1565072365492&status=success",
    )
    assert response.status_code == 400
    assert "ambiguous" in response.json()["detail"]
    assert provider.execute_calls == []



def test_explicit_bkash_create_rejection_is_not_marked_unknown(monkeypatch):
    monkeypatch.setenv("BKASH_PUBLIC_BASE_URL", "https://radius.example.com")
    client, connection, provider, observed = _setup(monkeypatch)

    def reject_create(**_kwargs):
        raise BkashRejected("bKash Create Payment was rejected")

    provider.create_payment = reject_create
    response = client.post(
        f"/operator/payment-intents/{connection.intent_id}/bkash-checkout",
        json={},
        headers={
            "Origin": "https://operator.example",
            "X-CSRF-Token": "csrf-test-token",
        },
    )
    assert response.status_code == 409
    assert observed["checkout_failed"]["uncertain"] is False
