"""Authenticated operator payment allocation and reversal API routes."""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from isp_radius.billing.allocations import (
    create_payment_allocation,
    get_invoice_outstanding_balance,
    get_payment_allocation,
    get_payment_credit_balance,
    list_payment_allocations,
    reverse_payment_allocation,
)
from isp_radius.security.operator_auth import OperatorPrincipal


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


def _payload(body: bytes) -> dict[str, object]:
    if len(body) > 16_384:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid allocation request") from None
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Invalid allocation request")
    return value


def _response(value: object) -> JSONResponse:
    def encode(item):
        if isinstance(item, Decimal):
            return format(item, "f")
        if isinstance(item, UUID):
            return str(item)
        if hasattr(item, "isoformat"):
            return item.isoformat()
        if isinstance(item, dict):
            return {key: encode(part) for key, part in item.items()}
        if isinstance(item, list):
            return [encode(part) for part in item]
        return item

    return JSONResponse(content=encode(value))


def create_allocation_router(
    *,
    database_dependency,
    require_permission,
    csrf_guard,
    origin_guard,
) -> APIRouter:
    router = APIRouter()
    database_injection = Depends(database_dependency)
    billing_write_injection = Depends(require_permission("billing:write"))
    billing_read_injection = Depends(require_permission("billing:read"))

    @router.post("/operator/payments/{payment_id}/allocations")
    async def allocate_payment(
        payment_id: str,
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
            invoice_id = str(UUID(payload.get("invoice_id")))
            with connection.transaction():
                allocation = create_payment_allocation(
                    connection,
                    tenant_id=principal.tenant_id,
                    payment_id=payment_id,
                    invoice_id=invoice_id,
                    created_by=principal.user_id,
                    idempotency_key=idempotency_key,
                    amount=_decimal(payload.get("amount"), "amount"),
                    reason=payload.get("reason"),
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', 'billing.payment.allocated',
                              'payment_allocation', %s, %s,
                              jsonb_build_object('payment_id', %s, 'invoice_id', %s))
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        str(allocation["id"]),
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        payment_id, invoice_id,
                    ),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Payment or invoice not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(allocation)

    @router.post("/operator/payments/{payment_id}/allocations/{allocation_id}/reverse")
    async def reverse_allocation(
        payment_id: str,
        allocation_id: str,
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
            amount = _decimal(payload.get("amount"), "amount")
            with connection.transaction():
                allocation = get_payment_allocation(
                    connection, tenant_id=principal.tenant_id, allocation_id=allocation_id
                )
                if str(allocation["payment_id"]) != str(UUID(payment_id)):
                    raise LookupError("payment allocation not found in the active tenant")
                reversal = reverse_payment_allocation(
                    connection,
                    tenant_id=principal.tenant_id,
                    allocation_id=allocation_id,
                    created_by=principal.user_id,
                    idempotency_key=idempotency_key,
                    amount=amount,
                    reason=payload.get("reason"),
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', 'billing.payment_allocation.reversed',
                              'payment_allocation_reversal', %s, %s,
                              jsonb_build_object('allocation_id', %s))
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        str(reversal["id"]),
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        allocation_id,
                    ),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Payment allocation not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(reversal)

    @router.get("/operator/payments/{payment_id}/allocations")
    def read_allocations(
        payment_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                list_payment_allocations(
                    connection, tenant_id=principal.tenant_id,
                    payment_id=payment_id, limit=limit, offset=offset,
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Payment not found") from None

    @router.get("/operator/payments/{payment_id}/credit-balance")
    def read_payment_credit(
        payment_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_payment_credit_balance(
                    connection, tenant_id=principal.tenant_id, payment_id=payment_id
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Payment not found") from None

    @router.get("/operator/invoices/{invoice_id}/balance")
    def read_invoice_balance(
        invoice_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_invoice_outstanding_balance(
                    connection, tenant_id=principal.tenant_id, invoice_id=invoice_id
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Invoice not found") from None

    return router
