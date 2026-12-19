from contextlib import nullcontext
from datetime import UTC, datetime
from uuid import uuid4

from fastapi.testclient import TestClient

from isp_radius.api.app import (
    _database_connection,
    _operator_principal_dependency,
    app,
)
from isp_radius.security.operator_auth import OperatorPrincipal, hash_token


class FakeCursor:
    def __init__(self, rows=(), row=None):
        self.rows = list(rows)
        self.row = row

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self, *, decision_row=None, update_row=None, list_rows=()):
        self.decision_row = decision_row
        self.update_row = update_row
        self.list_rows = list(list_rows)
        self.calls = []

    def transaction(self):
        return nullcontext()

    def execute(self, query, params=None):
        self.calls.append((query, params))
        if "SELECT status, review_requested_by" in query:
            return FakeCursor(row=self.decision_row)
        if "UPDATE payment_gateway_risk_reviews" in query:
            return FakeCursor(row=self.update_row)
        if "FROM payment_gateway_risk_reviews" in query and "ORDER BY received_at" in query:
            return FakeCursor(rows=self.list_rows)
        return FakeCursor()


def _setup(monkeypatch, connection, *, user_id=None, role="admin", recent_mfa=True):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_COOKIE_SECURE", "false")
    monkeypatch.setenv("OPERATOR_ALLOWED_ORIGINS", "http://testserver")
    tenant_id = str(uuid4())
    user_id = user_id or str(uuid4())
    principal = OperatorPrincipal(
        session_id="risk-review-session",
        user_id=user_id,
        email="reviewer@example.test",
        tenant_id=tenant_id,
        role=role,
        csrf_token_hash=hash_token("csrf"),
    )

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    app.dependency_overrides[_operator_principal_dependency] = lambda: principal
    monkeypatch.setattr(
        "isp_radius.api.payment_gateway_accounts.operator_session_recently_mfa_verified",
        lambda *_args, **_kwargs: recent_mfa,
    )
    client = TestClient(app)
    client.cookies.set("operator_csrf", "csrf")
    return client, principal


def _headers():
    return {"Origin": "http://testserver", "X-CSRF-Token": "csrf"}


def test_risk_review_queue_is_tenant_scoped_and_returns_evidence_metadata(monkeypatch):
    review_id, intent_id = uuid4(), uuid4()
    received_at = datetime(2026, 12, 19, tzinfo=UTC)
    row = (
        review_id, "sslcommerz", "merchant-a", intent_id, "order-1", "validation-1",
        "transaction-1", "125.00", "BDT", received_at, 1, "pending", received_at,
        None, None, None, None, None,
    )
    connection = FakeConnection(list_rows=[row])
    client, principal = _setup(monkeypatch, connection)
    try:
        response = client.get("/operator/payment-gateway-risk-reviews")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == str(review_id)
    assert response.json()["items"][0]["status"] == "pending"
    assert connection.calls[0][1][0] == principal.tenant_id


def test_risk_review_request_requires_recent_mfa(monkeypatch):
    connection = FakeConnection()
    client, _principal = _setup(monkeypatch, connection, recent_mfa=False)
    try:
        response = client.post(
            f"/operator/payment-gateway-risk-reviews/{uuid4()}/request",
            headers=_headers(),
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 403
    assert not any("UPDATE payment_gateway_risk_reviews" in query for query, _ in connection.calls)


def test_risk_review_decision_rejects_same_requester(monkeypatch):
    user_id = str(uuid4())
    review_id = str(uuid4())
    connection = FakeConnection(decision_row=("approval_pending", user_id))
    client, _principal = _setup(monkeypatch, connection, user_id=user_id)
    try:
        response = client.post(
            f"/operator/payment-gateway-risk-reviews/{review_id}/decision",
            headers=_headers(),
            json={"decision": "cleared", "reason": "Evidence reviewed"},
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 409
    assert "different operator" in response.json()["detail"]
    assert not any("UPDATE payment_gateway_risk_reviews" in query for query, _ in connection.calls)


def test_distinct_operator_can_decide_and_audit_without_posting_ledger(monkeypatch):
    requester_id = str(uuid4())
    review_id = str(uuid4())
    connection = FakeConnection(
        decision_row=("approval_pending", requester_id),
        update_row=(review_id,),
    )
    client, principal = _setup(monkeypatch, connection)
    try:
        response = client.post(
            f"/operator/payment-gateway-risk-reviews/{review_id}/decision",
            headers=_headers(),
            json={"decision": "cleared", "reason": "Provider evidence independently checked"},
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json() == {
        "id": review_id, "status": "cleared", "ledger_posted": False,
    }
    audit = next(
        (query, params) for query, params in connection.calls
        if "INSERT INTO operator_audit_events" in query
    )
    assert audit[1][1] == principal.tenant_id
    assert audit[1][2] == principal.user_id
    assert audit[1][3] == "billing.payment_gateway.risk_review.cleared"


def test_risk_review_notification_enqueue_is_deduplicated_per_recipient(monkeypatch):
    from isp_radius.api.payment_gateway_accounts import _enqueue_risk_review_notifications

    queued = []
    monkeypatch.setattr(
        "isp_radius.api.payment_gateway_accounts.enqueue_operator_security_notification",
        lambda connection, **kwargs: queued.append(kwargs) or True,
    )
    review_id = str(uuid4())
    recipients = [str(uuid4()), str(uuid4())]
    _enqueue_risk_review_notifications(
        object(),
        tenant_id=str(uuid4()),
        review_id=review_id,
        event_type="billing.risk_review.requested",
        recipient_ids=[recipients[0], recipients[1], recipients[0]],
    )
    assert len(queued) == 2
    assert {item["recipient_user_id"] for item in queued} == set(recipients)
    assert all(item["payload"] == {"risk_review_id": review_id} for item in queued)
    assert len({item["dedupe_key"] for item in queued}) == 2
