from contextlib import nullcontext
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.subscriber_portal_auth import create_subscriber_portal_auth_router


class FakeConnection:
    def transaction(self):
        return nullcontext()


def _client(monkeypatch):
    connection = FakeConnection()

    def database_dependency():
        yield connection

    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth._login_pepper",
        lambda: b"p" * 32,
    )
    app = FastAPI()
    app.include_router(
        create_subscriber_portal_auth_router(
            database_dependency=database_dependency,
            origin_guard=lambda *_args, **_kwargs: None,
            key_provider_factory=lambda: object(),
        )
    )
    return TestClient(app), connection


def test_unknown_subscriber_gets_the_same_generic_challenge_response(monkeypatch):
    client, _connection = _client(monkeypatch)
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.find_active_subscriber_portal_identity_by_username",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.create_subscriber_portal_login_challenge",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not enqueue")),
    )
    response = client.post(
        "/subscriber-portal/login/challenge",
        json={"tenant_slug": "example-isp", "username": "unknown"},
        headers={"Origin": "https://portal.example.test"},
    )
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "challenge_requested"
    assert body["challenge_id"]
    assert "If the account is eligible" in body["message"]
    assert "unknown" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_eligible_subscriber_challenge_uses_verified_identity_and_encrypted_payload(monkeypatch):
    client, _connection = _client(monkeypatch)
    identity = {
        "id": str(uuid4()),
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "channel": "email",
        "contact_version": 7,
    }
    observed = {}

    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.find_active_subscriber_portal_identity_by_username",
        lambda *_args, **_kwargs: identity,
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.generate_subscriber_portal_code",
        lambda: "12345678",
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.hash_subscriber_portal_code",
        lambda code, **kwargs: observed.update({"code": code, **kwargs}) or "a" * 64,
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.encrypt_contact_verification_code",
        lambda code, **kwargs: observed.update({"encrypted_code": True, **kwargs}) or object(),
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.create_subscriber_portal_login_challenge",
        lambda _connection, **kwargs: observed.update(kwargs),
    )
    response = client.post(
        "/subscriber-portal/login/challenge",
        json={"tenant_slug": "example-isp", "username": "subscriber-001"},
        headers={"Origin": "https://portal.example.test"},
    )
    assert response.status_code == 202
    assert observed["code"] == "12345678"
    assert observed["identity"] == identity
    assert observed["encrypted_code"] is not True
    assert observed["expires_at"] is not None
    assert observed["challenge_id"] == response.json()["challenge_id"]
    assert "12345678" not in response.text
    assert "subscriber-001" not in response.text


def test_successful_verification_sets_separate_session_and_csrf_cookies(monkeypatch):
    client, _connection = _client(monkeypatch)
    challenge_id = str(uuid4())
    observed = {}

    def consume(_connection, **kwargs):
        observed.update(kwargs)
        return {"status": "authenticated"}

    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.consume_subscriber_portal_login_challenge",
        consume,
    )
    response = client.post(
        "/subscriber-portal/login/verify",
        json={"challenge_id": challenge_id, "code": "12345678"},
        headers={"Origin": "https://portal.example.test"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "authenticated"
    assert "subscriber_portal_session" in response.cookies
    assert "subscriber_portal_csrf" in response.cookies
    assert observed["challenge_id"] == challenge_id
    assert observed["code"] == "12345678"
    assert "12345678" not in response.text
