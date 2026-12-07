"""Authenticated operator APIs for chart-of-accounts and posting-profile setup."""
from __future__ import annotations

import json
from datetime import date
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from isp_radius.billing.accounting_configuration import (
    configure_cash_flow_account_profile,
    configure_invoice_posting_profile,
    configure_payment_posting_profile,
    create_chart_account,
    list_cash_flow_account_profiles,
    list_chart_accounts,
    list_posting_profiles,
    update_chart_account,
)
from isp_radius.security.operator_auth import OperatorPrincipal


def _payload(body: bytes) -> dict[str, object]:
    if len(body) > 16_384:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(
            status_code=400, detail="Invalid accounting configuration request"
        ) from None
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Request body must be an object")
    return value


def _response(value: object, *, status_code: int = 200) -> JSONResponse:
    def encode(item):
        if isinstance(item, UUID):
            return str(item)
        if hasattr(item, "isoformat"):
            return item.isoformat()
        if isinstance(item, dict):
            return {key: encode(part) for key, part in item.items()}
        if isinstance(item, list):
            return [encode(part) for part in item]
        return item

    return JSONResponse(content=encode(value), status_code=status_code)


def _audit(
    connection: psycopg.Connection,
    *,
    principal: OperatorPrincipal,
    request: Request,
    action: str,
    target_type: str,
    target_id: str,
    metadata: dict[str, object],
) -> None:
    connection.execute(
        """
        INSERT INTO operator_audit_events (
            id, tenant_id, actor_user_id, actor_kind, action,
            target_type, target_id, correlation_id, metadata
        ) VALUES (%s, %s, %s, 'operator', %s, %s, %s, %s, %s)
        """,
        (
            str(uuid4()), principal.tenant_id, principal.user_id, action,
            target_type, target_id,
            request.headers.get("X-Request-ID", "")[:128] or None,
            json.dumps(metadata, default=str),
        ),
    )


def create_accounting_configuration_router(
    *,
    database_dependency,
    require_permission,
    csrf_guard,
    origin_guard,
) -> APIRouter:
    router = APIRouter()
    database_injection = Depends(database_dependency)
    billing_read_injection = Depends(require_permission("billing:read"))
    billing_write_injection = Depends(require_permission("billing:write"))

    @router.get("/operator/accounting/accounts")
    def read_chart_accounts(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=1_000_000),
        currency: str | None = Query(default=None, min_length=3, max_length=3),
        account_type: str | None = Query(default=None),
        is_active: bool | None = Query(default=None),
    ):
        try:
            return _response(
                list_chart_accounts(
                    connection,
                    tenant_id=principal.tenant_id,
                    limit=limit,
                    offset=offset,
                    currency=currency,
                    account_type=account_type,
                    is_active=is_active,
                )
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.post("/operator/accounting/accounts")
    async def create_account(
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _payload(await request.body())
        allowed = {"code", "name", "account_type", "currency"}
        if set(payload) != allowed:
            raise HTTPException(
                status_code=400, detail="Expected code, name, account_type and currency"
            )
        try:
            with connection.transaction():
                account = create_chart_account(
                    connection,
                    tenant_id=principal.tenant_id,
                    code=payload["code"],
                    name=payload["name"],
                    account_type=payload["account_type"],
                    currency=payload["currency"],
                )
                _audit(
                    connection,
                    principal=principal,
                    request=request,
                    action="billing.account.created",
                    target_type="chart_of_account",
                    target_id=str(account["id"]),
                    metadata={
                        "code": account["code"],
                        "account_type": account["account_type"],
                        "currency": account["currency"],
                    },
                )
        except psycopg.IntegrityError:
            raise HTTPException(
                status_code=409,
                detail="Account code already exists or violates an accounting constraint",
            ) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return _response(account, status_code=201)

    @router.patch("/operator/accounting/accounts/{account_id}")
    async def update_account(
        account_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _payload(await request.body())
        if not payload or set(payload) - {"name", "is_active"}:
            raise HTTPException(status_code=400, detail="Only name and is_active may be changed")
        try:
            with connection.transaction():
                account = update_chart_account(
                    connection,
                    tenant_id=principal.tenant_id,
                    account_id=account_id,
                    name=payload.get("name"),
                    is_active=payload.get("is_active"),
                )
                _audit(
                    connection,
                    principal=principal,
                    request=request,
                    action="billing.account.updated",
                    target_type="chart_of_account",
                    target_id=str(account["id"]),
                    metadata={"name": account["name"], "is_active": account["is_active"]},
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Account not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(account)

    @router.get("/operator/accounting/cash-flow-account-profiles")
    def read_cash_flow_account_profiles(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        return _response(
            list_cash_flow_account_profiles(
                connection, tenant_id=principal.tenant_id
            )
        )

    @router.post("/operator/accounting/cash-flow-account-profiles")
    async def create_cash_flow_account_profile(
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _payload(await request.body())
        allowed = {"account_id", "classification", "effective_from", "reason"}
        if set(payload) != allowed:
            raise HTTPException(
                status_code=400,
                detail="Expected account_id, classification, effective_from and reason",
            )
        try:
            with connection.transaction():
                profile = configure_cash_flow_account_profile(
                    connection,
                    tenant_id=principal.tenant_id,
                    account_id=payload["account_id"],
                    classification=payload["classification"],
                    effective_from=date.fromisoformat(payload["effective_from"]),
                    reason=payload["reason"],
                    configured_by=principal.user_id,
                )
                _audit(
                    connection,
                    principal=principal,
                    request=request,
                    action="billing.cash_flow_account_profile.configured",
                    target_type="cash_flow_account_profile",
                    target_id=str(profile["account_id"]),
                    metadata=profile,
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Account not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except (psycopg.IntegrityError, psycopg.errors.RaiseException):
            raise HTTPException(
                status_code=409,
                detail="Cash-flow account profile conflicts with existing effective dates",
            ) from None
        return _response(profile, status_code=201)

    @router.get("/operator/accounting/posting-profiles")
    def read_posting_profiles(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                list_posting_profiles(connection, tenant_id=principal.tenant_id)
            )
        except (ValueError, TypeError):
            raise HTTPException(status_code=404, detail="Tenant not found") from None

    @router.put("/operator/accounting/posting-profiles/invoices/{currency}")
    async def set_invoice_posting_profile(
        currency: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _payload(await request.body())
        allowed = {
            "receivable_account_id",
            "service_revenue_account_id",
            "tax_payable_account_id",
        }
        if (
            not {"receivable_account_id", "service_revenue_account_id"} <= set(payload)
            or set(payload) - allowed
        ):
            raise HTTPException(status_code=400, detail="Invalid invoice posting profile fields")
        try:
            with connection.transaction():
                profile = configure_invoice_posting_profile(
                    connection,
                    tenant_id=principal.tenant_id,
                    currency=currency,
                    receivable_account_id=payload["receivable_account_id"],
                    service_revenue_account_id=payload["service_revenue_account_id"],
                    tax_payable_account_id=payload.get("tax_payable_account_id"),
                )
                _audit(
                    connection,
                    principal=principal,
                    request=request,
                    action="billing.invoice_posting_profile.configured",
                    target_type="invoice_posting_profile",
                    target_id=f"{currency}",
                    metadata=profile,
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Posting account not found") from None
        except psycopg.IntegrityError:
            raise HTTPException(
                status_code=409,
                detail="Invoice posting profile violates an accounting constraint",
            ) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(profile)

    @router.put("/operator/accounting/posting-profiles/payments/{currency}/{channel}")
    async def set_payment_posting_profile(
        currency: str,
        channel: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _payload(await request.body())
        allowed = {"settlement_account_id", "customer_credit_account_id"}
        if set(payload) != allowed:
            raise HTTPException(
                status_code=400,
                detail="Expected settlement_account_id and customer_credit_account_id",
            )
        try:
            with connection.transaction():
                profile = configure_payment_posting_profile(
                    connection,
                    tenant_id=principal.tenant_id,
                    currency=currency,
                    channel=channel,
                    settlement_account_id=payload["settlement_account_id"],
                    customer_credit_account_id=payload["customer_credit_account_id"],
                )
                _audit(
                    connection,
                    principal=principal,
                    request=request,
                    action="billing.payment_posting_profile.configured",
                    target_type="payment_posting_profile",
                    target_id=f"{currency}:{channel}",
                    metadata=profile,
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Posting account not found") from None
        except psycopg.IntegrityError:
            raise HTTPException(
                status_code=409,
                detail="Payment posting profile violates an accounting constraint",
            ) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(profile)

    return router
