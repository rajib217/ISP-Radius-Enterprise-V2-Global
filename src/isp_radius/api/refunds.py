"""Authenticated operator APIs for recording and reading manual payment refunds."""
from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from isp_radius.billing.refund_approvals import (
    create_refund_approval_request,
    decide_refund_approval_request,
    get_refund_approval_events,
    get_refund_approval_request,
    list_refund_approval_requests,
)
from isp_radius.billing.refunds import list_payment_refunds, record_manual_refund
from isp_radius.persistence.operator_repository import operator_session_recently_mfa_verified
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


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail="refunded_at must be an ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=400, detail="refunded_at is invalid") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise HTTPException(status_code=400, detail="refunded_at must include a timezone")
    return parsed


def _payload(body: bytes) -> dict[str, object]:
    if len(body) > 16_384:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid refund request") from None
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Invalid refund request")
    return value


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


def create_refund_router(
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
    refund_approval_injection = Depends(require_permission("billing:refund:approve"))

    @router.post("/operator/payments/{payment_id}/refunds/manual")
    async def create_manual_refund(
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
            payment_id = str(UUID(payment_id))
            with connection.transaction():
                refund = record_manual_refund(
                    connection,
                    tenant_id=principal.tenant_id,
                    payment_id=payment_id,
                    created_by=principal.user_id,
                    idempotency_key=idempotency_key,
                    amount=_decimal(payload.get("amount")),
                    refund_channel=payload.get("refund_channel"),
                    external_reference=payload.get("external_reference"),
                    reason=payload.get("reason"),
                    refunded_at=_timestamp(payload.get("refunded_at")),
                    approval_request_id=payload.get("approval_request_id"),
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', 'billing.payment.refund_recorded',
                              'payment_refund', %s, %s,
                              jsonb_build_object('payment_id', %s, 'refund_channel', %s))
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        str(refund["id"]),
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        payment_id, refund["refund_channel"],
                    ),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Payment not found") from None
        except psycopg.errors.UniqueViolation:
            raise HTTPException(
                status_code=409,
                detail="Refund reference or idempotency key already exists",
            ) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(refund)


    @router.post("/operator/payments/{payment_id}/refund-approval-requests")
    async def create_refund_request(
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
            with connection.transaction():
                approval = create_refund_approval_request(
                    connection, tenant_id=principal.tenant_id, payment_id=payment_id,
                    requester_user_id=principal.user_id, idempotency_key=idempotency_key,
                    amount=_decimal(payload.get("amount")),
                    refund_channel=payload.get("refund_channel"),
                    external_reference=payload.get("external_reference"),
                    reason=payload.get("reason"),
                    refunded_at=_timestamp(payload.get("refunded_at")),
                )
                connection.execute(
                    """INSERT INTO operator_audit_events (
                         id,tenant_id,actor_user_id,actor_kind,action,target_type,target_id,
                         correlation_id,metadata)
                       VALUES (%s,%s,%s,'operator','billing.payment.refund_requested',
                               'payment_refund_approval',%s,%s,
                               jsonb_build_object('payment_id',%s,'amount',%s))""",
                    (str(uuid4()),principal.tenant_id,principal.user_id,str(approval["id"]),
                     request.headers.get("X-Request-ID","")[:128] or None,
                     str(approval["payment_id"]),str(approval["amount"])),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Payment not found") from None
        except psycopg.errors.UniqueViolation:
            raise HTTPException(status_code=409, detail="Refund reference already exists") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(approval)


    @router.get("/operator/refund-approval-requests")
    def read_refund_approval_queue(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        status: str | None = Query(default=None, max_length=16),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(list_refund_approval_requests(
                connection, tenant_id=principal.tenant_id,
                status=status, limit=limit, offset=offset,
            ))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @router.get("/operator/refund-approval-requests/{request_id}")
    def read_refund_approval_detail(
        request_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            approval = get_refund_approval_request(
                connection, tenant_id=principal.tenant_id, request_id=request_id,
            )
            approval["events"] = get_refund_approval_events(
                connection, tenant_id=principal.tenant_id, request_id=request_id,
            )
            return _response(approval)
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Refund approval request not found") from None

    @router.post("/operator/refund-approval-requests/{request_id}/decision")
    async def decide_refund_request(
        request_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = refund_approval_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        if not operator_session_recently_mfa_verified(
            connection, session_id=principal.session_id, max_age_seconds=600,
        ):
            raise HTTPException(status_code=403, detail="Recent MFA verification is required")
        payload = _payload(await request.body())
        decision = payload.get("decision")
        if decision not in {"approve", "reject"}:
            raise HTTPException(status_code=400, detail="decision must be approve or reject")
        try:
            with connection.transaction():
                approval = decide_refund_approval_request(
                    connection, tenant_id=principal.tenant_id, request_id=request_id,
                    approver_user_id=principal.user_id, approve=decision == "approve",
                    decision_reason=payload.get("reason"),
                )
                connection.execute(
                    """INSERT INTO operator_audit_events (
                         id,tenant_id,actor_user_id,actor_kind,action,target_type,target_id,
                         correlation_id,metadata)
                       VALUES (%s,%s,%s,'operator',%s,'payment_refund_approval',%s,%s,
                               jsonb_build_object('decision',%s))""",
                    (str(uuid4()),principal.tenant_id,principal.user_id,
                     "billing.payment.refund_" + str(approval["status"]),
                     str(approval["id"]),request.headers.get("X-Request-ID","")[:128] or None,
                     decision),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Refund approval request not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(approval)

    @router.get("/operator/payments/{payment_id}/refunds")
    def read_payment_refunds(
        payment_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                list_payment_refunds(
                    connection,
                    tenant_id=principal.tenant_id,
                    payment_id=payment_id,
                    limit=limit,
                    offset=offset,
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Payment not found") from None

    return router
