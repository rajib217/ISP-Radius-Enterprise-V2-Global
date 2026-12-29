from contextlib import nullcontext
from uuid import uuid4

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from isp_radius.api.app import (
    _database_connection,
    _operator_principal_dependency,
    app,
)
from isp_radius.security.operator_auth import hash_token


class FakeConnection:
    def transaction(self):
        return nullcontext()


def _client(monkeypatch, rows):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "false")
    monkeypatch.setenv("OPERATOR_COOKIE_SECURE", "false")
    monkeypatch.setenv("OPERATOR_ALLOWED_ORIGINS", "http://testserver")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    monkeypatch.setattr("isp_radius.api.app.find_operator_memberships", lambda *_a, **_k: rows)
    monkeypatch.setattr("isp_radius.api.app.operator_login_rate_limited", lambda *_a, **_k: False)
    monkeypatch.setattr("isp_radius.api.app.record_operator_login_failure", lambda *_a, **_k: None)
    monkeypatch.setattr("isp_radius.api.app.clear_operator_login_failures", lambda *_a, **_k: None)
    monkeypatch.setattr("isp_radius.api.app.insert_operator_audit_event", lambda *_a, **_k: "audit-id")
    monkeypatch.setattr("isp_radius.api.app.create_operator_session", lambda *_a, **_k: "session-id")
    monkeypatch.setattr("isp_radius.api.app.list_active_operator_webauthn_credential_ids", lambda *_a, **_k: ())
    monkeypatch.setattr("isp_radius.api.app.find_active_operator_totp_factor", lambda *_a, **_k: None)
    monkeypatch.setattr("isp_radius.api.app.has_available_operator_recovery_codes", lambda *_a, **_k: False)
    monkeypatch.setattr("isp_radius.api.app.revoke_operator_mfa_challenges", lambda *_a, **_k: 0)
    return TestClient(app), connection


def test_operator_login_issues_http_only_session_and_csrf_cookies(monkeypatch):
    user_id, tenant_id = str(uuid4()), str(uuid4())
    password_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash("correct-password")
    client, _ = _client(monkeypatch, [(user_id, "operator@example.com", password_hash, "active", tenant_id, "viewer", "active")])
    try:
        response = client.post(
            "/operator/login",
            headers={"Origin": "http://testserver"},
            json={"email": "Operator@Example.com", "password": "correct-password"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["operator"]["tenant_id"] == tenant_id
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(value for value in cookies if value.startswith("operator_session="))
    csrf_cookie = next(value for value in cookies if value.startswith("operator_csrf="))
    assert "httponly" in session_cookie.lower()
    assert "samesite=lax" in session_cookie.lower()
    assert "httponly" not in csrf_cookie.lower()
    assert "samesite=lax" in csrf_cookie.lower()


def test_operator_login_requires_tenant_selection_for_multi_tenant_user(monkeypatch):
    user_id = str(uuid4())
    tenant_a, tenant_b = str(uuid4()), str(uuid4())
    password_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash("correct-password")
    rows = [
        (user_id, "operator@example.com", password_hash, "active", tenant_a, "viewer", "active"),
        (user_id, "operator@example.com", password_hash, "active", tenant_b, "billing", "active"),
    ]
    client, _ = _client(monkeypatch, rows)
    try:
        response = client.post(
            "/operator/login",
            headers={"Origin": "http://testserver"},
            json={"email": "operator@example.com", "password": "correct-password"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert {item["tenant_id"] for item in response.json()["detail"]["tenants"]} == {tenant_a, tenant_b}


def test_operator_login_rejects_untrusted_origin(monkeypatch):
    user_id, tenant_id = str(uuid4()), str(uuid4())
    password_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash("correct-password")
    client, _ = _client(monkeypatch, [(user_id, "operator@example.com", password_hash, "active", tenant_id, "viewer", "active")])
    try:
        response = client.post(
            "/operator/login",
            headers={"Origin": "https://attacker.example"},
            json={"email": "operator@example.com", "password": "correct-password"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403


def test_operator_session_and_logout_enforce_csrf_and_revoke(monkeypatch):
    user_id, tenant_id = str(uuid4()), str(uuid4())
    csrf = "test-csrf-token-value"
    session_token = "test-session-token-value"
    password_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash("correct-password")
    rows = [(user_id, "operator@example.com", password_hash, "active", tenant_id, "viewer", "active")]
    client, _ = _client(monkeypatch, rows)
    monkeypatch.setattr(
        "isp_radius.api.app.resolve_operator_session",
        lambda *_a, **_k: ("session-id", user_id, "operator@example.com", tenant_id, "viewer", hash_token(csrf)),
    )
    revoked = []
    monkeypatch.setattr(
        "isp_radius.api.app.revoke_operator_session",
        lambda *_a, **_k: revoked.append(True) or ("session-id", tenant_id, user_id),
    )
    try:
        client.cookies.set("operator_session", session_token)
        client.cookies.set("operator_csrf", csrf)
        session = client.get("/operator/session")
        bad_logout = client.post(
            "/operator/logout", headers={"Origin": "http://testserver", "X-CSRF-Token": "wrong"}
        )
        logout = client.post(
            "/operator/logout", headers={"Origin": "http://testserver", "X-CSRF-Token": csrf}
        )
    finally:
        app.dependency_overrides.clear()

    assert session.status_code == 200
    assert "sessions:read" in session.json()["permissions"]
    assert bad_logout.status_code == 403
    assert logout.status_code == 204
    assert revoked == [True]


def test_operator_monitoring_bff_derives_tenant_and_checks_read_permission(monkeypatch):
    user_id, tenant_id = str(uuid4()), str(uuid4())
    csrf = "bff-csrf-token"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "false")
    monkeypatch.setenv("OPERATOR_COOKIE_SECURE", "false")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    monkeypatch.setattr(
        "isp_radius.api.app.resolve_operator_session",
        lambda *_a, **_k: ("session-id", user_id, "viewer@example.com", tenant_id, "viewer", hash_token(csrf)),
    )
    observed = {}

    def fake_list(_connection, **kwargs):
        observed.update(kwargs)
        return [{"id": "session-1", "state": "online"}]

    monkeypatch.setattr("isp_radius.api.app.list_subscriber_sessions", fake_list)
    client = TestClient(app)
    try:
        client.cookies.set("operator_session", "valid-session-cookie")
        response = client.get("/operator/monitoring/sessions?state=online&limit=25")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["items"] == [{"id": "session-1", "state": "online"}]
    assert observed["tenant_id"] == tenant_id
    assert observed["state"] == "online"
    assert observed["limit"] == 25


def test_operator_monitoring_bff_denies_role_without_sessions_read(monkeypatch):
    user_id, tenant_id = str(uuid4()), str(uuid4())
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "false")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    monkeypatch.setattr(
        "isp_radius.api.app.resolve_operator_session",
        lambda *_a, **_k: ("session-id", user_id, "billing@example.com", tenant_id, "billing", hash_token("csrf")),
    )
    repository_called = False

    def fake_list(*_a, **_k):
        nonlocal repository_called
        repository_called = True
        return []

    monkeypatch.setattr("isp_radius.api.app.list_subscriber_sessions", fake_list)
    client = TestClient(app)
    try:
        client.cookies.set("operator_session", "valid-session-cookie")
        response = client.get("/operator/monitoring/sessions")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert repository_called is False


def test_operator_monitoring_bff_rejects_missing_session_before_session_lookup(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    lookup_called = False

    def fake_resolve(*_a, **_k):
        nonlocal lookup_called
        lookup_called = True

    monkeypatch.setattr("isp_radius.api.app.resolve_operator_session", fake_resolve)
    client = TestClient(app)
    try:
        response = client.get("/operator/monitoring/sessions")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 401
    assert lookup_called is False



def test_security_headers_are_present_and_hsts_requires_https(monkeypatch):
    http_client = TestClient(app)
    http_response = http_client.get("/health/live")
    assert http_response.status_code == 200
    assert http_response.headers["x-content-type-options"] == "nosniff"
    assert http_response.headers["x-frame-options"] == "DENY"
    assert http_response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "default-src 'none'" in http_response.headers["content-security-policy"]
    assert "strict-transport-security" not in http_response.headers

    https_client = TestClient(app, base_url="https://testserver")
    https_response = https_client.get("/health/live")
    assert https_response.headers["strict-transport-security"] == (
        "max-age=31536000; includeSubDomains"
    )


def test_operator_responses_are_not_cacheable(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    client = TestClient(app)
    try:
        response = client.get("/operator/session")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


def test_operator_monitoring_summary_denies_role_without_permission(monkeypatch):
    user_id, tenant_id = str(uuid4()), str(uuid4())
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "false")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    monkeypatch.setattr(
        "isp_radius.api.app.resolve_operator_session",
        lambda *_a, **_k: (
            "session-id", user_id, "billing@example.com", tenant_id, "billing",
            hash_token("csrf"),
        ),
    )
    repository_called = False

    def fake_summary(*_a, **_k):
        nonlocal repository_called
        repository_called = True
        return {}

    monkeypatch.setattr("isp_radius.api.app.get_subscriber_session_summary", fake_summary)
    client = TestClient(app)
    try:
        client.cookies.set("operator_session", "valid-session-cookie")
        response = client.get("/operator/monitoring/sessions/summary")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert repository_called is False



def test_webauthn_registration_options_require_password_reauth_and_return_browser_options(monkeypatch):
    import base64
    import json

    from isp_radius.api.app import _operator_principal_dependency
    from isp_radius.security.operator_auth import OperatorPrincipal

    user_id, tenant_id = str(uuid4()), str(uuid4())
    csrf = "csrf-token-for-webauthn"
    principal = OperatorPrincipal(
        user_id=user_id, email="operator@example.com", tenant_id=tenant_id,
        role="owner", session_id="session-id", csrf_token_hash=hash_token(csrf),
    )
    client, _ = _client(monkeypatch, [])
    app.dependency_overrides[_operator_principal_dependency] = lambda: principal
    monkeypatch.setenv("OPERATOR_ALLOWED_ORIGINS", "http://localhost")
    monkeypatch.setenv("OPERATOR_ALLOWED_ORIGINS", "http://localhost")
    monkeypatch.setenv("OPERATOR_WEBAUTHN_RP_ID", "localhost")
    monkeypatch.setattr("isp_radius.api.app.find_operator_password_hash", lambda *_a, **_k: ("hashed", "active"))
    monkeypatch.setattr("isp_radius.api.app.verify_operator_password", lambda *_a, **_k: True)
    monkeypatch.setattr("isp_radius.api.app.generate_webauthn_challenge", lambda: b"x" * 32)
    monkeypatch.setattr("isp_radius.api.app.list_active_operator_webauthn_credential_ids", lambda *_a, **_k: ())
    monkeypatch.setattr(
        "isp_radius.api.app.generate_registration_options_json",
        lambda **_k: json.dumps({"challenge": base64.urlsafe_b64encode(b"x" * 32).decode().rstrip("=")}),
    )
    stored = []
    monkeypatch.setattr("isp_radius.api.app.create_operator_mfa_challenge", lambda *_a, **kw: stored.append(kw) or "challenge-id")
    try:
        client.cookies.set("operator_session", "session-cookie")
        client.cookies.set("operator_csrf", csrf)
        response = client.post(
            "/operator/webauthn/register/options",
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
            json={"password": "current-password"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["publicKey"]["challenge"].startswith("eHh4")
    assert stored[0]["user_id"] == user_id
    assert stored[0]["method"] == "webauthn"
    assert stored[0]["origin"] == "http://localhost"
    assert stored[0]["rp_id"] == "localhost"


def test_webauthn_registration_verification_consumes_challenge_and_persists_public_key(monkeypatch):
    import base64

    from isp_radius.api.app import _operator_principal_dependency
    from isp_radius.security.operator_auth import OperatorPrincipal
    from isp_radius.security.webauthn import VerifiedRegistration

    user_id, tenant_id = str(uuid4()), str(uuid4())
    csrf = "csrf-token-for-webauthn"
    challenge = b"y" * 32
    challenge_text = base64.urlsafe_b64encode(challenge).decode().rstrip("=")
    principal = OperatorPrincipal(
        user_id=user_id, email="operator@example.com", tenant_id=tenant_id,
        role="owner", session_id="session-id", csrf_token_hash=hash_token(csrf),
    )
    client, _ = _client(monkeypatch, [])
    app.dependency_overrides[_operator_principal_dependency] = lambda: principal
    monkeypatch.setenv("OPERATOR_ALLOWED_ORIGINS", "http://localhost")
    monkeypatch.setenv("OPERATOR_WEBAUTHN_RP_ID", "localhost")
    monkeypatch.setattr(
        "isp_radius.api.app.find_pending_operator_mfa_challenge",
        lambda *_a, **_k: ("challenge-id", user_id),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.verify_webauthn_registration",
        lambda **_k: VerifiedRegistration(b"credential-id", b"public-key", 0, "single_device", False),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.consume_operator_mfa_challenge",
        lambda *_a, **_k: ("challenge-id", user_id),
    )
    persisted = []
    monkeypatch.setattr(
        "isp_radius.api.app.create_operator_webauthn_credential",
        lambda *_a, **kw: persisted.append(kw) or "credential-row",
    )
    try:
        client.cookies.set("operator_session", "session-cookie")
        client.cookies.set("operator_csrf", csrf)
        response = client.post(
            "/operator/webauthn/register/verify",
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
            json={
                "challenge": challenge_text,
                "credential": {"id": "browser-id", "response": {"transports": ["internal"]}},
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["status"] == "registered"
    assert persisted[0]["user_id"] == user_id
    assert persisted[0]["credential_id"] == b"credential-id"
    assert persisted[0]["public_key"] == b"public-key"
    assert persisted[0]["transports"] == ["internal"]


def test_operator_login_with_registered_passkey_returns_challenge_without_session(monkeypatch):
    import base64
    import json

    user_id, tenant_id = str(uuid4()), str(uuid4())
    password_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash("correct-password")
    client, _ = _client(
        monkeypatch,
        [(user_id, "operator@example.com", password_hash, "active", tenant_id, "viewer", "active")],
    )
    monkeypatch.setenv("OPERATOR_WEBAUTHN_RP_ID", "testserver")
    monkeypatch.setattr(
        "isp_radius.api.app.list_active_operator_webauthn_credential_ids",
        lambda *_a, **_k: (b"registered-credential",),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.find_active_operator_totp_factor",
        lambda *_a, **_k: ("factor-id", user_id, b"cipher", b"n" * 12, b"wrapped", "kms-key"),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.generate_authentication_options_json",
        lambda **kwargs: json.dumps({
            "challenge": base64.urlsafe_b64encode(kwargs["challenge"]).rstrip(b"=").decode("ascii"),
            "rpId": kwargs["rp_id"],
        }),
    )
    persisted = []
    monkeypatch.setattr(
        "isp_radius.api.app.create_operator_login_mfa_challenge",
        lambda *_a, **kwargs: persisted.append(kwargs) or "challenge-row",
    )
    created_sessions = []
    monkeypatch.setattr(
        "isp_radius.api.app.create_operator_session",
        lambda *_a, **_k: created_sessions.append(True) or "session-id",
    )
    try:
        response = client.post(
            "/operator/login",
            headers={"Origin": "http://testserver"},
            json={"email": "operator@example.com", "password": "correct-password"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["mfa_required"] is True
    assert response.json()["method"] == "webauthn"
    assert response.json()["publicKey"]["rpId"] == "testserver"
    assert response.json()["totp_fallback"]["method"] == "totp"
    assert persisted[0]["tenant_id"] == tenant_id
    assert persisted[1]["method"] == "totp"
    assert created_sessions == []
    assert response.headers.get_list("set-cookie") == []


def test_operator_login_webauthn_verify_issues_session_only_after_assertion(monkeypatch):
    import base64
    from types import SimpleNamespace

    user_id, tenant_id = str(uuid4()), str(uuid4())
    client, _ = _client(monkeypatch, [])
    monkeypatch.setenv("OPERATOR_WEBAUTHN_RP_ID", "testserver")
    challenge = b"c" * 32
    encoded_challenge = base64.urlsafe_b64encode(challenge).rstrip(b"=").decode("ascii")
    encoded_credential = base64.urlsafe_b64encode(b"registered-credential").rstrip(b"=").decode("ascii")
    monkeypatch.setattr(
        "isp_radius.api.app.find_pending_operator_login_mfa_challenge",
        lambda *_a, **_k: ("challenge-row", user_id, tenant_id),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.find_active_operator_webauthn_credential",
        lambda *_a, **_k: ("credential-row", user_id, b"public-key", 0, False, False),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.verify_webauthn_authentication",
        lambda **_kwargs: SimpleNamespace(
            new_sign_count=0, device_type="single_device", backed_up=False, user_verified=True,
        ),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.consume_operator_login_mfa_challenge",
        lambda *_a, **_k: ("challenge-row", user_id, tenant_id),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.update_operator_webauthn_credential_after_assertion",
        lambda *_a, **_k: True,
    )
    monkeypatch.setattr(
        "isp_radius.api.app.find_operator_tenant_membership",
        lambda *_a, **_k: ("operator@example.com", "viewer"),
    )
    try:
        response = client.post(
            "/operator/login/webauthn/verify",
            headers={"Origin": "http://testserver"},
            json={
                "challenge": encoded_challenge,
                "credential": {"id": encoded_credential, "rawId": encoded_credential, "response": {}},
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["operator"]["tenant_id"] == tenant_id
    cookies = response.headers.get_list("set-cookie")
    assert any(value.startswith("operator_session=") and "httponly" in value.lower() for value in cookies)
    assert any(value.startswith("operator_csrf=") for value in cookies)


def test_operator_login_with_totp_factor_returns_challenge_without_session(monkeypatch):
    import base64

    user_id, tenant_id = str(uuid4()), str(uuid4())
    password_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash("correct-password")
    client, _ = _client(
        monkeypatch,
        [(user_id, "operator@example.com", password_hash, "active", tenant_id, "viewer", "active")],
    )
    monkeypatch.setenv("OPERATOR_WEBAUTHN_RP_ID", "testserver")
    monkeypatch.setattr(
        "isp_radius.api.app.find_active_operator_totp_factor",
        lambda *_a, **_k: ("factor-id", user_id, b"cipher", b"n" * 12, b"wrapped", "kms-key"),
    )
    challenges = []
    monkeypatch.setattr(
        "isp_radius.api.app.create_operator_login_mfa_challenge",
        lambda *_a, **kwargs: challenges.append(kwargs) or "challenge-id",
    )
    sessions = []
    monkeypatch.setattr(
        "isp_radius.api.app.create_operator_session",
        lambda *_a, **_k: sessions.append(True) or "session-id",
    )
    try:
        response = client.post(
            "/operator/login",
            headers={"Origin": "http://testserver"},
            json={"email": "operator@example.com", "password": "correct-password"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["mfa_required"] is True
    assert response.json()["method"] == "totp"
    assert len(base64.urlsafe_b64decode(response.json()["challenge"] + "==")) == 32
    assert challenges[0]["method"] == "totp"
    assert challenges[0]["tenant_id"] == tenant_id
    assert sessions == []
    assert response.headers.get_list("set-cookie") == []


def test_operator_totp_login_issues_session_after_replay_safe_verification(monkeypatch):
    import base64

    user_id, tenant_id = str(uuid4()), str(uuid4())
    client, _ = _client(monkeypatch, [])
    monkeypatch.setenv("OPERATOR_WEBAUTHN_RP_ID", "testserver")
    challenge = b"t" * 32
    encoded = base64.urlsafe_b64encode(challenge).rstrip(b"=").decode("ascii")
    factor = ("factor-id", user_id, b"cipher", b"n" * 12, b"wrapped", "kms-key")
    monkeypatch.setattr(
        "isp_radius.api.app.find_pending_operator_login_mfa_challenge",
        lambda *_a, **_k: ("challenge-id", user_id, tenant_id),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.find_active_operator_totp_factor",
        lambda *_a, **_k: factor,
    )
    monkeypatch.setattr("isp_radius.api.app.decrypt_totp_secret", lambda *_a, **_k: "SECRET")
    monkeypatch.setattr("isp_radius.api.app.verify_totp", lambda *_a, **_k: 1234)
    monkeypatch.setattr("isp_radius.api.app._operator_totp_key_provider", lambda *_a: object())
    monkeypatch.setattr("isp_radius.api.app.accept_operator_totp_step", lambda *_a, **_k: True)
    monkeypatch.setattr(
        "isp_radius.api.app.consume_operator_login_mfa_challenge",
        lambda *_a, **_k: ("challenge-id", user_id, tenant_id),
    )
    monkeypatch.setattr(
        "isp_radius.api.app.find_operator_tenant_membership",
        lambda *_a, **_k: ("operator@example.com", "viewer"),
    )
    try:
        response = client.post(
            "/operator/login/totp/verify",
            headers={"Origin": "http://testserver"},
            json={"challenge": encoded, "code": "123456"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["operator"]["tenant_id"] == tenant_id
    cookies = response.headers.get_list("set-cookie")
    assert any(value.startswith("operator_session=") and "httponly" in value.lower() for value in cookies)
    assert any(value.startswith("operator_csrf=") for value in cookies)


def test_production_login_without_mfa_factor_is_denied_without_session(monkeypatch):
    user_id, tenant_id = str(uuid4()), str(uuid4())
    password_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash("correct-password")
    client, _ = _client(
        monkeypatch,
        [(user_id, "operator@example.com", password_hash, "active", tenant_id, "owner", "active")],
    )
    monkeypatch.setenv("APP_ENV", "production")
    app.state.db_pool = object()
    monkeypatch.setattr(
        "isp_radius.api.app._consume_api_rate_limit_from_pool",
        lambda *_args, **_kwargs: (True, 19, 300),
    )
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "true")
    monkeypatch.setenv("OPERATOR_COOKIE_SECURE", "true")
    sessions = []
    audits = []
    monkeypatch.setattr(
        "isp_radius.api.app.create_operator_session",
        lambda *_a, **_k: sessions.append(True) or "session-id",
    )
    monkeypatch.setattr(
        "isp_radius.api.app.insert_operator_audit_event",
        lambda *_a, **kwargs: audits.append(kwargs) or "audit-id",
    )
    try:
        response = client.post(
            "/operator/login",
            headers={"Origin": "http://testserver"},
            json={"email": "operator@example.com", "password": "correct-password"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert response.json()["detail"]["enrollment_required"] is True
    assert sessions == []
    assert any(item["action"] == "auth.login.mfa_enrollment_required" for item in audits)
    assert response.headers.get_list("set-cookie") == []


def test_mfa_policy_cannot_be_disabled_in_production(monkeypatch):
    from fastapi import HTTPException

    from isp_radius.api.app import _operator_mfa_enforced

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "false")
    with pytest.raises(HTTPException) as exc:
        _operator_mfa_enforced()
    assert exc.value.status_code == 503


def test_production_rejects_legacy_session_without_mfa_verification(monkeypatch):
    user_id, tenant_id = str(uuid4()), str(uuid4())
    client, _ = _client(monkeypatch, [])
    monkeypatch.setenv("APP_ENV", "production")
    app.state.db_pool = object()
    monkeypatch.setattr(
        "isp_radius.api.app._consume_api_rate_limit_from_pool",
        lambda *_args, **_kwargs: (True, 19, 300),
    )
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "true")
    csrf = "legacy-session-csrf"
    monkeypatch.setattr(
        "isp_radius.api.app.resolve_operator_session",
        lambda *_a, **_k: (
            "session-id", user_id, "legacy@example.test", tenant_id,
            "owner", hash_token(csrf), None,
        ),
    )
    client.cookies.set("operator_session", "legacy-session-token")
    client.cookies.set("operator_csrf", csrf)
    try:
        response = client.get("/operator/session")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 401
    assert response.json()["detail"] == "MFA verification is required for this session"



def test_notification_dead_letter_listing_is_tenant_scoped_and_mfa_gated(monkeypatch):
    from datetime import UTC, datetime

    from isp_radius.api.app import _operator_principal_dependency
    from isp_radius.security.operator_auth import OperatorPrincipal

    client, _ = _client(monkeypatch, [])
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="admin@example.test", tenant_id=str(uuid4()),
        role="admin", session_id=str(uuid4()), csrf_token_hash=hash_token("csrf-value"),
    )
    app.dependency_overrides[_operator_principal_dependency] = lambda: principal
    monkeypatch.setattr(
        "isp_radius.api.app.operator_session_recently_mfa_verified",
        lambda *_a, **_k: True,
    )
    monkeypatch.setattr(
        "isp_radius.api.app.list_operator_notification_dead_letters",
        lambda *_a, **_k: [(
            str(uuid4()), "mfa.factor_reset.requested", "user@example.test", 8,
            "smtp_permanent_failure", datetime.now(UTC), 0, None,
        )],
    )
    try:
        response = client.get("/operator/notifications/dead-letter")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["event_type"] == "mfa.factor_reset.requested"
    assert item["attempts"] == 8
    assert "payload" not in item


def test_notification_dead_letter_replay_requires_csrf_mfa_and_password(monkeypatch):
    from isp_radius.api.app import _operator_principal_dependency
    from isp_radius.security.operator_auth import OperatorPrincipal

    client, _ = _client(monkeypatch, [])
    password_hash = PasswordHasher(
        time_cost=1, memory_cost=8192, parallelism=1,
    ).hash("strong-admin-password")
    csrf = "notification-replay-csrf"
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="admin@example.test", tenant_id=str(uuid4()),
        role="owner", session_id=str(uuid4()), csrf_token_hash=hash_token(csrf),
    )
    app.dependency_overrides[_operator_principal_dependency] = lambda: principal
    monkeypatch.setattr(
        "isp_radius.api.app.operator_session_recently_mfa_verified",
        lambda *_a, **_k: True,
    )
    monkeypatch.setattr(
        "isp_radius.api.app.find_operator_password_hash",
        lambda *_a, **_k: (password_hash, "active"),
    )
    replayed = []
    monkeypatch.setattr(
        "isp_radius.api.app.replay_operator_security_notification",
        lambda *_a, **kwargs: replayed.append(kwargs) or 1,
    )
    audits = []
    monkeypatch.setattr(
        "isp_radius.api.app.insert_operator_audit_event",
        lambda *_a, **kwargs: audits.append(kwargs) or "audit-id",
    )
    client.cookies.set("operator_csrf", csrf)
    try:
        response = client.post(
            f"/operator/notifications/{uuid4()}/replay",
            headers={
                "Origin": "http://testserver",
                "X-CSRF-Token": csrf,
            },
            json={"password": "strong-admin-password"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["status"] == "requeued"
    assert replayed[0]["tenant_id"] == principal.tenant_id
    assert replayed[0]["actor_user_id"] == principal.user_id
    assert audits[0]["action"] == "notification.dead_letter.replayed"



def test_notification_dashboard_is_tenant_scoped_and_requires_recent_mfa(monkeypatch):
    from isp_radius.api.app import _operator_principal_dependency
    from isp_radius.security.operator_auth import OperatorPrincipal

    client, _ = _client(monkeypatch, [])
    tenant_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="admin@example.test", tenant_id=tenant_id,
        role="admin", session_id=str(uuid4()), csrf_token_hash=hash_token("csrf-value"),
    )
    app.dependency_overrides[_operator_principal_dependency] = lambda: principal
    calls = []
    monkeypatch.setattr(
        "isp_radius.api.app.operator_session_recently_mfa_verified",
        lambda *_a, **_k: True,
    )
    monkeypatch.setattr(
        "isp_radius.api.app.get_operator_notification_dashboard",
        lambda *_a, **kwargs: calls.append(kwargs) or {
            "window_hours": 24,
            "queue": {"pending": 2, "processing": 1, "delivered_total": 40,
                      "dead_letter": 1, "failed": 0, "retry_waiting": 1,
                      "expired_processing_leases": 0},
            "pending_age_seconds": {"oldest": 60.0, "p50": 30.0, "p95": 55.0},
            "processing_oldest_age_seconds": 10.0,
            "window": {"delivered": 12, "delivered_after_retry": 2,
                       "dead_letter_created": 1},
            "delivered_by_hour": [],
            "generated_at": "2026-11-30T00:00:00+00:00",
        },
    )
    try:
        response = client.get("/operator/notifications/dashboard?window_hours=24")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["queue"]["pending"] == 2
    assert calls[0]["tenant_id"] == tenant_id
    assert calls[0]["window_hours"] == 24
    assert "payload" not in response.text


def test_operator_rbac_role_permissions_are_explicit_and_fail_closed():
    from isp_radius.security.operator_auth import permissions_for_role

    assert "*" in permissions_for_role("owner")
    assert permissions_for_role("admin") == frozenset({
        "mfa:self", "mfa:admin", "notifications:read", "notifications:replay",
        "sessions:read", "billing:read", "billing:refund:approve",
        "billing:gateway:risk_review", "subscribers:contacts:read",
        "subscribers:contacts:write",
    })
    assert "mfa:self" in permissions_for_role("operations")
    assert "mfa:self" in permissions_for_role("billing")
    assert "mfa:self" in permissions_for_role("support")
    assert "mfa:self" in permissions_for_role("viewer")
    assert "mfa:admin" not in permissions_for_role("viewer")
    assert "notifications:read" not in permissions_for_role("viewer")
    assert "future:dangerous_action" not in permissions_for_role("admin")
    assert permissions_for_role("unknown") == frozenset()


def test_notification_route_denies_viewer_before_repository_access(monkeypatch):
    from isp_radius.security.operator_auth import OperatorPrincipal

    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="viewer@example.test", tenant_id=str(uuid4()),
        role="viewer", session_id=str(uuid4()), csrf_token_hash=hash_token("csrf"),
    )
    client, _ = _client(monkeypatch, [])
    app.dependency_overrides[_operator_principal_dependency] = lambda: principal
    called = False

    def unexpected_repository(*_args, **_kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(
        "isp_radius.api.app.get_operator_notification_dashboard",
        unexpected_repository,
    )
    try:
        response = client.get("/operator/notifications/dashboard")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert called is False


def test_mfa_admin_route_denies_operations_role_before_mutation(monkeypatch):
    from isp_radius.security.operator_auth import OperatorPrincipal

    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="ops@example.test", tenant_id=str(uuid4()),
        role="operations", session_id=str(uuid4()), csrf_token_hash=hash_token("csrf"),
    )
    client, _ = _client(monkeypatch, [])
    app.dependency_overrides[_operator_principal_dependency] = lambda: principal
    called = False

    def unexpected_mutation(*_args, **_kwargs):
        nonlocal called
        called = True
        return "request-id"

    monkeypatch.setattr(
        "isp_radius.api.app.create_operator_factor_reset_request",
        unexpected_mutation,
    )
    try:
        response = client.post(
            "/operator/mfa/reset-requests",
            headers={"Origin": "http://testserver", "X-CSRF-Token": "csrf"},
            json={"target_user_id": str(uuid4()), "reason": "test"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert called is False



def test_operator_subscriber_directory_uses_session_tenant_and_read_permission(monkeypatch):
    user_id, tenant_id = str(uuid4()), str(uuid4())
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "false")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    monkeypatch.setattr(
        "isp_radius.api.app.resolve_operator_session",
        lambda *_a, **_k: (
            "session-id", user_id, "viewer@example.com", tenant_id, "viewer",
            hash_token("csrf"),
        ),
    )
    observed = {}

    def fake_directory(_connection, **kwargs):
        observed.update(kwargs)
        return {
            "items": [],
            "total": 0,
            "limit": kwargs["limit"],
            "offset": kwargs["offset"],
            "has_more": False,
        }

    monkeypatch.setattr("isp_radius.api.app.list_subscriber_directory", fake_directory)
    client = TestClient(app)
    try:
        client.cookies.set("operator_session", "valid-session-cookie")
        response = client.get(
            "/operator/subscribers?status=active&search=abc&limit=25&offset=50&tenant_id="
            + str(uuid4())
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["total"] == 0
    assert observed["tenant_id"] == tenant_id
    assert observed["status"] == "active"
    assert observed["search"] == "abc"
    assert observed["limit"] == 25
    assert observed["offset"] == 50


def test_operator_subscriber_directory_denies_role_without_subscribers_read(monkeypatch):
    user_id, tenant_id = str(uuid4()), str(uuid4())
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "false")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    monkeypatch.setattr(
        "isp_radius.api.app.resolve_operator_session",
        lambda *_a, **_k: (
            "session-id", user_id, "operations@example.com", tenant_id, "operations",
            hash_token("csrf"),
        ),
    )
    repository_called = False

    def fake_directory(*_a, **_k):
        nonlocal repository_called
        repository_called = True
        return {}

    monkeypatch.setattr("isp_radius.api.app.list_subscriber_directory", fake_directory)
    client = TestClient(app)
    try:
        client.cookies.set("operator_session", "valid-session-cookie")
        response = client.get("/operator/subscribers")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert repository_called is False

def test_operator_subscriber_detail_derives_tenant_and_returns_read_only_audit(monkeypatch):
    user_id, tenant_id, subscriber_id = str(uuid4()), str(uuid4()), str(uuid4())
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "false")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    monkeypatch.setattr(
        "isp_radius.api.app.resolve_operator_session",
        lambda *_a, **_k: (
            "session-id", user_id, "viewer@example.com", tenant_id, "viewer",
            hash_token("csrf"),
        ),
    )
    observed = {}

    def fake_detail(_connection, **kwargs):
        observed.update(kwargs)
        return {
            "subscriber": {"id": subscriber_id, "username": "test-user"},
            "service_plan": {"code": "HOME-50"},
            "audit_events": [{"action": "subscriber.contact_profile.updated"}],
            "audit_limit": kwargs["event_limit"],
            "audit_offset": kwargs["event_offset"],
            "audit_has_more": False,
        }

    monkeypatch.setattr("isp_radius.api.app.get_subscriber_detail", fake_detail)
    client = TestClient(app)
    try:
        client.cookies.set("operator_session", "valid-session-cookie")
        response = client.get(
            f"/operator/subscribers/{subscriber_id}?event_limit=10&event_offset=20"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["audit_events"][0]["action"] == "subscriber.contact_profile.updated"
    assert observed == {
        "tenant_id": tenant_id,
        "subscriber_id": subscriber_id,
        "event_limit": 10,
        "event_offset": 20,
    }


def test_operator_subscriber_detail_denies_role_without_subscribers_read(monkeypatch):
    user_id, tenant_id, subscriber_id = str(uuid4()), str(uuid4()), str(uuid4())
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "false")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    monkeypatch.setattr(
        "isp_radius.api.app.resolve_operator_session",
        lambda *_a, **_k: (
            "session-id", user_id, "operations@example.com", tenant_id, "operations",
            hash_token("csrf"),
        ),
    )
    repository_called = False

    def fake_detail(*_args, **_kwargs):
        nonlocal repository_called
        repository_called = True
        return {}

    monkeypatch.setattr("isp_radius.api.app.get_subscriber_detail", fake_detail)
    client = TestClient(app)
    try:
        client.cookies.set("operator_session", "valid-session-cookie")
        response = client.get(f"/operator/subscribers/{subscriber_id}")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert repository_called is False

def test_operator_subscriber_billing_history_derives_tenant_and_checks_billing_read(monkeypatch):
    user_id, tenant_id, subscriber_id = str(uuid4()), str(uuid4()), str(uuid4())
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "false")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    monkeypatch.setattr(
        "isp_radius.api.app.resolve_operator_session",
        lambda *_a, **_k: (
            "session-id", user_id, "viewer@example.com", tenant_id, "viewer",
            hash_token("csrf"),
        ),
    )
    observed = {}

    def fake_history(_connection, **kwargs):
        observed.update(kwargs)
        return {"items": [], "total": 0, "limit": kwargs["limit"],
                "offset": kwargs["offset"], "has_more": False}

    monkeypatch.setattr(
        "isp_radius.api.app.list_subscriber_billing_history", fake_history,
    )
    client = TestClient(app)
    try:
        client.cookies.set("operator_session", "valid-session-cookie")
        response = client.get(
            f"/operator/subscribers/{subscriber_id}/billing-history?limit=25&offset=50"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["total"] == 0
    assert observed == {
        "tenant_id": tenant_id, "subscriber_id": subscriber_id,
        "limit": 25, "offset": 50,
    }


def test_operator_subscriber_billing_history_denies_role_without_billing_read(monkeypatch):
    user_id, tenant_id, subscriber_id = str(uuid4()), str(uuid4()), str(uuid4())
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPERATOR_MFA_ENFORCED", "false")
    connection = FakeConnection()

    def override_connection():
        yield connection

    app.dependency_overrides[_database_connection] = override_connection
    monkeypatch.setattr(
        "isp_radius.api.app.resolve_operator_session",
        lambda *_a, **_k: (
            "session-id", user_id, "operations@example.com", tenant_id, "operations",
            hash_token("csrf"),
        ),
    )
    repository_called = False

    def fake_history(*_args, **_kwargs):
        nonlocal repository_called
        repository_called = True
        return {}

    monkeypatch.setattr(
        "isp_radius.api.app.list_subscriber_billing_history", fake_history,
    )
    client = TestClient(app)
    try:
        client.cookies.set("operator_session", "valid-session-cookie")
        response = client.get(f"/operator/subscribers/{subscriber_id}/billing-history")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert repository_called is False
