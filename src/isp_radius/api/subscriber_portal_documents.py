"""Read-only subscriber-owned invoice and receipt APIs."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from ipaddress import ip_address
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from isp_radius.billing.invoice_pdf import render_invoice_pdf
from isp_radius.billing.receipt_pdf import render_receipt_pdf
from isp_radius.persistence.subscriber_portal_repository import (
    get_subscriber_portal_invoice,
    get_subscriber_portal_receipt,
    list_subscriber_portal_invoices,
    list_subscriber_portal_receipts,
    record_subscriber_portal_document_access,
)


def _encode(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (date,)) or hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _encode(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_encode(item) for item in value]
    return value


def _json(value) -> JSONResponse:
    return JSONResponse(
        content=_encode(value),
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


def _audit_remote_ip(request: Request) -> str | None:
    value = request.client.host if request.client else None
    if not value:
        return None
    try:
        parsed = ip_address(value)
        if getattr(parsed, "scope_id", None) is not None:
            return None
        return str(parsed)
    except ValueError:
        return None


def _audit_correlation_id(request: Request) -> str | None:
    value = request.headers.get("X-Request-ID")
    if (
        value is None or not 1 <= len(value) <= 128 or not value.isascii()
        or any(not (character.isalnum() or character in "._:-") for character in value)
    ):
        return None
    return value


def _pdf(content: bytes, *, filename: str) -> Response:
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


def create_subscriber_portal_document_router(
    *, database_dependency, session_dependency,
) -> APIRouter:
    router = APIRouter()
    database_injection = Depends(database_dependency)
    session_injection = Depends(session_dependency)

    def audit(
        request: Request, connection: psycopg.Connection, session, action: str,
        *, metadata: dict[str, object] | None = None,
    ):
        record_subscriber_portal_document_access(
            connection,
            session=session,
            action=action,
            remote_ip=_audit_remote_ip(request),
            user_agent=request.headers.get("user-agent"),
            correlation_id=_audit_correlation_id(request),
            metadata=metadata,
        )

    @router.get("/subscriber-portal/invoices")
    def read_invoices(
        request: Request,
        connection: psycopg.Connection = database_injection,
        session: dict[str, object] = session_injection,
        limit: int = Query(default=25, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            with connection.transaction():
                result = list_subscriber_portal_invoices(
                    connection, tenant_id=str(session["tenant_id"]),
                    subscriber_id=str(session["subscriber_id"]),
                    limit=limit, offset=offset,
                )
                audit(
                    request, connection, session, "subscriber_portal.invoice.list",
                    metadata={"outcome": "returned", "result_count": len(result["items"])},
                )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return _json(result)

    @router.get("/subscriber-portal/invoices/{invoice_id}")
    def read_invoice(
        invoice_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        session: dict[str, object] = session_injection,
    ):
        try:
            with connection.transaction():
                try:
                    invoice = get_subscriber_portal_invoice(
                        connection, tenant_id=str(session["tenant_id"]),
                        subscriber_id=str(session["subscriber_id"]), invoice_id=invoice_id,
                    )
                except LookupError:
                    invoice = None
                audit(
                    request, connection, session, "subscriber_portal.invoice.read",
                    metadata={"outcome": "returned" if invoice is not None else "not_found"},
                )
        except ValueError:
            raise HTTPException(status_code=404, detail="Invoice not found") from None
        if invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        return _json(invoice)

    @router.get("/subscriber-portal/invoices/{invoice_id}/pdf")
    def download_invoice_pdf(
        invoice_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        session: dict[str, object] = session_injection,
    ):
        try:
            with connection.transaction():
                try:
                    invoice = get_subscriber_portal_invoice(
                        connection, tenant_id=str(session["tenant_id"]),
                        subscriber_id=str(session["subscriber_id"]), invoice_id=invoice_id,
                    )
                except LookupError:
                    invoice = None
                audit(
                    request, connection, session, "subscriber_portal.invoice.pdf",
                    metadata={
                        "outcome": "returned"
                        if invoice is not None and invoice["status"] in {"issued", "void"}
                        else "not_found"
                    },
                )
        except ValueError:
            raise HTTPException(status_code=404, detail="Invoice not found") from None
        if invoice is None or invoice["status"] not in {"issued", "void"}:
            raise HTTPException(status_code=404, detail="Invoice not found")
        return _pdf(
            render_invoice_pdf(invoice),
            filename=f"invoice-{invoice['invoice_number']}.pdf",
        )

    @router.get("/subscriber-portal/receipts")
    def read_receipts(
        request: Request,
        connection: psycopg.Connection = database_injection,
        session: dict[str, object] = session_injection,
        limit: int = Query(default=25, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            with connection.transaction():
                result = list_subscriber_portal_receipts(
                    connection, tenant_id=str(session["tenant_id"]),
                    subscriber_id=str(session["subscriber_id"]),
                    limit=limit, offset=offset,
                )
                audit(
                    request, connection, session, "subscriber_portal.receipt.list",
                    metadata={"outcome": "returned", "result_count": len(result["items"])},
                )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return _json(result)

    @router.get("/subscriber-portal/receipts/{receipt_id}")
    def read_receipt(
        receipt_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        session: dict[str, object] = session_injection,
    ):
        try:
            with connection.transaction():
                try:
                    receipt = get_subscriber_portal_receipt(
                        connection, tenant_id=str(session["tenant_id"]),
                        subscriber_id=str(session["subscriber_id"]), receipt_id=receipt_id,
                    )
                except LookupError:
                    receipt = None
                audit(
                    request, connection, session, "subscriber_portal.receipt.read",
                    metadata={"outcome": "returned" if receipt is not None else "not_found"},
                )
        except ValueError:
            raise HTTPException(status_code=404, detail="Receipt not found") from None
        if receipt is None:
            raise HTTPException(status_code=404, detail="Receipt not found")
        return _json(receipt)

    @router.get("/subscriber-portal/receipts/{receipt_id}/pdf")
    def download_receipt_pdf(
        receipt_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        session: dict[str, object] = session_injection,
    ):
        try:
            with connection.transaction():
                try:
                    receipt = get_subscriber_portal_receipt(
                        connection, tenant_id=str(session["tenant_id"]),
                        subscriber_id=str(session["subscriber_id"]), receipt_id=receipt_id,
                    )
                except LookupError:
                    receipt = None
                audit(
                    request, connection, session, "subscriber_portal.receipt.pdf",
                    metadata={"outcome": "returned" if receipt is not None else "not_found"},
                )
        except ValueError:
            raise HTTPException(status_code=404, detail="Receipt not found") from None
        if receipt is None:
            raise HTTPException(status_code=404, detail="Receipt not found")
        return _pdf(
            render_receipt_pdf(receipt),
            filename=f"receipt-{receipt['receipt_number']}.pdf",
        )

    return router
