from contextlib import nullcontext
from uuid import uuid4

from fastapi.testclient import TestClient

from isp_radius.api.app import (
    _database_connection,
    _operator_principal_dependency,
    app,
)
from isp_radius.security.operator_auth import OperatorPrincipal, hash_token


class FakeConnection:
    def transaction(self):
        return nullcontext()


def _setup(monkeypatch, role="admin", password_ok=True, recent_mfa=True):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_COOKIE_SECURE", "false")
    monkeypatch.setenv("OPERATOR_ALLOWED_ORIGINS", "http://testserver")
    tenant_id, user_id = str(uuid4()), str(uuid4())
    principal = OperatorPrincipal(
        session_id="session-id", user_id=user_id, email="admin@example.test",
        tenant_id=tenant_id, role=role, csrf_token_hash=hash_token("csrf"),
    )
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    app.dependency_overrides[_operator_principal_dependency] = lambda: principal
    client = TestClient(app)
    client.cookies.set("operator_csrf", "csrf")
    monkeypatch.setattr(
        "isp_radius.api.app.operator_session_recently_mfa_verified",
        lambda *_a, **_k: recent_mfa,
    )
    monkeypatch.setattr(
        "isp_radius.api.app.find_operator_password_hash",
        lambda *_a, **_k: ("password-hash", "active"),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.verify_operator_password",
        lambda *_a, **_k: password_ok,
    )
    monkeypatch.setattr(
        "isp_radius.api.app.insert_operator_audit_event",
        lambda *_a, **_k: "audit-id",
    )
    monkeypatch.setattr(
        "isp_radius.api.app.enqueue_operator_security_notification",
        lambda *_a, **_k: True,
    )
    return client, tenant_id


def test_invitation_revocation_requires_owner_or_admin(monkeypatch):
    client, _tenant = _setup(monkeypatch, role="viewer")
    try:
        response = client.post(
            f"/operator/mfa/provisioning-invitations/{uuid4()}/revoke",
            headers={"Origin": "http://testserver", "X-CSRF-Token": "csrf"},
            json={"password": "correct-password"},
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 403


def test_invitation_revocation_requires_recent_mfa(monkeypatch):
    client, _tenant = _setup(monkeypatch, recent_mfa=False)
    try:
        response = client.post(
            f"/operator/mfa/provisioning-invitations/{uuid4()}/revoke",
            headers={"Origin": "http://testserver", "X-CSRF-Token": "csrf"},
            json={"password": "correct-password"},
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 403


def test_invitation_revocation_requires_fresh_password(monkeypatch):
    client, _tenant = _setup(monkeypatch, password_ok=False)
    try:
        response = client.post(
            f"/operator/mfa/provisioning-invitations/{uuid4()}/revoke",
            headers={"Origin": "http://testserver", "X-CSRF-Token": "csrf"},
            json={"password": "wrong-password"},
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 401


def test_invitation_revocation_is_tenant_scoped_and_audited(monkeypatch):
    client, tenant_id = _setup(monkeypatch)
    observed = {}
    notification = {}
    monkeypatch.setattr(
        "isp_radius.api.app.enqueue_operator_security_notification",
        lambda _connection, **kwargs: notification.update(kwargs) or True,
    )
    monkeypatch.setattr(
        "isp_radius.api.app.revoke_operator_provisioning_invitation",
        lambda _connection, **kwargs: observed.update(kwargs) or "target-user-id",
    )
    try:
        response = client.post(
            f"/operator/mfa/provisioning-invitations/{uuid4()}/revoke",
            headers={"Origin": "http://testserver", "X-CSRF-Token": "csrf"},
            json={"password": "correct-password"},
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json()["status"] == "revoked"
    assert observed["tenant_id"] == tenant_id
    assert notification["event_type"] == "mfa.provisioning_invitation.revoked"
    assert notification["recipient_user_id"] == "target-user-id"


def test_privileged_invitation_approval_api_records_tenant_and_notifies(monkeypatch):
    client, tenant_id = _setup(monkeypatch)
    observed = {}
    monkeypatch.setattr(
        "isp_radius.api.app.approve_operator_provisioning_invitation",
        lambda _connection, **kwargs: observed.update(kwargs) or "privileged-target-id",
    )
    monkeypatch.setattr(
        "isp_radius.api.app.enqueue_operator_security_notification",
        lambda *_args, **_kwargs: True,
    )
    try:
        response = client.post(
            f"/operator/mfa/provisioning-invitations/{uuid4()}/approve",
            headers={"Origin": "http://testserver", "X-CSRF-Token": "csrf"},
            json={"password": "correct-password"},
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert observed["tenant_id"] == tenant_id


def test_pending_provisioning_approval_api_is_tenant_scoped(monkeypatch):
    client, tenant_id = _setup(monkeypatch)
    observed = {}
    monkeypatch.setattr(
        "isp_radius.api.app.list_operator_provisioning_approvals",
        lambda _connection, **kwargs: observed.update(kwargs) or [],
    )
    try:
        response = client.get("/operator/mfa/provisioning/pending-approvals")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json() == {"items": []}
    assert observed == {"tenant_id": tenant_id, "limit": 50}


def test_pending_provisioning_approval_api_rejects_staff_role(monkeypatch):
    client, _tenant = _setup(monkeypatch, role="viewer")
    try:
        response = client.get("/operator/mfa/provisioning/pending-approvals")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 403


def test_recovery_code_status_api_returns_only_remaining_count(monkeypatch):
    client, _tenant = _setup(monkeypatch, role="viewer")
    monkeypatch.setattr(
        "isp_radius.api.app.count_available_operator_recovery_codes",
        lambda *_args, **_kwargs: 4,
    )
    try:
        response = client.get("/operator/recovery-codes/status")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json() == {"remaining": 4}
