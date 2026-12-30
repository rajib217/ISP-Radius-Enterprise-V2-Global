"""Authenticated operator APIs for importing and reconciling bank statements."""
from __future__ import annotations

import json
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from isp_radius.billing.reconciliation import (
    auto_match_statement_batch,
    get_reconciliation_report,
    get_statement_batch,
    import_statement_csv,
    list_statement_lines,
    list_statement_batches,
    list_statement_match_events,
    match_statement_line,
    reconcile_statement_batch,
    unmatch_statement_line,
)
from isp_radius.security.operator_auth import OperatorPrincipal


def _json_payload(body: bytes) -> dict[str, object]:
    if len(body) > 16_384:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid reconciliation request") from None
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Invalid reconciliation request")
    return value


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
            json.dumps(metadata),
        ),
    )


def create_reconciliation_router(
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

    @router.post("/operator/reconciliation/accounts/{account_id}/statements/import")
    async def import_statement(
        account_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        file_name: str | None = Header(default=None, alias="X-Filename"),
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        if not file_name:
            raise HTTPException(status_code=400, detail="X-Filename is required")
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "text/csv":
            raise HTTPException(status_code=415, detail="Content-Type must be text/csv")
        body = await request.body()
        if len(body) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Statement CSV exceeds 5 MiB")
        try:
            with connection.transaction():
                batch = import_statement_csv(
                    connection,
                    tenant_id=principal.tenant_id,
                    account_id=account_id,
                    imported_by=principal.user_id,
                    file_name=file_name,
                    csv_bytes=body,
                )
                if batch["created"]:
                    _audit(
                        connection,
                        principal=principal,
                        request=request,
                        action="billing.reconciliation.statement_imported",
                        target_type="bank_statement_batch",
                        target_id=str(batch["id"]),
                        metadata={
                            "account_id": str(batch["account_id"]),
                            "line_count": batch["line_count"],
                            "file_digest": batch["file_digest"],
                        },
                    )
        except LookupError:
            raise HTTPException(status_code=404, detail="Settlement account not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return _response(batch, status_code=201 if batch["created"] else 200)


    @router.get("/operator/reconciliation/statements")
    def read_statement_batches(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                list_statement_batches(
                    connection, tenant_id=principal.tenant_id, limit=limit, offset=offset
                )
            )
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid statement batch pagination") from None

    @router.get("/operator/reconciliation/statements/{batch_id}")
    def read_statement(
        batch_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_statement_batch(
                    connection, tenant_id=principal.tenant_id, batch_id=batch_id
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Statement batch not found") from None

    @router.get("/operator/reconciliation/statements/{batch_id}/lines")
    def read_statement_lines(
        batch_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                list_statement_lines(
                    connection,
                    tenant_id=principal.tenant_id,
                    batch_id=batch_id,
                    limit=limit,
                    offset=offset,
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Statement batch not found") from None

    @router.get("/operator/reconciliation/statements/{batch_id}/report")
    def read_reconciliation_report(
        batch_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_reconciliation_report(
                    connection, tenant_id=principal.tenant_id, batch_id=batch_id
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Statement batch not found") from None

    @router.get("/operator/reconciliation/statements/{batch_id}/match-events")
    def read_statement_match_events(
        batch_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                list_statement_match_events(
                    connection,
                    tenant_id=principal.tenant_id,
                    batch_id=batch_id,
                    limit=limit,
                    offset=offset,
                )
            )
        except (ValueError, LookupError):
            raise HTTPException(status_code=404, detail="Statement batch not found") from None

    @router.post("/operator/reconciliation/statements/{batch_id}/auto-match")
    async def auto_match_statement(
        batch_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        try:
            with connection.transaction():
                result = auto_match_statement_batch(
                    connection,
                    tenant_id=principal.tenant_id,
                    batch_id=batch_id,
                    actor_id=principal.user_id,
                )
                _audit(
                    connection,
                    principal=principal,
                    request=request,
                    action="billing.reconciliation.statement_auto_matched",
                    target_type="bank_statement_batch",
                    target_id=str(UUID(batch_id)),
                    metadata=result,
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Statement batch not found") from None
        except psycopg.errors.RaiseException as exc:
            raise HTTPException(
                status_code=409, detail="Automatic match failed integrity checks"
            ) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(result)

    @router.post("/operator/reconciliation/statements/{batch_id}/lines/{line_id}/match")
    async def match_statement(
        batch_id: str,
        line_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _json_payload(await request.body())
        try:
            with connection.transaction():
                result = match_statement_line(
                    connection,
                    tenant_id=principal.tenant_id,
                    batch_id=batch_id,
                    line_id=line_id,
                    source_type=payload.get("source_type"),
                    source_id=payload.get("source_id"),
                    matched_by=principal.user_id,
                    method="manual",
                    reason=payload.get("reason"),
                )
                _audit(
                    connection,
                    principal=principal,
                    request=request,
                    action="billing.reconciliation.statement_line_matched",
                    target_type="bank_statement_line",
                    target_id=str(result["statement_line_id"]),
                    metadata={
                        "match_id": str(result["id"]),
                        "source_type": result["source_type"],
                        "source_id": str(result["payment_id"] or result["refund_id"]),
                    },
                )
        except LookupError:
            raise HTTPException(
                status_code=404, detail="Statement line or source not found"
            ) from None
        except psycopg.errors.UniqueViolation:
            raise HTTPException(
                status_code=409, detail="Statement line or source is already matched"
            ) from None
        except psycopg.errors.RaiseException as exc:
            raise HTTPException(
                status_code=409, detail="Statement match failed integrity checks"
            ) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(result, status_code=201)

    @router.post("/operator/reconciliation/statements/{batch_id}/lines/{line_id}/unmatch")
    async def unmatch_statement(
        batch_id: str,
        line_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _json_payload(await request.body())
        try:
            with connection.transaction():
                result = unmatch_statement_line(
                    connection,
                    tenant_id=principal.tenant_id,
                    batch_id=batch_id,
                    line_id=line_id,
                    unmatched_by=principal.user_id,
                    reason=payload.get("reason"),
                )
                _audit(
                    connection,
                    principal=principal,
                    request=request,
                    action="billing.reconciliation.statement_line_unmatched",
                    target_type="bank_statement_line",
                    target_id=line_id,
                    metadata=result,
                )
        except LookupError:
            raise HTTPException(
                status_code=404, detail="Statement line or active match not found"
            ) from None
        except psycopg.errors.RaiseException as exc:
            raise HTTPException(
                status_code=409, detail="Statement match could not be reversed"
            ) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(result)

    @router.post("/operator/reconciliation/statements/{batch_id}/close")
    async def close_statement(
        batch_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        try:
            with connection.transaction():
                batch = reconcile_statement_batch(
                    connection,
                    tenant_id=principal.tenant_id,
                    batch_id=batch_id,
                    reconciled_by=principal.user_id,
                )
                _audit(
                    connection,
                    principal=principal,
                    request=request,
                    action="billing.reconciliation.statement_reconciled",
                    target_type="bank_statement_batch",
                    target_id=str(batch["id"]),
                    metadata={"status": batch["status"]},
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Statement batch not found") from None
        except psycopg.errors.RaiseException as exc:
            raise HTTPException(
                status_code=409, detail="Statement batch cannot be reconciled yet"
            ) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return _response(batch)

    return router
