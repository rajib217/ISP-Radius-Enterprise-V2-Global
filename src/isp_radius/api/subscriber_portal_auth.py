"""Public subscriber-portal OTP sign-in API, isolated from operator sessions."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response

from isp_radius.persistence.subscriber_portal_repository import (
    consume_subscriber_portal_login_challenge,
    create_subscriber_portal_login_challenge,
    find_active_subscriber_portal_identity_by_username,
    resolve_subscriber_portal_session,
    revoke_subscriber_portal_session,
)
from isp_radius.security.subscriber_contacts import encrypt_contact_verification_code
from isp_radius.security.subscriber_portal_auth import (
    generate_subscriber_portal_code,
    hash_subscriber_portal_code,
    hash_subscriber_portal_token,
    issue_subscriber_portal_tokens,
    subscriber_portal_csrf_matches,
)

_GENERIC_CHALLENGE_MESSAGE = (
    "If the account is eligible, a sign-in code will be sent to its verified contact method."
)
_GENERIC_VERIFY_MESSAGE = "The sign-in code is invalid or expired."


def _payload(body: bytes) -> dict[str, object]:
    if len(body) > 4096:
        raise HTTPException(status_code=413, detail="Sign-in request is too large")

    def reject_duplicates(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON object key")
            result[key] = value
        return result

    try:
        value = json.loads(body, object_pairs_hook=reject_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid sign-in request") from None
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Invalid sign-in request")
    return value


def _subscriber_portal_remote_ip(request: Request) -> str | None:
    """Persist only a canonical direct-peer IP; never trust forwarding headers."""
    if request.client is None:
        return None
    try:
        parsed = ip_address(request.client.host)
    except ValueError:
        return None
    if getattr(parsed, "scope_id", None) is not None:
        return None
    return str(parsed)


def _login_pepper() -> bytes:
    value = os.environ.get("SUBSCRIBER_PORTAL_LOGIN_PEPPER", "")
    pepper = value.encode("utf-8")
    if len(pepper) < 32:
        raise HTTPException(
            status_code=503, detail="Subscriber portal sign-in is not configured",
        )
    return pepper


def _cookie_secure() -> bool:
    configured = os.environ.get("SUBSCRIBER_PORTAL_COOKIE_SECURE", "true").strip().lower()
    if configured not in {"true", "false"}:
        raise HTTPException(status_code=503, detail="Subscriber portal cookie policy is invalid")
    if configured == "false" and os.environ.get("APP_ENV", "production").lower() not in {
        "development", "test",
    }:
        raise HTTPException(status_code=503, detail="Secure subscriber portal cookies are required")
    return configured == "true"


def create_subscriber_portal_auth_router(
    *, database_dependency, origin_guard, key_provider_factory=None,
):
    router = APIRouter()
    database_injection = Depends(database_dependency)

    def key_provider():
        if key_provider_factory is not None:
            return key_provider_factory()
        from isp_radius.security.aws_kms import subscriber_contact_key_provider
        return subscriber_contact_key_provider()


    def resolve_portal_session(
        request: Request, connection: psycopg.Connection,
    ) -> dict[str, object]:
        raw_token = request.cookies.get("subscriber_portal_session")
        if not raw_token:
            raise HTTPException(status_code=401, detail="Subscriber sign-in required")
        try:
            token_hash = hash_subscriber_portal_token(raw_token)
            with connection.transaction():
                session = resolve_subscriber_portal_session(
                    connection, token_hash=token_hash,
                )
        except ValueError:
            session = None
        if session is None:
            raise HTTPException(status_code=401, detail="Subscriber session is invalid or expired")
        return session

    @router.get("/subscriber-portal/session")
    def get_portal_session(
        request: Request,
        connection: psycopg.Connection = database_injection,
    ) -> dict[str, bool]:
        resolve_portal_session(request, connection)
        return {"authenticated": True}

    @router.post("/subscriber-portal/logout", status_code=204)
    def logout_portal_session(
        request: Request,
        response: Response,
        connection: psycopg.Connection = database_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> Response:
        origin_guard(request)
        session = resolve_portal_session(request, connection)
        csrf_cookie = request.cookies.get("subscriber_portal_csrf")
        if not subscriber_portal_csrf_matches(
            supplied_header=csrf_token,
            csrf_cookie=csrf_cookie,
            stored_hash=str(session["csrf_token_hash"]),
        ):
            raise HTTPException(status_code=403, detail="Subscriber CSRF validation failed")
        raw_token = request.cookies.get("subscriber_portal_session", "")
        token_hash = hash_subscriber_portal_token(raw_token)
        with connection.transaction():
            revoke_subscriber_portal_session(connection, token_hash=token_hash)
        secure = _cookie_secure()
        response.delete_cookie(
            "subscriber_portal_session", path="/subscriber-portal",
            secure=secure, httponly=True, samesite="strict",
        )
        response.delete_cookie(
            "subscriber_portal_csrf", path="/",
            secure=secure, httponly=False, samesite="strict",
        )
        response.headers["Cache-Control"] = "no-store"
        response.status_code = 204
        return response

    @router.post("/subscriber-portal/login/challenge", status_code=202)
    async def request_login_challenge(
        request: Request,
        connection: psycopg.Connection = database_injection,
    ) -> Response:
        origin_guard(request)
        payload = _payload(await request.body())
        tenant_slug = payload.get("tenant_slug")
        username = payload.get("username")
        if (
            not isinstance(tenant_slug, str) or not 1 <= len(tenant_slug.strip()) <= 63
            or not isinstance(username, str) or not 1 <= len(username.strip()) <= 128
        ):
            raise HTTPException(status_code=400, detail="Invalid sign-in request")

        challenge_id = str(uuid4())
        pepper = _login_pepper()
        try:
            with connection.transaction():
                identity = find_active_subscriber_portal_identity_by_username(
                    connection, tenant_slug=tenant_slug, username=username,
                )
            if identity is not None:
                code = generate_subscriber_portal_code()
                digest = hash_subscriber_portal_code(
                    code,
                    pepper=pepper,
                    tenant_id=str(identity["tenant_id"]),
                    subscriber_id=str(identity["subscriber_id"]),
                    identity_id=str(identity["id"]),
                    challenge_id=challenge_id,
                    contact_version=int(identity["contact_version"]),
                )
                encrypted_code = encrypt_contact_verification_code(
                    code,
                    tenant_id=str(identity["tenant_id"]),
                    subscriber_id=str(identity["subscriber_id"]),
                    challenge_id=challenge_id,
                    channel=str(identity["channel"]),
                    contact_version=int(identity["contact_version"]),
                    key_provider=key_provider(),
                )
                with connection.transaction():
                    create_subscriber_portal_login_challenge(
                        connection,
                        challenge_id=challenge_id,
                        identity=identity,
                        code_digest=digest,
                        encrypted_code=encrypted_code,
                        expires_at=datetime.now(UTC) + timedelta(minutes=5),
                    )
        except LookupError:
            pass
        except ValueError as exc:
            if "rate limit" not in str(exc).lower():
                raise HTTPException(
                    status_code=503, detail="Subscriber portal sign-in is temporarily unavailable",
                ) from None
        except (psycopg.Error, OSError, RuntimeError):
            raise HTTPException(
                status_code=503, detail="Subscriber portal sign-in is temporarily unavailable",
            ) from None

        return Response(
            content=json.dumps({
                "status": "challenge_requested",
                "challenge_id": challenge_id,
                "message": _GENERIC_CHALLENGE_MESSAGE,
            }),
            status_code=202,
            media_type="application/json",
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/subscriber-portal/login/verify")
    async def verify_login_challenge(
        request: Request,
        response: Response,
        connection: psycopg.Connection = database_injection,
    ) -> dict[str, object]:
        origin_guard(request)
        payload = _payload(await request.body())
        challenge_id = payload.get("challenge_id")
        code = payload.get("code")
        try:
            challenge = str(UUID(challenge_id)) if isinstance(challenge_id, str) else ""
        except ValueError:
            challenge = ""
        if not challenge or not isinstance(code, str) or len(code) > 32:
            raise HTTPException(status_code=401, detail=_GENERIC_VERIFY_MESSAGE)

        secure = _cookie_secure()
        tokens = issue_subscriber_portal_tokens()
        remote_ip = _subscriber_portal_remote_ip(request)
        user_agent = request.headers.get("user-agent")
        try:
            with connection.transaction():
                result = consume_subscriber_portal_login_challenge(
                    connection,
                    challenge_id=challenge,
                    code=code,
                    pepper=_login_pepper(),
                    tokens=tokens,
                    remote_ip=remote_ip,
                    user_agent=user_agent,
                )
        except (LookupError, ValueError):
            raise HTTPException(status_code=401, detail=_GENERIC_VERIFY_MESSAGE) from None
        except psycopg.Error:
            raise HTTPException(
                status_code=503, detail="Subscriber portal sign-in is temporarily unavailable",
            ) from None
        if result.get("status") != "authenticated":
            raise HTTPException(status_code=401, detail=_GENERIC_VERIFY_MESSAGE)

        response.set_cookie(
            "subscriber_portal_session", tokens.session_token,
            max_age=12 * 60 * 60, httponly=True, secure=secure,
            samesite="strict", path="/subscriber-portal",
        )
        response.set_cookie(
            "subscriber_portal_csrf", tokens.csrf_token,
            max_age=12 * 60 * 60, httponly=False, secure=secure,
            samesite="strict", path="/",
        )
        response.headers["Cache-Control"] = "no-store"
        return {"status": "authenticated", "expires_at": tokens.expires_at.isoformat()}

    return router
