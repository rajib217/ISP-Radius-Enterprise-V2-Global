"""Authenticated operator invoice API routes."""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from isp_radius.billing.invoice_pdf import render_invoice_pdf

from isp_radius.billing.invoices import (
    InvoiceLineInput,
    create_invoice_draft,
    get_invoice,
    issue_invoice,
    list_invoices,
    void_invoice,
)
from isp_radius.persistence.operator_repository import operator_session_recently_mfa_verified
from isp_radius.security.operator_auth import OperatorPrincipal


def _decimal(value: object, field: str) -> Decimal:
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail=f"{field} must be a decimal string")
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        raise HTTPException(status_code=400, detail=f"{field} is invalid") from None
    if not parsed.is_finite():
        raise HTTPException(status_code=400, detail=f"{field} must be finite")
    return parsed


def _date(value: object, field: str, *, optional: bool = False) -> date | None:
    if value is None and optional:
        return None
    if (
        not isinstance(value, str) or len(value) != 10
        or value[4] != "-" or value[7] != "-"
    ):
        raise HTTPException(status_code=400, detail=f"{field} must use YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{field} must use YYYY-MM-DD") from None


def _payload(request_body: bytes) -> dict[str, object]:
    if len(request_body) > 32_768:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(request_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid invoice request") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid invoice request")
    return payload


def _response(invoice: dict[str, object]) -> JSONResponse:
    def encode(value):
        if isinstance(value, Decimal):
            return format(value, "f")
        if isinstance(value, UUID):
            return str(value)
        if isinstance(value, (date,)):
            return value.isoformat()
        if hasattr(value, "isoformat"):
            return value.isoformat()
        if isinstance(value, dict):
            return {key: encode(item) for key, item in value.items()}
        if isinstance(value, list):
            return [encode(item) for item in value]
        return value

    return JSONResponse(content=encode(invoice))


def create_invoice_router(
    *,
    database_dependency,
    require_permission,
    csrf_guard,
    origin_guard,
) -> APIRouter:
    router = APIRouter()
    database_injection = Depends(database_dependency)
    billing_write_injection = Depends(require_permission("billing:write"))
    invoice_read_injection = Depends(require_permission("invoices:read"))

    @router.post("/operator/invoices/drafts")
    async def create_draft(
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
            due_date = _date(payload.get("due_date"), "due_date")
            start = _date(payload.get("service_period_start"), "service_period_start", optional=True)
            end = _date(payload.get("service_period_end"), "service_period_end", optional=True)
            raw_lines = payload.get("lines")
            if not isinstance(raw_lines, list) or not 1 <= len(raw_lines) <= 100:
                raise ValueError("lines must contain between 1 and 100 items")
            lines = []
            for item in raw_lines:
                if not isinstance(item, dict):
                    raise TypeError("each invoice line must be an object")
                plan_id = item.get("service_plan_id")
                if plan_id is not None:
                    plan_id = str(UUID(plan_id))
                tax_rate = _decimal(item.get("tax_rate", "0"), "tax_rate")
                if tax_rate != 0:
                    raise HTTPException(
                        status_code=422,
                        detail="Tax calculation is disabled until tenant tax policy is configured",
                    )
                lines.append(
                    InvoiceLineInput(
                        description=item.get("description"),
                        quantity=_decimal(item.get("quantity"), "quantity"),
                        unit_price=_decimal(item.get("unit_price", "0"), "unit_price"),
                        discount_amount=_decimal(
                            item.get("discount_amount", "0"), "discount_amount"
                        ),
                        tax_rate=tax_rate,
                        service_plan_id=plan_id,
                    )
                )
            with connection.transaction():
                invoice = create_invoice_draft(
                    connection,
                    tenant_id=principal.tenant_id,
                    subscriber_id=subscriber_id,
                    created_by=principal.user_id,
                    idempotency_key=idempotency_key,
                    due_date=due_date,
                    service_period_start=start,
                    service_period_end=end,
                    lines=tuple(lines),
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', 'billing.invoice.draft_created',
                              'invoice', %s, %s, '{}'::jsonb)
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        str(invoice["id"]),
                        request.headers.get("X-Request-ID", "")[:128] or None,
                    ),
                )
        except (ValueError, TypeError, LookupError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return _response(invoice)

    @router.post("/operator/invoices/{invoice_id}/issue")
    async def issue_draft(
        invoice_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _payload(await request.body())
        issue_date = _date(payload.get("issue_date"), "issue_date")
        try:
            with connection.transaction():
                invoice = issue_invoice(
                    connection,
                    tenant_id=principal.tenant_id,
                    invoice_id=invoice_id,
                    issue_date=issue_date,
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', 'billing.invoice.issued',
                              'invoice', %s, %s, jsonb_build_object('invoice_number', %s))
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        invoice_id, request.headers.get("X-Request-ID", "")[:128] or None,
                        invoice["invoice_number"],
                    ),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Invoice not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(invoice)


    @router.post("/operator/invoices/{invoice_id}/void")
    async def void_issued_invoice(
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
        if not operator_session_recently_mfa_verified(
            connection, session_id=principal.session_id, max_age_seconds=600,
        ):
            raise HTTPException(status_code=403, detail="Recent MFA verification is required")
        payload = _payload(await request.body())
        try:
            invoice_id = str(UUID(invoice_id))
            with connection.transaction():
                invoice = void_invoice(
                    connection,
                    tenant_id=principal.tenant_id,
                    invoice_id=invoice_id,
                    voided_by=principal.user_id,
                    idempotency_key=idempotency_key,
                    reason=payload.get("reason"),
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', 'billing.invoice.voided',
                              'invoice', %s, %s,
                              jsonb_build_object(
                                  'invoice_number', %s, 'reversal_journal_entry_id', %s
                              ))
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        invoice_id, request.headers.get("X-Request-ID", "")[:128] or None,
                        invoice["invoice_number"], str(invoice["reversal_journal_entry_id"]),
                    ),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Invoice not found") from None
        except psycopg.errors.UniqueViolation:
            raise HTTPException(status_code=409, detail="Invoice void request already exists") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(invoice)

    @router.get("/operator/invoices")
    def read_invoices(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = invoice_read_injection,
        status_filter: str | None = Query(default=None, alias="status"),
        subscriber_id: str | None = Query(default=None, max_length=36),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            result = list_invoices(
                connection,
                tenant_id=principal.tenant_id,
                status=status_filter,
                subscriber_id=subscriber_id,
                limit=limit,
                offset=offset,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return _response(result)

    @router.get("/operator/invoices/{invoice_id}/pdf")
    def download_invoice_pdf(
        invoice_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = invoice_read_injection,
    ):
        try:
            invoice = get_invoice(
                connection, tenant_id=principal.tenant_id, invoice_id=invoice_id
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Invoice not found") from None
        if invoice["status"] not in {"issued", "void"}:
            raise HTTPException(
                status_code=409, detail="Only issued invoices can be exported as PDF"
            )
        pdf = render_invoice_pdf(invoice)
        filename = f"invoice-{invoice['invoice_number']}.pdf"
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/invoices/{invoice_id}")
    def read_invoice(
        invoice_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = invoice_read_injection,
    ):
        try:
            return _response(
                get_invoice(connection, tenant_id=principal.tenant_id, invoice_id=invoice_id)
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Invoice not found") from None

    return router
