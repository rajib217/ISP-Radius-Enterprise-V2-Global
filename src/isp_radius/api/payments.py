"""Authenticated operator payment intake and verified gateway webhook routes."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from isp_radius.billing.gateways import (
    PaymentGatewayAdapterFactoryRegistry,
    PaymentVerificationError,
)
from isp_radius.billing.payments import (
    create_payment_intent,
    get_payment,
    list_payments,
    process_verified_gateway_event,
    record_manual_payment,
)
from isp_radius.persistence.operator_repository import consume_api_rate_limit
from isp_radius.persistence.payment_gateway_credentials_repository import (
    resolve_active_payment_gateway_credential,
)
from isp_radius.persistence.payment_reconciliation_repository import (
    enqueue_payment_reconciliation,
)
from isp_radius.security.operator_auth import OperatorPrincipal
from isp_radius.security.payment_gateway_credentials import decrypt_gateway_credentials


def _decimal(value: object, field: str) -> Decimal:
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail=f"{field} must be a decimal string")
    try:
        parsed = Decimal(value)
    except InvalidOperation:
        raise HTTPException(status_code=400, detail=f"{field} is invalid") from None
    if not parsed.is_finite():
        raise HTTPException(status_code=400, detail=f"{field} must be finite")
    return parsed


def _timestamp(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail=f"{field} must be an ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{field} is invalid") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise HTTPException(status_code=400, detail=f"{field} must include a timezone")
    return parsed


def _payload(body: bytes) -> dict[str, object]:
    if len(body) > 32_768:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid payment request") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payment request")
    return payload


def _enforce_gateway_webhook_rate_limit(
    connection: psycopg.Connection, *, request: Request, provider: str, account_key: str
) -> None:
    """Apply shared source and account limits without persisting raw IPs or secrets."""
    remote_ip = request.client.host if request.client else "unknown"
    buckets = (
        ("gateway-webhook-source", remote_ip, 300, 60),
        ("gateway-webhook-account", f"{provider}:{account_key}", 1200, 60),
    )
    for bucket, identity, limit, window_seconds in buckets:
        key_hash = hashlib.sha256(
            f"api-rate-limit:{bucket}:{identity}".encode()
        ).hexdigest()
        with connection.transaction():
            allowed, _remaining, retry_after = consume_api_rate_limit(
                connection,
                key_hash=key_hash,
                limit=limit,
                window_seconds=window_seconds,
            )
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Try again later.",
                headers={"Retry-After": str(retry_after)},
            )


def _response(value: object) -> JSONResponse:
    def encode(item):
        if isinstance(item, Decimal):
            return format(item, "f")
        if isinstance(item, UUID):
            return str(item)
        if isinstance(item, datetime):
            return item.isoformat()
        if isinstance(item, dict):
            return {key: encode(part) for key, part in item.items()}
        if isinstance(item, list):
            return [encode(part) for part in item]
        return item

    return JSONResponse(content=encode(value))


def create_payment_router(
    *,
    database_dependency,
    require_permission,
    csrf_guard,
    origin_guard,
    gateway_factory_registry: PaymentGatewayAdapterFactoryRegistry | None = None,
    credential_key_provider_factory=None,
) -> APIRouter:
    router = APIRouter()
    database_injection = Depends(database_dependency)
    billing_write_injection = Depends(require_permission("billing:write"))
    billing_read_injection = Depends(require_permission("billing:read"))

    @router.post("/operator/payments/manual")
    async def create_manual_payment(
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        if not idempotency_key:
            raise HTTPException(status_code=400, detail="Idempotency-Key is required")
        payload = _payload(await request.body())
        subscriber_id = payload.get("subscriber_id")
        try:
            subscriber_id = str(UUID(subscriber_id))
            received_at = _timestamp(payload.get("received_at"), "received_at")
            with connection.transaction():
                payment = record_manual_payment(
                    connection,
                    tenant_id=principal.tenant_id,
                    subscriber_id=subscriber_id,
                    created_by=principal.user_id,
                    idempotency_key=idempotency_key,
                    amount=_decimal(payload.get("amount"), "amount"),
                    currency=payload.get("currency"),
                    channel=payload.get("channel"),
                    reference=payload.get("reference"),
                    reason=payload.get("reason"),
                    payer_name=payload.get("payer_name"),
                    received_at=received_at,
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', 'billing.payment.manual_recorded',
                              'payment', %s, %s, jsonb_build_object('channel', %s))
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        str(payment["id"]),
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        payment["channel"],
                    ),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Subscriber not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return _response(payment)

    @router.post("/operator/payment-intents")
    async def create_intent(
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        if not idempotency_key:
            raise HTTPException(status_code=400, detail="Idempotency-Key is required")
        payload = _payload(await request.body())
        try:
            subscriber_id = str(UUID(payload.get("subscriber_id")))
            provider = payload.get("provider")
            gateway_account_key = payload.get("gateway_account_key")
            if (
                not isinstance(provider, str)
                or (
                    provider != "sslcommerz"
                    and (
                        gateway_factory_registry is None
                        or not gateway_factory_registry.has_factory(provider)
                    )
                )
            ):
                raise HTTPException(
                    status_code=422,
                    detail="Payment provider adapter is not configured",
                )
            with connection.transaction():
                intent = create_payment_intent(
                    connection,
                    tenant_id=principal.tenant_id,
                    subscriber_id=subscriber_id,
                    created_by=principal.user_id,
                    idempotency_key=idempotency_key,
                    provider=provider,
                    gateway_account_key=gateway_account_key,
                    provider_order_reference=payload.get("provider_order_reference"),
                    amount=_decimal(payload.get("amount"), "amount"),
                    currency=payload.get("currency"),
                    expires_at=_timestamp(payload.get("expires_at"), "expires_at"),
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', 'billing.payment_intent.created',
                              'payment_intent', %s, %s,
                              jsonb_build_object(
                                  'provider', %s, 'gateway_account_key', %s
                              ))
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        str(intent["id"]),
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        provider, gateway_account_key,
                    ),
                )
        except HTTPException:
            raise
        except LookupError:
            raise HTTPException(status_code=404, detail="Subscriber not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return _response(intent)

    @router.post("/operator/payment-intents/{intent_id}/reconciliation")
    async def request_payment_reconciliation(
        intent_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(status_code=400, detail="A valid Idempotency-Key is required")
        try:
            intent_uuid = str(UUID(intent_id))
            request_key = "operator:" + hashlib.sha256(
                f"{principal.tenant_id}:{intent_uuid}:{idempotency_key}".encode()
            ).hexdigest()
            with connection.transaction():
                job = enqueue_payment_reconciliation(
                    connection,
                    tenant_id=principal.tenant_id,
                    intent_id=intent_uuid,
                    request_key=request_key,
                    reason="operator_requested",
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator',
                              'billing.payment_reconciliation.requested',
                              'payment_intent', %s, %s,
                              jsonb_build_object('job_id', %s))
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        intent_uuid,
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        job["id"],
                    ),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Payment intent not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return _response(job)

    @router.get("/operator/payments")
    def read_payments(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        subscriber_id: str | None = Query(default=None, max_length=36),
        channel: str | None = Query(default=None, max_length=32),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                list_payments(
                    connection, tenant_id=principal.tenant_id,
                    subscriber_id=subscriber_id, channel=channel,
                    limit=limit, offset=offset,
                )
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @router.get("/operator/payments/{payment_id}")
    def read_payment(
        payment_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_payment(connection, tenant_id=principal.tenant_id, payment_id=payment_id)
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Payment not found") from None

    @router.post("/webhooks/payments/{provider}/{account_key}")
    async def receive_tenant_gateway_event(
        provider: str,
        account_key: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        signature: str | None = Header(default=None, alias="X-Gateway-Signature"),
        timestamp: str | None = Header(default=None, alias="X-Gateway-Timestamp"),
    ):
        _enforce_gateway_webhook_rate_limit(
            connection, request=request, provider=provider, account_key=account_key,
        )
        if not signature or not timestamp:
            raise HTTPException(status_code=401, detail="Gateway signature headers are required")
        raw_body = await request.body()
        if len(raw_body) > 32_768:
            raise HTTPException(status_code=413, detail="Webhook body too large")
        account = resolve_active_payment_gateway_credential(
            connection, provider=provider, account_key=account_key,
        )
        if account is None:
            raise HTTPException(status_code=404, detail="Payment gateway account is not configured")
        if (
            gateway_factory_registry is None
            or not gateway_factory_registry.has_factory(provider)
        ):
            raise HTTPException(status_code=503, detail="Payment gateway adapter is unavailable")
        try:
            if credential_key_provider_factory is not None:
                key_provider = credential_key_provider_factory()
            else:
                from isp_radius.security.aws_kms import payment_gateway_credential_key_provider

                key_provider = payment_gateway_credential_key_provider()
            credentials = decrypt_gateway_credentials(
                account["encrypted"],
                tenant_id=account["tenant_id"],
                provider=account["provider"],
                account_key=account["account_key"],
                credential_version=account["credential_version"],
                key_provider=key_provider,
            )
            verifier = gateway_factory_registry.create_verifier(
                provider=provider,
                credentials=credentials,
                tenant_id=account["tenant_id"],
                account_key=account_key,
                credential_version=account["credential_version"],
            )
        except Exception:  # noqa: BLE001 - never expose credential or KMS details.
            raise HTTPException(
                status_code=503, detail="Payment gateway verification service unavailable"
            ) from None
        if verifier is None:
            raise HTTPException(status_code=503, detail="Payment gateway adapter is unavailable")
        try:
            event = verifier.verify_and_parse(
                raw_body=raw_body, signature=signature, timestamp=timestamp
            )
        except (PaymentVerificationError, ValueError):
            raise HTTPException(
                status_code=401, detail="Gateway signature verification failed"
            ) from None
        try:
            with connection.transaction():
                result = process_verified_gateway_event(
                    connection, tenant_id=account["tenant_id"], provider=provider,
                    gateway_account_key=account_key, event=event
                )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(result)

    return router
