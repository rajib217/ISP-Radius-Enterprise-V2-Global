"""Operator API for subscriber email and phone verification challenges."""
from __future__ import annotations

import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from isp_radius.persistence.subscriber_contact_verification_repository import (
    create_subscriber_contact_verification_challenge,
    verify_subscriber_contact_verification_challenge,
)
from isp_radius.persistence.subscriber_contacts_repository import (
    get_subscriber_contact_profile_metadata,
)
from isp_radius.security.operator_auth import OperatorPrincipal
from isp_radius.security.subscriber_contacts import (
    decrypt_subscriber_contact_profile,
    encrypt_contact_verification_code,
    hash_contact_verification_code,
)


def _payload(body: bytes) -> dict[str, object]:
    if len(body) > 2048:
        raise HTTPException(status_code=413, detail="Verification request is too large")

    def reject_duplicates(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON object key")
            result[key] = value
        return result

    try:
        payload = json.loads(body, object_pairs_hook=reject_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid verification request") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid verification request")
    return payload


def _pepper() -> bytes:
    value = os.environ.get("SUBSCRIBER_CONTACT_VERIFICATION_PEPPER", "")
    if len(value.encode("utf-8")) < 32:
        raise HTTPException(
            status_code=503,
            detail="Subscriber contact verification is not configured",
        )
    return value.encode("utf-8")


def create_subscriber_contact_verification_router(
    *,
    database_dependency,
    require_permission,
    csrf_guard,
    origin_guard,
    key_provider_factory=None,
):
    router = APIRouter()
    database_injection = Depends(database_dependency)
    write_injection = Depends(require_permission("subscribers:contacts:write"))

    def key_provider():
        if key_provider_factory is not None:
            return key_provider_factory()
        from isp_radius.security.aws_kms import subscriber_contact_key_provider
        return subscriber_contact_key_provider()

    @router.post(
        "/operator/subscribers/{subscriber_id}/contact-profile/{channel}/verification-challenge",
        status_code=202,
    )
    async def issue_verification_challenge(
        subscriber_id: str,
        channel: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        if channel not in {"email", "phone"}:
            raise HTTPException(status_code=422, detail="Unsupported contact verification channel")
        try:
            normalized_id = str(UUID(subscriber_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid subscriber identifier") from None
        try:
            with connection.transaction():
                metadata = get_subscriber_contact_profile_metadata(
                    connection, tenant_id=principal.tenant_id, subscriber_id=normalized_id,
                )
            if metadata is None:
                raise HTTPException(status_code=404, detail="Subscriber contact profile not found")
            verified_at = metadata[f"{channel}_verified_at"]
            if verified_at is not None:
                return JSONResponse(
                    content={
                        "status": "already_verified",
                        "channel": channel,
                        "contact_version": metadata["contact_version"],
                    },
                    status_code=200,
                )
            provider = key_provider()
            profile = decrypt_subscriber_contact_profile(
                metadata["encrypted"], tenant_id=principal.tenant_id,
                subscriber_id=normalized_id, contact_version=metadata["contact_version"],
                key_provider=provider,
            )
            if not profile.get(channel):
                raise HTTPException(status_code=422, detail="Subscriber contact channel is empty")
            challenge_id = str(uuid4())
            code = f"{secrets.randbelow(100_000_000):08d}"
            pepper = _pepper()
            digest = hash_contact_verification_code(
                code, pepper=pepper, tenant_id=principal.tenant_id,
                subscriber_id=normalized_id, challenge_id=challenge_id,
                channel=channel, contact_version=metadata["contact_version"],
            )
            encrypted_code = encrypt_contact_verification_code(
                code, tenant_id=principal.tenant_id, subscriber_id=normalized_id,
                challenge_id=challenge_id, channel=channel,
                contact_version=metadata["contact_version"], key_provider=provider,
            )
            expires_at = datetime.now(UTC) + timedelta(minutes=10)
            with connection.transaction():
                challenge = create_subscriber_contact_verification_challenge(
                    connection, challenge_id=challenge_id, tenant_id=principal.tenant_id,
                    subscriber_id=normalized_id, channel=channel,
                    contact_version=metadata["contact_version"], code_digest=digest,
                    encrypted_code=encrypted_code, expires_at=expires_at,
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        correlation_id, target_type, target_id, metadata
                    ) VALUES (%s, %s, %s, 'operator',
                              'subscriber.contact_verification.requested', %s,
                              'subscriber', %s, %s::jsonb)
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        normalized_id,
                        json.dumps({
                            "challenge_id": challenge_id,
                            "channel": channel,
                            "contact_version": metadata["contact_version"],
                        }),
                    ),
                )
        except HTTPException:
            raise
        except LookupError:
            raise HTTPException(status_code=404, detail="Subscriber contact profile not found") from None
        except ValueError as exc:
            if "rate limit exceeded" in str(exc):
                raise HTTPException(status_code=429, detail=str(exc)) from None
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except Exception:  # noqa: BLE001 - sanitize KMS and persistence failures.
            raise HTTPException(
                status_code=503, detail="Subscriber contact verification service unavailable",
            ) from None
        return {
            "challenge_id": challenge["id"],
            "channel": channel,
            "status": "queued",
            "expires_at": challenge["expires_at"].isoformat(),
        }

    @router.post(
        "/operator/subscribers/{subscriber_id}/contact-profile/{channel}/verify",
    )
    async def verify_contact(
        subscriber_id: str,
        channel: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        if channel not in {"email", "phone"}:
            raise HTTPException(status_code=422, detail="Unsupported contact verification channel")
        try:
            normalized_id = str(UUID(subscriber_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid subscriber identifier") from None
        payload = _payload(await request.body())
        if set(payload) != {"challenge_id", "code"}:
            raise HTTPException(status_code=400, detail="Challenge ID and code are required")
        try:
            challenge_id = str(UUID(payload["challenge_id"]))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Invalid challenge identifier") from None
        code = payload["code"]
        if not isinstance(code, str) or len(code) > 16:
            raise HTTPException(status_code=422, detail="Verification code is invalid")
        try:
            with connection.transaction():
                result = verify_subscriber_contact_verification_challenge(
                    connection, tenant_id=principal.tenant_id, subscriber_id=normalized_id,
                    challenge_id=challenge_id, channel=channel, code=code,
                    pepper=_pepper(), actor_user_id=principal.user_id,
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        correlation_id, target_type, target_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', %s, %s,
                              'subscriber', %s, %s::jsonb)
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        (
                            "subscriber.contact_verification.completed"
                            if result["status"] == "verified"
                            else "subscriber.contact_verification.attempted"
                        ),
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        normalized_id,
                        json.dumps({
                            "challenge_id": challenge_id,
                            "channel": channel,
                            "status": result["status"],
                            "attempts": result["attempts"],
                        }),
                    ),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Verification challenge not found") from None
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Invalid verification request") from None
        except HTTPException:
            raise
        except Exception:  # noqa: BLE001 - sanitize persistence failures.
            raise HTTPException(
                status_code=503, detail="Subscriber contact verification service unavailable",
            ) from None
        status_code = 200 if result["status"] == "verified" else 409
        return JSONResponse(content=result, status_code=status_code)

    return router
