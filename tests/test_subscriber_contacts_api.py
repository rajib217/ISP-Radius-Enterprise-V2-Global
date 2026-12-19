from contextlib import nullcontext
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.subscriber_contacts import create_subscriber_contact_router
from isp_radius.security.operator_auth import OperatorPrincipal


class FakeConnection:
    def transaction(self):
        return nullcontext()

    def execute(self, *_args, **_kwargs):
        return type("Result", (), {"rowcount": 1, "fetchone": lambda self: None})()


class FakeKeyProvider:
    pass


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
        csrf_token_hash="a" * 64,
    )
    connection = FakeConnection()

    def database_dependency():
        yield connection

    def require_permission(_permission):
        return lambda: principal

    monkeypatch.setattr(
        "isp_radius.api.subscriber_contacts.get_next_subscriber_contact_version",
        lambda *_args, **_kwargs: 1,
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_contacts.save_subscriber_contact_profile",
        lambda *_args, **kwargs: {
            "subscriber_id": kwargs["subscriber_id"],
            "contact_version": kwargs["expected_version"],
        },
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_contacts.encrypt_subscriber_contact_profile",
        lambda *_args, **_kwargs: object(),
    )
    app = FastAPI()
    app.include_router(
        create_subscriber_contact_router(
            database_dependency=database_dependency,
            require_permission=require_permission,
            csrf_guard=lambda *_args, **_kwargs: None,
            origin_guard=lambda *_args, **_kwargs: None,
            key_provider_factory=lambda: FakeKeyProvider(),
        )
    )
    return TestClient(app), connection, tenant_id, subscriber_id


def test_update_contact_profile_persists_only_encrypted_payload_and_returns_masked_data(monkeypatch):
    client, _connection, _tenant_id, subscriber_id = _client(monkeypatch)
    response = client.put(
        f"/operator/subscribers/{subscriber_id}/contact-profile",
        json={"email": "Customer@Example.com", "phone": "+880 1700-000-000"},
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "subscriber_id": subscriber_id,
        "contact_version": 1,
        "email": "c***@example.com",
        "phone": "***0000",
        "email_verified": False,
        "phone_verified": False,
        "verification_required": True,
    }


def test_contact_profile_payload_rejects_duplicate_keys(monkeypatch):
    client, _connection, _tenant_id, subscriber_id = _client(monkeypatch)
    response = client.put(
        f"/operator/subscribers/{subscriber_id}/contact-profile",
        content=b'{"email":"a@example.com","email":"b@example.com","phone":"+8801700000000"}',
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )
    assert response.status_code == 400


def test_contact_profile_payload_rejects_unknown_fields(monkeypatch):
    client, _connection, _tenant_id, subscriber_id = _client(monkeypatch)
    response = client.put(
        f"/operator/subscribers/{subscriber_id}/contact-profile",
        json={
            "email": "a@example.com",
            "phone": "+8801700000000",
            "email_verified": True,
        },
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
    )
    assert response.status_code == 400

def test_read_contact_profile_returns_masked_values_and_verification_state(monkeypatch):
    client, _connection, _tenant_id, subscriber_id = _client(monkeypatch)
    verified_at = "2026-12-19T12:00:00+00:00"
    from datetime import datetime

    monkeypatch.setattr(
        "isp_radius.api.subscriber_contacts.get_subscriber_contact_profile_metadata",
        lambda *_args, **_kwargs: {
            "contact_version": 3,
            "encrypted": object(),
            "email_verified_at": datetime.fromisoformat(verified_at),
            "phone_verified_at": None,
            "updated_at": datetime.fromisoformat(verified_at),
        },
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_contacts.decrypt_subscriber_contact_profile",
        lambda *_args, **_kwargs: {
            "email": "customer@example.com",
            "phone": "+8801700000000",
        },
    )
    response = client.get(
        f"/operator/subscribers/{subscriber_id}/contact-profile",
    )

    assert response.status_code == 200
    assert response.json()["email"] == "c***@example.com"
    assert response.json()["phone"] == "***0000"
    assert response.json()["email_verified"] is True
    assert response.json()["phone_verified"] is False
    assert "customer@example.com" not in response.text
    assert "+8801700000000" not in response.text
