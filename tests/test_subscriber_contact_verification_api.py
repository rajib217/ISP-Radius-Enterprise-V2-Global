from contextlib import nullcontext
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.subscriber_contact_verification import (
    create_subscriber_contact_verification_router,
)
from isp_radius.security.operator_auth import OperatorPrincipal


class FakeConnection:
    def transaction(self):
        return nullcontext()

    def execute(self, *_args, **_kwargs):
        return type("Result", (), {"rowcount": 1, "fetchone": lambda self: None})()


def _client(monkeypatch):
    tenant_id = str(uuid4())
    subscriber_id = str(uuid4())
    actor_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=actor_id,
        email="operator@example.test",
        tenant_id=tenant_id,
        role="owner",
        session_id=str(uuid4()),
        csrf_token_hash="b" * 64,
    )
    connection = FakeConnection()

    def database_dependency():
        yield connection

    def require_permission(_permission):
        return lambda: principal

    monkeypatch.setattr(
        "isp_radius.api.subscriber_contact_verification._pepper",
        lambda: b"p" * 32,
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_contact_verification.get_subscriber_contact_profile_metadata",
        lambda *_args, **_kwargs: {
            "contact_version": 4,
            "encrypted": object(),
            "email_verified_at": None,
            "phone_verified_at": None,
        },
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_contact_verification.decrypt_subscriber_contact_profile",
        lambda *_args, **_kwargs: {
            "email": "customer@example.com",
            "phone": "+8801700000000",
        },
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_contact_verification.hash_contact_verification_code",
        lambda *_args, **_kwargs: "a" * 64,
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_contact_verification.encrypt_contact_verification_code",
        lambda *_args, **_kwargs: object(),
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_contact_verification.create_subscriber_contact_verification_challenge",
        lambda *_args, **kwargs: {
            "id": kwargs["challenge_id"],
            "channel": kwargs["channel"],
            "contact_version": kwargs["contact_version"],
            "expires_at": kwargs["expires_at"],
            "delivery_status": "pending",
        },
    )
    app = FastAPI()
    app.include_router(
        create_subscriber_contact_verification_router(
            database_dependency=database_dependency,
            require_permission=require_permission,
            csrf_guard=lambda *_args, **_kwargs: None,
            origin_guard=lambda *_args, **_kwargs: None,
            key_provider_factory=lambda: object(),
        )
    )
    return TestClient(app), connection, tenant_id, subscriber_id


def test_issue_contact_verification_challenge_returns_only_challenge_metadata(monkeypatch):
    client, _connection, _tenant_id, subscriber_id = _client(monkeypatch)
    response = client.post(
        f"/operator/subscribers/{subscriber_id}/contact-profile/email/verification-challenge",
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )

    assert response.status_code == 202
    body = response.json()
    assert body["channel"] == "email"
    assert body["status"] == "queued"
    assert "challenge_id" in body
    assert "customer@example.com" not in response.text
    assert "12345678" not in response.text


def test_verify_contact_endpoint_uses_repository_and_never_echoes_code(monkeypatch):
    client, _connection, _tenant_id, subscriber_id = _client(monkeypatch)
    observed = {}

    def verify(_connection, **kwargs):
        observed.update(kwargs)
        return {
            "status": "verified",
            "channel": "phone",
            "contact_version": 4,
            "attempts": 0,
        }

    monkeypatch.setattr(
        "isp_radius.api.subscriber_contact_verification.verify_subscriber_contact_verification_challenge",
        verify,
    )
    challenge_id = str(uuid4())
    response = client.post(
        f"/operator/subscribers/{subscriber_id}/contact-profile/phone/verify",
        json={"challenge_id": challenge_id, "code": "12345678"},
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "verified"
    assert observed["challenge_id"] == challenge_id
    assert observed["channel"] == "phone"
    assert observed["code"] == "12345678"
    assert "12345678" not in response.text


def test_verification_endpoint_rejects_unknown_channel(monkeypatch):
    client, _connection, _tenant_id, subscriber_id = _client(monkeypatch)
    response = client.post(
        f"/operator/subscribers/{subscriber_id}/contact-profile/whatsapp/verification-challenge",
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )
    assert response.status_code == 422
