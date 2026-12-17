"""Operator API for tenant-scoped payment gateway credential lifecycle."""
from __future__ import annotations

import json
from uuid import uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request

from isp_radius.persistence.payment_gateway_credentials_repository import (
    create_or_rotate_payment_gateway_credentials,
    disable_payment_gateway_account,
    get_next_payment_gateway_credential_version,
    list_payment_gateway_accounts,
)
from isp_radius.security.operator_auth import OperatorPrincipal
from isp_radius.security.payment_gateway_credentials import encrypt_gateway_credentials


def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _payload(body: bytes) -> dict[str, object]:
    if len(body) > 20_000:
        raise HTTPException(status_code=413, detail="Payment credential request is too large")
    try:
        value = json.loads(body, object_pairs_hook=_reject_duplicate_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid payment credential request") from None
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Invalid payment credential request")
    return value


def create_payment_gateway_account_router(
    *,
    database_dependency,
    require_permission,
    csrf_guard,
    origin_guard,
    key_provider_factory=None,
) -> APIRouter:
    """Create tenant-bound credential management routes without exposing secret material."""
    router = APIRouter()
    database_injection = Depends(database_dependency)
    manage_injection = Depends(require_permission("billing:gateway:manage"))

    def key_provider():
        if key_provider_factory is not None:
            return key_provider_factory()
        from isp_radius.security.aws_kms import payment_gateway_credential_key_provider

        return payment_gateway_credential_key_provider()

    @router.post("/operator/payment-gateway-accounts")
    async def create_or_rotate_account(
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = manage_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _payload(await request.body())
        provider = payload.get("provider")
        account_key = payload.get("account_key")
        credentials = payload.get("credentials")
        if set(payload) != {"provider", "account_key", "credentials"}:
            raise HTTPException(status_code=400, detail="Invalid payment credential request")
        if not isinstance(provider, str) or not isinstance(account_key, str):
            raise HTTPException(status_code=400, detail="Provider and account key are required")
        try:
            with connection.transaction():
                credential_version = get_next_payment_gateway_credential_version(
                    connection,
                    tenant_id=principal.tenant_id,
                    provider=provider,
                    account_key=account_key,
                )
            encrypted = encrypt_gateway_credentials(
                credentials,
                tenant_id=principal.tenant_id,
                provider=provider,
                account_key=account_key,
                credential_version=credential_version,
                key_provider=key_provider(),
            )
            with connection.transaction():
                account = create_or_rotate_payment_gateway_credentials(
                    connection,
                    tenant_id=principal.tenant_id,
                    actor_user_id=principal.user_id,
                    provider=provider,
                    account_key=account_key,
                    credential_version=credential_version,
                    encrypted=encrypted,
                )
                audit_action = (
                    "billing.payment_gateway.credentials_configured"
                    if credential_version == 1
                    else "billing.payment_gateway.credentials_rotated"
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', %s, %s, %s::jsonb)
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        audit_action,
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        json.dumps({
                            "provider": account["provider"],
                            "account_key": account["account_key"],
                            "credential_version": account["credential_version"],
                        }),
                    ),
                )
        except ValueError as exc:
            status_code = 409 if "version changed during rotation" in str(exc) else 400
            raise HTTPException(status_code=status_code, detail=str(exc)) from None
        except Exception as exc:  # noqa: BLE001 - sanitize KMS and database errors.
            if isinstance(exc, psycopg.IntegrityError):
                raise HTTPException(
                    status_code=409,
                    detail="Payment gateway account key is already assigned or unavailable",
                ) from None
            raise HTTPException(
                status_code=503,
                detail="Payment credential encryption service unavailable",
            ) from None
        return {
            "provider": account["provider"],
            "account_key": account["account_key"],
            "credential_version": account["credential_version"],
            "status": account["status"],
        }

    @router.get("/operator/payment-gateway-accounts")
    def read_accounts(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = manage_injection,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        return {
            "items": list_payment_gateway_accounts(
                connection, tenant_id=principal.tenant_id, limit=limit, offset=offset,
            ),
            "limit": limit,
            "offset": offset,
        }

    @router.delete("/operator/payment-gateway-accounts/{provider}/{account_key}")
    async def disable_account(
        provider: str,
        account_key: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = manage_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        with connection.transaction():
            disabled = disable_payment_gateway_account(
                connection,
                tenant_id=principal.tenant_id,
                actor_user_id=principal.user_id,
                provider=provider,
                account_key=account_key,
            )
            if disabled:
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator',
                              'billing.payment_gateway.account_disabled',
                              %s, %s::jsonb)
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        json.dumps({"provider": provider, "account_key": account_key}),
                    ),
                )
        if not disabled:
            raise HTTPException(status_code=404, detail="Payment gateway account not found")
        return {"provider": provider, "account_key": account_key, "status": "disabled"}

    return router
