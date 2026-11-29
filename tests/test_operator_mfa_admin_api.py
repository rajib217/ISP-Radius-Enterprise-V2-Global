import base64
import json
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from isp_radius.api.app import (
    _database_connection,
    _operator_principal_dependency,
    _operator_provisioning_context_dependency,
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



def _setup_restricted_provisioning(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_COOKIE_SECURE", "false")
    monkeypatch.setenv("OPERATOR_ALLOWED_ORIGINS", "http://testserver")
    session_id, invitation_id, tenant_id, user_id = (
        str(uuid4()), str(uuid4()), str(uuid4()), str(uuid4())
    )
    context = (
        session_id, invitation_id, tenant_id, user_id, "operator@example.test", "admin",
    )
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    app.dependency_overrides[_operator_provisioning_context_dependency] = lambda: context
    monkeypatch.setattr(
        "isp_radius.api.app.insert_operator_audit_event",
        lambda *_args, **_kwargs: "audit-id",
    )
    return TestClient(app), context


def test_first_factor_passkey_options_are_bound_to_restricted_session(monkeypatch):
    client, context = _setup_restricted_provisioning(monkeypatch)
    raw_challenge = b"x" * 32
    challenge_b64 = base64.urlsafe_b64encode(raw_challenge).decode().rstrip("=")
    observed = {}
    monkeypatch.setattr("isp_radius.api.app._operator_webauthn_config",
                        lambda _request: ("https://console.example.test", "example.test"))
    monkeypatch.setattr("isp_radius.api.app.generate_webauthn_challenge",
                        lambda: raw_challenge)
    monkeypatch.setattr(
        "isp_radius.api.app.generate_registration_options_json",
        lambda **_kwargs: json.dumps({"challenge": challenge_b64}),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.list_active_operator_webauthn_credential_ids",
        lambda *_args, **_kwargs: (),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.create_operator_provisioning_webauthn_challenge",
        lambda _connection, **kwargs: observed.update(kwargs),
    )
    try:
        response = client.post(
            "/operator/mfa/provisioning/passkey/options",
            headers={"Origin": "http://testserver"},
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json()["restricted"] is True
    assert response.json()["allowed_methods"] == ["webauthn", "totp"]
    assert observed["session_id"] == context[0]
    assert observed["tenant_id"] == context[2]
    assert observed["user_id"] == context[3]
    assert observed["origin"] == "https://console.example.test"


def test_first_factor_passkey_verification_issues_mfa_verified_session(monkeypatch):
    client, context = _setup_restricted_provisioning(monkeypatch)
    raw_challenge = b"x" * 32
    challenge_b64 = base64.urlsafe_b64encode(raw_challenge).decode().rstrip("=")
    observed = {}
    monkeypatch.setattr("isp_radius.api.app._operator_webauthn_config",
                        lambda _request: ("https://console.example.test", "example.test"))
    monkeypatch.setattr(
        "isp_radius.api.app.find_pending_operator_provisioning_webauthn_challenge",
        lambda *_args, **kwargs: ("challenge-id",),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.verify_webauthn_registration",
        lambda **_kwargs: SimpleNamespace(
            credential_id=b"credential-id", credential_public_key=b"public-key",
            sign_count=0, device_type="single_device", backed_up=False,
        ),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.consume_operator_provisioning_webauthn_challenge",
        lambda *_args, **kwargs: True,
    )
    monkeypatch.setattr(
        "isp_radius.api.app.create_operator_webauthn_credential",
        lambda *_args, **kwargs: "credential-row-id",
    )
    monkeypatch.setattr(
        "isp_radius.api.app.find_operator_tenant_membership",
        lambda *_args, **kwargs: ("operator@example.test", "admin"),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.complete_operator_provisioning_session",
        lambda *_args, **kwargs: True,
    )
    monkeypatch.setattr("isp_radius.api.app.revoke_operator_mfa_challenges", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "isp_radius.api.app.create_operator_session",
        lambda _connection, **kwargs: observed.update(kwargs) or "normal-session-id",
    )
    try:
        response = client.post(
            "/operator/mfa/provisioning/passkey/verify",
            headers={"Origin": "http://testserver"},
            json={
                "challenge": challenge_b64,
                "credential": {
                    "id": "credential-id",
                    "response": {"transports": ["internal"]},
                },
            },
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json()["status"] == "enrolled"
    assert observed["user_id"] == context[3]
    assert observed["tenant_id"] == context[2]
    assert observed["mfa_verified_at"] is not None
    assert "operator_session" in response.cookies


def test_first_factor_passkey_verification_rejects_invalid_transports(monkeypatch):
    client, _context = _setup_restricted_provisioning(monkeypatch)
    raw_challenge = b"x" * 32
    challenge_b64 = base64.urlsafe_b64encode(raw_challenge).decode().rstrip("=")
    monkeypatch.setattr("isp_radius.api.app._operator_webauthn_config",
                        lambda _request: ("https://console.example.test", "example.test"))
    monkeypatch.setattr(
        "isp_radius.api.app.find_pending_operator_provisioning_webauthn_challenge",
        lambda *_args, **kwargs: ("challenge-id",),
    )
    try:
        response = client.post(
            "/operator/mfa/provisioning/passkey/verify",
            headers={"Origin": "http://testserver"},
            json={
                "challenge": challenge_b64,
                "credential": {"response": {"transports": ["invalid"]}},
            },
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 400
