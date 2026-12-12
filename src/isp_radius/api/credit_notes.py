"""Authenticated operator APIs for issuing and reading credit notes."""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from isp_radius.billing.credit_notes import (
    get_credit_note,
    issue_credit_note,
    list_invoice_credit_notes,
)
from isp_radius.billing.credit_note_pdf import render_credit_note_pdf
from isp_radius.billing.invoices import get_invoice
from isp_radius.security.operator_auth import OperatorPrincipal


def _decimal(value: object) -> Decimal:
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail="amount must be a decimal string")
    try:
        parsed = Decimal(value)
    except InvalidOperation:
        raise HTTPException(status_code=400, detail="amount is invalid") from None
    if not parsed.is_finite():
        raise HTTPException(status_code=400, detail="amount must be finite")
    return parsed


def _payload(body: bytes) -> dict[str, object]:
    if len(body) > 16_384:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid credit note request") from None
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Invalid credit note request")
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


def create_credit_note_router(
    *,
    database_dependency,
    require_permission,
    csrf_guard,
    origin_guard,
) -> APIRouter:
    router = APIRouter()
    database_injection = Depends(database_dependency)
    billing_write_injection = Depends(require_permission("billing:write"))
    billing_read_injection = Depends(require_permission("invoices:read"))

    @router.post("/operator/invoices/{invoice_id}/credit-notes")
    async def create_credit_note(
        invoice_id: str,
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
            invoice_id = str(UUID(invoice_id))
            with connection.transaction():
                credit_note = issue_credit_note(
                    connection,
                    tenant_id=principal.tenant_id,
                    invoice_id=invoice_id,
                    created_by=principal.user_id,
                    idempotency_key=idempotency_key,
                    amount=_decimal(payload.get("amount")),
                    reason=payload.get("reason"),
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', 'billing.invoice.credit_note_issued',
                              'credit_note', %s, %s,
                              jsonb_build_object('invoice_id', %s, 'credit_note_number', %s))
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        str(credit_note["id"]),
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        invoice_id, credit_note["credit_note_number"],
                    ),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Invoice not found") from None
        except psycopg.errors.UniqueViolation:
            raise HTTPException(
                status_code=409,
                detail="Credit note idempotency key or number already exists",
            ) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(credit_note)

    @router.get("/operator/invoices/{invoice_id}/credit-notes")
    def read_credit_notes(
        invoice_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                list_invoice_credit_notes(
                    connection,
                    tenant_id=principal.tenant_id,
                    invoice_id=invoice_id,
                    limit=limit,
                    offset=offset,
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Invoice not found") from None

    @router.get("/operator/credit-notes/{credit_note_id}/pdf")
    def download_credit_note_pdf(
        credit_note_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            credit_note = get_credit_note(
                connection,
                tenant_id=principal.tenant_id,
                credit_note_id=credit_note_id,
            )
            invoice = get_invoice(
                connection,
                tenant_id=principal.tenant_id,
                invoice_id=str(credit_note["invoice_id"]),
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Credit note not found") from None
        pdf = render_credit_note_pdf(credit_note, invoice)
        filename = f"credit-note-{credit_note['credit_note_number']}.pdf"
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return router
