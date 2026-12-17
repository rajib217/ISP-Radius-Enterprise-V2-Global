"""Tenant-scoped operator APIs for recurring accounting report delivery."""
from __future__ import annotations

import json
from datetime import UTC, datetime, time
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request

from isp_radius.billing.report_schedules import next_occurrence, validate_schedule
from isp_radius.security.operator_auth import OperatorPrincipal


def _request_payload(raw: bytes) -> dict[str, object]:
    if len(raw) > 16_384:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid report schedule request") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Request must be a JSON object")
    return payload


def _schedule_view(row) -> dict[str, object]:
    return {
        "id": str(row[0]),
        "report_type": row[1],
        "frequency": row[2],
        "send_time": row[3].strftime("%H:%M"),
        "timezone": row[4],
        "weekday": row[5],
        "month_day": row[6],
        "format": row[7],
        "is_active": row[8],
        "next_run_at": row[9].isoformat() if row[9] else None,
        "last_run_at": row[10].isoformat() if row[10] else None,
        "recipient_user_id": str(row[11]),
        "recipient_email": row[12],
        "created_at": row[13].isoformat() if row[13] else None,
    }


def create_accounting_report_schedule_router(
    *, database_dependency, require_permission, csrf_guard, origin_guard,
) -> APIRouter:
    router = APIRouter()
    database_injection = Depends(database_dependency)
    billing_read_injection = Depends(require_permission("billing:read"))

    @router.get("/operator/report-schedules/accounting")
    def list_schedules(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        rows = connection.execute(
            """SELECT schedule.id, schedule.report_type, schedule.frequency,
                      schedule.send_time, schedule.timezone, schedule.weekday,
                      schedule.month_day, schedule.report_format, schedule.is_active,
                      schedule.next_run_at, schedule.last_run_at,
                      schedule.recipient_user_id, recipient.email, schedule.created_at
                 FROM accounting_report_schedules schedule
                 JOIN operator_users recipient ON recipient.id = schedule.recipient_user_id
                WHERE schedule.tenant_id = %s
                ORDER BY schedule.created_at DESC, schedule.id""",
            (principal.tenant_id,),
        ).fetchall()
        return {"items": [_schedule_view(row) for row in rows]}

    @router.post("/operator/report-schedules/accounting", status_code=201)
    async def create_schedule(
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        origin_guard(request)
        csrf_guard(request, principal, request.headers.get("X-CSRF-Token"))
        payload = _request_payload(await request.body())
        try:
            report_type = payload.get("report_type")
            if report_type not in {"balance_sheet", "income_statement", "cash_flow_statement"}:
                raise ValueError("unsupported report_type")
            frequency = payload.get("frequency")
            timezone = payload.get("timezone")
            send_time_value = payload.get("send_time")
            if not isinstance(timezone, str) or not isinstance(send_time_value, str):
                raise ValueError("timezone and send_time are required")
            if len(send_time_value) != 5:
                raise ValueError("send_time must use HH:MM")
            send_time = time.fromisoformat(send_time_value)
            weekday = payload.get("weekday")
            month_day = payload.get("month_day")
            if weekday is not None and (isinstance(weekday, bool) or not isinstance(weekday, int)):
                raise ValueError("weekday must be an integer")
            if month_day is not None and (isinstance(month_day, bool) or not isinstance(month_day, int)):
                raise ValueError("month_day must be an integer")
            validate_schedule(
                frequency=frequency, timezone=timezone, send_time=send_time,
                weekday=weekday, month_day=month_day,
            )
            raw_recipient_id = payload.get("recipient_user_id")
            if not isinstance(raw_recipient_id, str):
                raise ValueError("recipient_user_id is required and must be a UUID")
            recipient_user_id = str(UUID(raw_recipient_id))
            now = datetime.now(UTC)
            next_run_at = next_occurrence(
                after=now, frequency=frequency, timezone=timezone,
                send_time=send_time, weekday=weekday, month_day=month_day,
            )
            schedule_id = str(uuid4())
            with connection.transaction():
                recipient = connection.execute(
                    """SELECT 1
                         FROM operator_users user_record
                         JOIN operator_tenant_memberships membership
                           ON membership.user_id = user_record.id
                        WHERE user_record.id = %s AND user_record.status = 'active'
                          AND membership.tenant_id = %s AND membership.status = 'active'
                          AND membership.role IN ('owner', 'admin', 'billing', 'viewer')""",
                    (recipient_user_id, principal.tenant_id),
                ).fetchone()
                if recipient is None:
                    raise HTTPException(
                        status_code=422,
                        detail="Recipient must be an active operator in this tenant",
                    )
                connection.execute(
                    """INSERT INTO accounting_report_schedules (
                           id, tenant_id, recipient_user_id, created_by_user_id,
                           report_type, frequency, send_time, timezone, weekday,
                           month_day, next_run_at
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        schedule_id, principal.tenant_id, recipient_user_id,
                        principal.user_id, report_type, frequency, send_time,
                        timezone, weekday, month_day, next_run_at,
                    ),
                )
                connection.execute(
                    """INSERT INTO operator_audit_events (
                           id, tenant_id, actor_user_id, actor_kind, action,
                           target_type, target_id, metadata
                       ) VALUES (%s, %s, %s, 'operator', 'accounting.report_schedule.created',
                                 'accounting_report_schedule', %s, %s::jsonb)""",
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        schedule_id,
                        json.dumps({"report_type": report_type, "frequency": frequency}),
                    ),
                )
                row = connection.execute(
                    """SELECT schedule.id, schedule.report_type, schedule.frequency,
                              schedule.send_time, schedule.timezone, schedule.weekday,
                              schedule.month_day, schedule.report_format, schedule.is_active,
                              schedule.next_run_at, schedule.last_run_at,
                              schedule.recipient_user_id, recipient.email, schedule.created_at
                         FROM accounting_report_schedules schedule
                         JOIN operator_users recipient ON recipient.id = schedule.recipient_user_id
                        WHERE schedule.id = %s AND schedule.tenant_id = %s""",
                    (schedule_id, principal.tenant_id),
                ).fetchone()
            return _schedule_view(row)
        except HTTPException:
            raise
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @router.post("/operator/report-schedules/accounting/{schedule_id}/pause")
    async def pause_schedule(
        schedule_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        origin_guard(request)
        csrf_guard(request, principal, request.headers.get("X-CSRF-Token"))
        try:
            normalized = str(UUID(schedule_id))
        except ValueError:
            raise HTTPException(status_code=404, detail="Report schedule not found") from None
        with connection.transaction():
            row = connection.execute(
                """UPDATE accounting_report_schedules
                      SET is_active = false, updated_at = now()
                    WHERE id = %s AND tenant_id = %s
                    RETURNING id""",
                (normalized, principal.tenant_id),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Report schedule not found")
            connection.execute(
                """INSERT INTO operator_audit_events (
                       id, tenant_id, actor_user_id, actor_kind, action,
                       target_type, target_id, metadata
                   ) VALUES (%s, %s, %s, 'operator', 'accounting.report_schedule.paused',
                             'accounting_report_schedule', %s, '{}'::jsonb)""",
                (str(uuid4()), principal.tenant_id, principal.user_id, normalized),
            )
        return {"id": normalized, "is_active": False}

    @router.post("/operator/report-schedules/accounting/{schedule_id}/resume")
    async def resume_schedule(
        schedule_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        origin_guard(request)
        csrf_guard(request, principal, request.headers.get("X-CSRF-Token"))
        try:
            normalized = str(UUID(schedule_id))
        except ValueError:
            raise HTTPException(status_code=404, detail="Report schedule not found") from None
        with connection.transaction():
            schedule = connection.execute(
                """SELECT frequency, timezone, send_time, weekday, month_day
                     FROM accounting_report_schedules
                    WHERE id = %s AND tenant_id = %s FOR UPDATE""",
                (normalized, principal.tenant_id),
            ).fetchone()
            if schedule is None:
                raise HTTPException(status_code=404, detail="Report schedule not found")
            next_run_at = next_occurrence(
                after=datetime.now(UTC), frequency=schedule[0], timezone=schedule[1],
                send_time=schedule[2], weekday=schedule[3], month_day=schedule[4],
            )
            connection.execute(
                """UPDATE accounting_report_schedules
                      SET is_active = true, next_run_at = %s, updated_at = now()
                    WHERE id = %s AND tenant_id = %s""",
                (next_run_at, normalized, principal.tenant_id),
            )
            connection.execute(
                """INSERT INTO operator_audit_events (
                       id, tenant_id, actor_user_id, actor_kind, action,
                       target_type, target_id, metadata
                   ) VALUES (%s, %s, %s, 'operator', 'accounting.report_schedule.resumed',
                             'accounting_report_schedule', %s, '{}'::jsonb)""",
                (str(uuid4()), principal.tenant_id, principal.user_id, normalized),
            )
        return {"id": normalized, "is_active": True, "next_run_at": next_run_at.isoformat()}

    @router.delete("/operator/report-schedules/accounting/{schedule_id}")
    async def delete_schedule(
        schedule_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        origin_guard(request)
        csrf_guard(request, principal, request.headers.get("X-CSRF-Token"))
        try:
            normalized = str(UUID(schedule_id))
        except ValueError:
            raise HTTPException(status_code=404, detail="Report schedule not found") from None
        with connection.transaction():
            row = connection.execute(
                """UPDATE accounting_report_schedules
                      SET is_active = false, updated_at = now()
                    WHERE id = %s AND tenant_id = %s
                    RETURNING id""",
                (normalized, principal.tenant_id),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Report schedule not found")
            connection.execute(
                """INSERT INTO operator_audit_events (
                       id, tenant_id, actor_user_id, actor_kind, action,
                       target_type, target_id, metadata
                   ) VALUES (%s, %s, %s, 'operator', 'accounting.report_schedule.deleted',
                             'accounting_report_schedule', %s, '{}'::jsonb)""",
                (str(uuid4()), principal.tenant_id, principal.user_id, normalized),
            )
        return {"id": normalized, "deleted": True}

    @router.get("/operator/report-schedules/accounting/deliveries")
    def list_deliveries(
        limit: int = 50,
        offset: int = 0,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
            raise HTTPException(status_code=422, detail="Invalid delivery pagination")
        rows = connection.execute(
            """SELECT delivery.id, delivery.schedule_id, delivery.report_type,
                      delivery.scheduled_for, delivery.date_from, delivery.date_to,
                      delivery.as_of, delivery.status, delivery.attempts,
                      delivery.delivered_at, delivery.last_error_code,
                      recipient.email
                 FROM accounting_report_deliveries delivery
                 JOIN operator_users recipient ON recipient.id = delivery.recipient_user_id
                WHERE delivery.tenant_id = %s
                ORDER BY delivery.scheduled_for DESC, delivery.id DESC
                LIMIT %s OFFSET %s""",
            (principal.tenant_id, limit, offset),
        ).fetchall()
        return {
            "items": [
                {
                    "id": str(row[0]),
                    "schedule_id": str(row[1]),
                    "report_type": row[2],
                    "scheduled_for": row[3].isoformat(),
                    "date_from": row[4].isoformat() if row[4] else None,
                    "date_to": row[5].isoformat() if row[5] else None,
                    "as_of": row[6].isoformat() if row[6] else None,
                    "status": row[7],
                    "attempts": row[8],
                    "delivered_at": row[9].isoformat() if row[9] else None,
                    "last_error_code": row[10],
                    "recipient_email": row[11],
                }
                for row in rows
            ],
            "limit": limit,
            "offset": offset,
        }

    return router
