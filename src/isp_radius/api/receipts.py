"""Authenticated operator APIs for issuing and reprinting immutable receipts."""
from __future__ import annotations

from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from isp_radius.billing.receipt_pdf import render_receipt_pdf
from isp_radius.billing.receipts import (
    get_payment_receipt,
    get_receipt,
    get_refund_receipt,
    issue_payment_receipt,
    issue_refund_receipt,
)
from isp_radius.security.operator_auth import OperatorPrincipal


def _response(value: dict[str, object], *, status_code: int = 200) -> JSONResponse:
    def encode(item):
        if hasattr(item, "isoformat"):
            return item.isoformat()
        if isinstance(item, UUID):
            return str(item)
        if isinstance(item, dict):
            return {key: encode(part) for key, part in item.items()}
        if isinstance(item, list):
            return [encode(part) for part in item]
        if hasattr(item, "as_tuple"):
            return format(item, "f")
        return item

    return JSONResponse(content=encode(value), status_code=status_code)


def create_receipt_router(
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

    @router.post("/operator/payments/{payment_id}/receipt")
    async def create_payment_receipt(
        payment_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        try:
            payment_id = str(UUID(payment_id))
            with connection.transaction():
                receipt = issue_payment_receipt(
                    connection,
                    tenant_id=principal.tenant_id,
                    payment_id=payment_id,
                    issued_by=principal.user_id,
                )
                if receipt["created"]:
                    connection.execute(
                        """
                        INSERT INTO operator_audit_events (
                            id, tenant_id, actor_user_id, actor_kind, action,
                            target_type, target_id, correlation_id, metadata
                        ) VALUES (%s, %s, %s, 'operator', 'billing.receipt.issued',
                                  'receipt', %s, %s,
                                  jsonb_build_object('source_type', 'payment',
                                                     'payment_id', %s,
                                                     'receipt_number', %s))
                        """,
                        (
                            str(uuid4()), principal.tenant_id, principal.user_id,
                            str(receipt["id"]),
                            request.headers.get("X-Request-ID", "")[:128] or None,
                            payment_id, receipt["receipt_number"],
                        ),
                    )
        except LookupError:
            raise HTTPException(status_code=404, detail="Payment not found") from None
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid payment identifier") from None
        return _response(receipt, status_code=201 if receipt["created"] else 200)

    @router.post("/operator/refunds/{refund_id}/receipt")
    async def create_refund_receipt(
        refund_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = None,
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        try:
            refund_id = str(UUID(refund_id))
            with connection.transaction():
                receipt = issue_refund_receipt(
                    connection,
                    tenant_id=principal.tenant_id,
                    refund_id=refund_id,
                    issued_by=principal.user_id,
                )
                if receipt["created"]:
                    connection.execute(
                        """
                        INSERT INTO operator_audit_events (
                            id, tenant_id, actor_user_id, actor_kind, action,
                            target_type, target_id, correlation_id, metadata
                        ) VALUES (%s, %s, %s, 'operator', 'billing.receipt.issued',
                                  'receipt', %s, %s,
                                  jsonb_build_object('source_type', 'refund',
                                                     'refund_id', %s,
                                                     'receipt_number', %s))
                        """,
                        (
                            str(uuid4()), principal.tenant_id, principal.user_id,
                            str(receipt["id"]),
                            request.headers.get("X-Request-ID", "")[:128] or None,
                            refund_id, receipt["receipt_number"],
                        ),
                    )
        except LookupError:
            raise HTTPException(status_code=404, detail="Refund not found") from None
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid refund identifier") from None
        return _response(receipt, status_code=201 if receipt["created"] else 200)

    @router.get("/operator/payments/{payment_id}/receipt")
    def read_payment_receipt(
        payment_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_payment_receipt(
                    connection, tenant_id=principal.tenant_id, payment_id=payment_id
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Payment receipt not found") from None

    @router.get("/operator/refunds/{refund_id}/receipt")
    def read_refund_receipt(
        refund_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_refund_receipt(
                    connection, tenant_id=principal.tenant_id, refund_id=refund_id
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Refund receipt not found") from None

    @router.get("/operator/receipts/{receipt_id}")
    def read_receipt(
        receipt_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_receipt(
                    connection, tenant_id=principal.tenant_id, receipt_id=receipt_id
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Receipt not found") from None

    @router.get("/operator/receipts/{receipt_id}/pdf")
    def download_receipt_pdf(
        receipt_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            receipt = get_receipt(
                connection, tenant_id=principal.tenant_id, receipt_id=receipt_id
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Receipt not found") from None
        pdf = render_receipt_pdf(receipt)
        filename = f"receipt-{receipt['receipt_number']}.pdf"
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'inline; filename="{filename}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return router
