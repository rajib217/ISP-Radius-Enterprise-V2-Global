"""Authenticated operator APIs for fiscal-period close and trial-balance reports."""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from isp_radius.finance.periods import (
    close_fiscal_period,
    configure_fiscal_period_closing_profile,
    get_fiscal_period_closure,
    get_fiscal_period_trial_balance,
    get_live_trial_balance,
    list_fiscal_period_closures,
    list_fiscal_period_closing_profiles,
)
from isp_radius.security.operator_auth import OperatorPrincipal


def _payload(body: bytes) -> dict[str, object]:
    if len(body) > 16_384:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid fiscal-period request") from None
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Invalid fiscal-period request")
    return value


def _date_field(payload: dict[str, object], key: str) -> date:
    raw = payload.get(key)
    if not isinstance(raw, str):
        raise TypeError(f"{key} must use YYYY-MM-DD format")
    parsed = date.fromisoformat(raw)
    if parsed.isoformat() != raw:
        raise ValueError(f"{key} must use YYYY-MM-DD format")
    return parsed


def _response(value: object, *, status_code: int = 200) -> JSONResponse:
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

    return JSONResponse(content=encode(value), status_code=status_code)


def _audit(
    connection: psycopg.Connection,
    *,
    principal: OperatorPrincipal,
    request: Request,
    action: str,
    target_id: str,
    metadata: dict[str, object],
    target_type: str = "fiscal_period_closure",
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
            target_type, target_id, request.headers.get("X-Request-ID", "")[:128] or None,
            json.dumps(metadata, default=str),
        ),
    )


def create_fiscal_period_router(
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

    @router.post("/operator/finance/fiscal-periods/close")
    async def close_period(
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _payload(await request.body())
        try:
            period_start = _date_field(payload, "period_start")
            period_end = _date_field(payload, "period_end")
            close_income_statement = payload.get("close_income_statement", False)
            if not isinstance(close_income_statement, bool):
                raise TypeError("close_income_statement must be a boolean")
            with connection.transaction():
                result = close_fiscal_period(
                    connection,
                    tenant_id=principal.tenant_id,
                    closed_by=principal.user_id,
                    period_start=period_start,
                    period_end=period_end,
                    reason=payload.get("reason"),
                    close_income_statement=close_income_statement,
                )
                if result["created"]:
                    _audit(
                        connection,
                        principal=principal,
                        request=request,
                        action="finance.fiscal_period.closed",
                        target_id=str(result["id"]),
                        metadata={
                            "period_start": period_start.isoformat(),
                            "period_end": period_end.isoformat(),
                            "timezone": result["timezone"],
                            "income_statement_closed": result["income_statement_closed"],
                            "closing_entries": result["closing_entries"],
                        },
                    )
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        return _response(result, status_code=201 if result["created"] else 200)

    @router.get("/operator/finance/fiscal-periods/closing-profiles")
    def read_closing_profiles(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        return _response(
            list_fiscal_period_closing_profiles(
                connection, tenant_id=principal.tenant_id
            )
        )

    @router.put("/operator/finance/fiscal-periods/closing-profiles/{currency}")
    async def set_closing_profile(
        currency: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _payload(await request.body())
        if set(payload) != {"retained_earnings_account_id"}:
            raise HTTPException(
                status_code=400,
                detail="Expected retained_earnings_account_id",
            )
        try:
            with connection.transaction():
                profile = configure_fiscal_period_closing_profile(
                    connection,
                    tenant_id=principal.tenant_id,
                    currency=currency,
                    retained_earnings_account_id=payload["retained_earnings_account_id"],
                    updated_by=principal.user_id,
                )
                _audit(
                    connection,
                    principal=principal,
                    request=request,
                    action="finance.fiscal_period_closing_profile.configured",
                    target_type="fiscal_period_closing_profile",
                    target_id=currency,
                    metadata=profile,
                )
        except LookupError:
            raise HTTPException(
                status_code=404, detail="Retained-earnings account not found"
            ) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(profile)

    @router.get("/operator/finance/fiscal-periods/closures")
    def read_period_closures(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                list_fiscal_period_closures(
                    connection,
                    tenant_id=principal.tenant_id,
                    limit=limit,
                    offset=offset,
                )
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.get("/operator/finance/fiscal-periods/closures/{closure_id}")
    def read_period_closure(
        closure_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_fiscal_period_closure(
                    connection, tenant_id=principal.tenant_id, closure_id=closure_id
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Fiscal-period closure not found") from None

    @router.get("/operator/finance/fiscal-periods/closures/{closure_id}/trial-balance")
    def read_closed_trial_balance(
        closure_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_fiscal_period_trial_balance(
                    connection, tenant_id=principal.tenant_id, closure_id=closure_id
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Fiscal-period closure not found") from None

    @router.get("/operator/finance/reports/trial-balance")
    def read_live_trial_balance(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_live_trial_balance(
                    connection, tenant_id=principal.tenant_id, as_of=as_of
                )
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    return router
