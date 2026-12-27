from contextlib import nullcontext
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from isp_radius.api.subscriber_portal_auth import (
    _subscriber_portal_remote_ip,
    create_subscriber_portal_auth_router,
)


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


def _request_with_peer(client, headers=()):
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/subscriber-portal/login/verify",
        "raw_path": b"/subscriber-portal/login/verify",
        "query_string": b"",
        "headers": [(key.lower().encode(), value.encode()) for key, value in headers],
        "client": client,
        "server": ("portal.example.test", 443),
    })


def test_subscriber_portal_login_audit_ip_uses_canonical_direct_peer_only():
    request = _request_with_peer(
        ("2001:0db8:0000:0000:0000:0000:0000:0001", 1234),
        (("x-forwarded-for", "198.51.100.77"),),
    )
    assert _subscriber_portal_remote_ip(request) == "2001:db8::1"
    assert _subscriber_portal_remote_ip(_request_with_peer(("testclient", 1234))) is None
    assert _subscriber_portal_remote_ip(_request_with_peer(None)) is None
    assert _subscriber_portal_remote_ip(
        _request_with_peer(("fe80::1%eth0", 1234))
    ) is None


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
        headers={
            "Origin": "https://portal.example.test",
            "X-Forwarded-For": "198.51.100.77",
        },
    )
    assert response.status_code == 200
    assert response.json()["status"] == "authenticated"
    assert "subscriber_portal_session" in response.cookies
    assert "subscriber_portal_csrf" in response.cookies
    set_cookies = response.headers.get_list("set-cookie")
    session_cookie = next(value for value in set_cookies if value.startswith("subscriber_portal_session="))
    csrf_cookie = next(
        value for value in set_cookies if value.startswith("subscriber_portal_csrf=")
    )
    assert "Path=/subscriber-portal;" in session_cookie
    assert "HttpOnly" in session_cookie
    assert "Path=/;" in csrf_cookie
    assert "HttpOnly" not in csrf_cookie
    assert observed["challenge_id"] == challenge_id
    assert observed["code"] == "12345678"
    # The test peer is not an IP; the spoofed forwarding header is ignored.
    assert observed["remote_ip"] is None
    assert "12345678" not in response.text



def test_session_endpoint_resolves_only_the_portal_session_cookie(monkeypatch):
    client, _connection = _client(monkeypatch)
    observed = {}
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.hash_subscriber_portal_token",
        lambda token: observed.update({"token": token}) or "a" * 64,
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.resolve_subscriber_portal_session",
        lambda _connection, **kwargs: {
            "session_id": str(uuid4()),
            "tenant_id": str(uuid4()),
            "subscriber_id": str(uuid4()),
            "identity_id": str(uuid4()),
            "csrf_token_hash": "b" * 64,
        },
    )
    response = client.get(
        "/subscriber-portal/session",
        cookies={"subscriber_portal_session": "opaque-session-token"},
    )
    assert response.status_code == 200
    assert response.json() == {"authenticated": True}
    assert observed["token"] == "opaque-session-token"


def test_logout_requires_double_submit_csrf_and_revokes_the_portal_session(monkeypatch):
    client, _connection = _client(monkeypatch)
    revoked = []
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.hash_subscriber_portal_token",
        lambda _token: "a" * 64,
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.resolve_subscriber_portal_session",
        lambda *_args, **_kwargs: {"csrf_token_hash": "b" * 64},
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.subscriber_portal_csrf_matches",
        lambda **kwargs: (
            kwargs["supplied_header"] == kwargs["csrf_cookie"] == "csrf-value"
            and kwargs["stored_hash"] == "b" * 64
        ),
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.revoke_subscriber_portal_session",
        lambda *_args, **_kwargs: revoked.append(True) or True,
    )
    cookies = {
        "subscriber_portal_session": "opaque-session-token",
        "subscriber_portal_csrf": "csrf-value",
    }
    denied = client.post(
        "/subscriber-portal/logout",
        cookies=cookies,
        headers={"Origin": "https://portal.example.test"},
    )
    assert denied.status_code == 403
    assert not revoked

    response = client.post(
        "/subscriber-portal/logout",
        cookies=cookies,
        headers={
            "Origin": "https://portal.example.test",
            "X-CSRF-Token": "csrf-value",
        },
    )
    assert response.status_code == 204
    assert revoked
    cleared_cookies = response.headers.get_list("set-cookie")
    assert any(value.startswith("subscriber_portal_session=") and "Path=/subscriber-portal" in value and "Max-Age=0" in value for value in cleared_cookies)
    assert any(value.startswith("subscriber_portal_csrf=") and "Path=/" in value and "Max-Age=0" in value for value in cleared_cookies)



def test_reusable_portal_session_dependency_rejects_missing_cookie(monkeypatch):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from isp_radius.api.subscriber_portal_dependencies import (
        create_subscriber_portal_session_dependency,
    )

    connection = FakeConnection()

    def database_dependency():
        yield connection

    session_dependency = create_subscriber_portal_session_dependency(database_dependency)
    app = FastAPI()

    @app.get("/protected")
    def protected(session=Depends(session_dependency)):  # noqa: B008 - exercising FastAPI dependency wiring
        return {"subscriber_id": session["subscriber_id"]}

    response = TestClient(app).get("/protected")
    assert response.status_code == 401


def test_reusable_portal_session_dependency_resolves_server_side_cookie(monkeypatch):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from isp_radius.api.subscriber_portal_dependencies import (
        create_subscriber_portal_session_dependency,
    )

    connection = FakeConnection()
    expected = {
        "session_id": str(uuid4()),
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
        "csrf_token_hash": "c" * 64,
    }
    observed = {}
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_dependencies.hash_subscriber_portal_token",
        lambda token: observed.update({"token": token}) or "d" * 64,
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_dependencies.resolve_subscriber_portal_session",
        lambda _connection, **kwargs: observed.update(kwargs) or expected,
    )

    def database_dependency():
        yield connection

    session_dependency = create_subscriber_portal_session_dependency(database_dependency)
    app = FastAPI()

    @app.get("/protected")
    def protected(session=Depends(session_dependency)):  # noqa: B008 - exercising FastAPI dependency wiring
        return {"subscriber_id": session["subscriber_id"]}

    response = TestClient(app).get(
        "/protected", cookies={"subscriber_portal_session": "opaque-session"},
    )
    assert response.status_code == 200
    assert response.json() == {"subscriber_id": expected["subscriber_id"]}
    assert observed == {"token": "opaque-session", "token_hash": "d" * 64}

def test_known_and_unknown_subscribers_receive_indistinguishable_challenge_payloads(monkeypatch):
    client, _connection = _client(monkeypatch)
    identity = {
        "id": str(uuid4()),
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "channel": "email",
        "contact_version": 2,
    }
    queued = []

    def find_identity(_connection, *, tenant_slug, username):
        assert tenant_slug == "example-isp"
        return identity if username == "known-subscriber" else None

    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.find_active_subscriber_portal_identity_by_username",
        find_identity,
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.generate_subscriber_portal_code",
        lambda: "12345678",
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.hash_subscriber_portal_code",
        lambda *_args, **_kwargs: "a" * 64,
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.encrypt_contact_verification_code",
        lambda *_args, **_kwargs: b"encrypted-code",
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_auth.create_subscriber_portal_login_challenge",
        lambda _connection, **kwargs: queued.append(kwargs),
    )

    responses = []
    for username in ("known-subscriber", "unknown-subscriber"):
        response = client.post(
            "/subscriber-portal/login/challenge",
            json={"tenant_slug": "example-isp", "username": username},
            headers={"Origin": "https://portal.example.test"},
        )
        responses.append(response)

    assert [response.status_code for response in responses] == [202, 202]
    payloads = [response.json() for response in responses]
    assert {key: value for key, value in payloads[0].items() if key != "challenge_id"} == {
        key: value for key, value in payloads[1].items() if key != "challenge_id"
    }
    assert payloads[0]["challenge_id"] != payloads[1]["challenge_id"]
    assert "known-subscriber" not in responses[0].text
    assert "unknown-subscriber" not in responses[1].text
    assert len(queued) == 1
