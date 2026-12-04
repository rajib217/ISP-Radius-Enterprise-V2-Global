"""Authenticated operator payment allocation and customer-credit routes."""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from isp_radius.billing.allocations import (
    allocate_payment,
    get_invoice_balance,
    list_customer_credit,
)
from isp_radius.security.operator_auth import OperatorPrincipal


def _decimal(value: object) -> Decimal:
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail="amount must be a decimal string")
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise HTTPException(status_code=400, detail="amount is invalid") from None
    if not amount.is_finite():
        raise HTTPException(status_code=400, detail="amount must be finite")
    return amount


def _body(raw: bytes) -> dict[str, object]:
    if len(raw) > 16_384:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid allocation request") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid allocation request")
    return payload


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


def create_payment_allocation_router(
    *, database_dependency, require_permission, csrf_guard, origin_guard,
) -> APIRouter:
    router = APIRouter()
    database_injection = Depends(database_dependency)
    billing_write_injection = Depends(require_permission("billing:write"))
    billing_read_injection = Depends(require_permission("billing:read"))

    @router.post("/operator/payments/{payment_id}/allocations")
    async def create_allocation(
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
        payload = _body(await request.body())
        try:
            invoice_id = str(UUID(payload.get("invoice_id")))
            payment_id = str(UUID(payment_id))
            with connection.transaction():
                allocation = allocate_payment(
                    connection,
                    tenant_id=principal.tenant_id,
                    payment_id=payment_id,
                    invoice_id=invoice_id,
                    created_by=principal.user_id,
                    idempotency_key=idempotency_key,
                    amount=_decimal(payload.get("amount")),
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', 'billing.payment.allocated',
                              'payment_allocation', %s, %s,
                              jsonb_build_object('payment_id', %s, 'invoice_id', %s,
                                                 'amount', %s, 'currency', %s))
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        str(allocation["id"]),
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        str(allocation["payment_id"]), str(allocation["invoice_id"]),
                        format(allocation["amount"], "f"), allocation["currency"],
                    ),
                )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(allocation)

    @router.get("/operator/invoices/{invoice_id}/balance")
    def invoice_balance(
        invoice_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_invoice_balance(
                    connection, tenant_id=principal.tenant_id, invoice_id=invoice_id
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Invoice not found") from None

    @router.get("/operator/subscribers/{subscriber_id}/credit")
    def customer_credit(
        subscriber_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                list_customer_credit(
                    connection, tenant_id=principal.tenant_id, subscriber_id=subscriber_id
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Subscriber not found") from None

    return router
