"""Operator API for encrypted, tenant-scoped subscriber contact profiles."""
from __future__ import annotations

import json
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request

from isp_radius.persistence.subscriber_contacts_repository import (
    get_next_subscriber_contact_version,
    get_subscriber_contact_profile_metadata,
    save_subscriber_contact_profile,
)
from isp_radius.security.operator_auth import OperatorPrincipal
from isp_radius.security.subscriber_contacts import (
    decrypt_subscriber_contact_profile,
    encrypt_subscriber_contact_profile,
    mask_email,
    mask_phone,
    normalize_email,
    normalize_phone,
)


def _payload(body: bytes) -> dict[str, object]:
    if len(body) > 4096:
        raise HTTPException(status_code=413, detail="Subscriber contact request is too large")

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
        raise HTTPException(status_code=400, detail="Invalid subscriber contact request") from None
    if not isinstance(payload, dict) or set(payload) != {"email", "phone"}:
        raise HTTPException(status_code=400, detail="Email and phone are required")
    try:
        return {"email": normalize_email(payload["email"]), "phone": normalize_phone(payload["phone"])}
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


def create_subscriber_contact_router(
    *,
    database_dependency,
    require_permission,
    csrf_guard,
    origin_guard,
    key_provider_factory=None,
):
    router = APIRouter()
    database_injection = Depends(database_dependency)
    read_injection = Depends(require_permission("subscribers:contacts:read"))
    write_injection = Depends(require_permission("subscribers:contacts:write"))

    def key_provider():
        if key_provider_factory is not None:
            return key_provider_factory()
        from isp_radius.security.aws_kms import subscriber_contact_key_provider
        return subscriber_contact_key_provider()

    def read_response(connection, *, tenant_id: str, subscriber_id: str):
        metadata = get_subscriber_contact_profile_metadata(
            connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
        )
        if metadata is None:
            return None
        profile = decrypt_subscriber_contact_profile(
            metadata["encrypted"], tenant_id=tenant_id, subscriber_id=subscriber_id,
            contact_version=metadata["contact_version"], key_provider=key_provider(),
        )
        return {
            "subscriber_id": subscriber_id,
            "contact_version": metadata["contact_version"],
            "email": mask_email(profile["email"]),
            "phone": mask_phone(profile["phone"]),
            "email_verified": metadata["email_verified_at"] is not None,
            "phone_verified": metadata["phone_verified_at"] is not None,
            "email_verified_at": (
                metadata["email_verified_at"].isoformat()
                if metadata["email_verified_at"] else None
            ),
            "phone_verified_at": (
                metadata["phone_verified_at"].isoformat()
                if metadata["phone_verified_at"] else None
            ),
            "updated_at": metadata["updated_at"].isoformat(),
        }

    @router.get("/operator/subscribers/{subscriber_id}/contact-profile")
    def read_contact_profile(
        subscriber_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = read_injection,
    ):
        try:
            normalized_id = str(UUID(subscriber_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid subscriber identifier") from None
        try:
            profile = read_response(
                connection, tenant_id=principal.tenant_id, subscriber_id=normalized_id,
            )
        except Exception:  # noqa: BLE001 - never expose KMS or ciphertext details.
            raise HTTPException(status_code=503, detail="Subscriber contact service unavailable") from None
        if profile is None:
            raise HTTPException(status_code=404, detail="Subscriber contact profile not found")
        return profile

    @router.put("/operator/subscribers/{subscriber_id}/contact-profile")
    async def update_contact_profile(
        subscriber_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        try:
            normalized_id = str(UUID(subscriber_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid subscriber identifier") from None
        payload = _payload(await request.body())
        try:
            with connection.transaction():
                version = get_next_subscriber_contact_version(
                    connection, tenant_id=principal.tenant_id, subscriber_id=normalized_id,
                )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

        try:
            encrypted = encrypt_subscriber_contact_profile(
                payload, tenant_id=principal.tenant_id, subscriber_id=normalized_id,
                contact_version=version, key_provider=key_provider(),
            )
        except Exception:  # noqa: BLE001 - sanitize KMS and encryption failures.
            raise HTTPException(status_code=503, detail="Subscriber contact service unavailable") from None

        try:
            with connection.transaction():
                saved = save_subscriber_contact_profile(
                    connection, tenant_id=principal.tenant_id, subscriber_id=normalized_id,
                    actor_user_id=principal.user_id, expected_version=version,
                    encrypted=encrypted,
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        correlation_id, target_type, target_id, metadata
                    ) VALUES (%s, %s, %s, 'operator',
                              'subscriber.contact_profile.updated', %s,
                              'subscriber', %s, %s::jsonb)
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        normalized_id,
                        json.dumps({"contact_version": saved["contact_version"],
                                    "fields": ["email", "phone"]}),
                    ),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Subscriber not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except psycopg.IntegrityError:
            raise HTTPException(
                status_code=409,
                detail="Subscriber contact profile changed during update",
            ) from None
        except Exception:  # noqa: BLE001 - sanitize persistence failures.
            raise HTTPException(status_code=503, detail="Subscriber contact service unavailable") from None
        return {
            "subscriber_id": normalized_id,
            "contact_version": saved["contact_version"],
            "email": mask_email(payload["email"]),
            "phone": mask_phone(payload["phone"]),
            "email_verified": False,
            "phone_verified": False,
            "verification_required": True,
        }

    return router
