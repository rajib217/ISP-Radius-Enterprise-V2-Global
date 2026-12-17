from contextlib import nullcontext
from datetime import UTC, datetime, time
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.accounting_report_schedules import (
    create_accounting_report_schedule_router,
)
from isp_radius.security.operator_auth import OperatorPrincipal


class _Cursor:
    def __init__(self, row=None, rows=None):
        self._row = row
        self._rows = rows or []

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class _Connection:
    def __init__(self, *, schedule_row=None, schedule_rows=None):
        self.schedule_row = schedule_row
        self.schedule_rows = schedule_rows or []
        self.statements = []

    def transaction(self):
        return nullcontext()

    def execute(self, query, params=None):
        self.statements.append((query, params))
        if "SELECT 1" in query and "operator_tenant_memberships" in query:
            return _Cursor((1,))
        if "WHERE schedule.id = %s" in query:
            return _Cursor(self.schedule_row)
        if "FROM accounting_report_schedules schedule" in query:
            return _Cursor(rows=self.schedule_rows)
        return _Cursor()


def _client(connection):
    principal = OperatorPrincipal(
        user_id=str(uuid4()),
        email="billing@example.test",
        tenant_id=str(uuid4()),
        role="billing",
        session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )
    calls = {"csrf": 0, "origin": 0}

    def csrf(*_args):
        calls["csrf"] += 1

    def origin(*_args):
        calls["origin"] += 1

    app = FastAPI()
    app.include_router(
        create_accounting_report_schedule_router(
            database_dependency=lambda: connection,
            require_permission=lambda _permission: lambda: principal,
            csrf_guard=csrf,
            origin_guard=origin,
        )
    )
    return TestClient(app), principal, calls


def test_create_daily_schedule_uses_session_tenant_and_active_billing_recipient():
    schedule_id = uuid4()
    recipient_id = uuid4()
    now = datetime.now(UTC)
    row = (
        schedule_id, "balance_sheet", "daily", time(7, 30), "Asia/Dhaka",
        None, None, "xlsx", True, now, None, recipient_id,
        "recipient@example.test", now,
    )
    connection = _Connection(schedule_row=row)
    client, principal, calls = _client(connection)

    response = client.post(
        "/operator/report-schedules/accounting",
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
        json={
            "report_type": "balance_sheet",
            "frequency": "daily",
            "timezone": "Asia/Dhaka",
            "send_time": "07:30",
            "recipient_user_id": str(recipient_id),
        },
    )

    assert response.status_code == 201
    assert response.json()["id"] == str(schedule_id)
    assert response.json()["recipient_email"] == "recipient@example.test"
    assert calls == {"csrf": 1, "origin": 1}
    insert = next(
        item for item in connection.statements
        if "INSERT INTO accounting_report_schedules" in item[0]
    )
    assert insert[1][1] == principal.tenant_id
    assert insert[1][2] == str(recipient_id)
    recipient_check = next(
        query for query, _params in connection.statements
        if "operator_tenant_memberships" in query and "SELECT 1" in query
    )
    assert "membership.role IN ('owner', 'admin', 'billing', 'viewer')" in recipient_check


def test_create_schedule_rejects_external_recipient_email():
    connection = _Connection()
    client, _principal, _calls = _client(connection)

    response = client.post(
        "/operator/report-schedules/accounting",
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
        json={
            "report_type": "balance_sheet",
            "frequency": "daily",
            "timezone": "Asia/Dhaka",
            "send_time": "07:30",
            "recipient_email": "outside@example.test",
        },
    )

    assert response.status_code == 422
    assert "recipient_user_id" in response.json()["detail"]


def test_create_schedule_rejects_monthly_day_outside_supported_range():
    connection = _Connection()
    client, _principal, _calls = _client(connection)

    response = client.post(
        "/operator/report-schedules/accounting",
        headers={"Origin": "https://operator.example.test", "X-CSRF-Token": "csrf"},
        json={
            "report_type": "income_statement",
            "frequency": "monthly",
            "timezone": "Asia/Dhaka",
            "send_time": "07:30",
            "month_day": 31,
            "recipient_user_id": str(uuid4()),
        },
    )

    assert response.status_code == 422
    assert "month_day" in response.json()["detail"]


def test_list_schedules_is_tenant_scoped():
    schedule_id = uuid4()
    recipient_id = uuid4()
    now = datetime.now(UTC)
    row = (
        schedule_id, "balance_sheet", "daily", time(7, 30), "Asia/Dhaka",
        None, None, "xlsx", True, now, None, recipient_id,
        "recipient@example.test", now,
    )
    connection = _Connection(schedule_rows=[row])
    client, principal, _calls = _client(connection)

    response = client.get("/operator/report-schedules/accounting")

    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == str(schedule_id)
    query, params = next(
        item for item in connection.statements
        if "FROM accounting_report_schedules schedule" in item[0]
    )
    assert "WHERE schedule.tenant_id = %s" in query
    assert params == (principal.tenant_id,)
