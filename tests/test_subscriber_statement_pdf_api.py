from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.security.operator_auth import OperatorPrincipal


@pytest.fixture
def statement_api(monkeypatch):
    tenant_id = str(uuid4())
    subscriber_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()),
        email="billing@example.test",
        tenant_id=tenant_id,
        role="billing",
        session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )
    statement = {
        "subscriber": {
            "subscriber_id": subscriber_id,
            "full_name": "Customer One",
            "username": "customer-01",
        },
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
        "timezone": "Asia/Dhaka",
        "items": [],
        "total": 0,
        "limit": 500,
        "offset": 0,
        "currency_totals": [{
            "currency": "BDT",
            "opening_balance": Decimal("0.0000"),
            "period_debits": Decimal("0.0000"),
            "period_credits": Decimal("0.0000"),
            "closing_balance": Decimal("0.0000"),
            "transaction_count": 0,
        }],
    }
    calls = []

    def get_statement(connection, **kwargs):
        calls.append(kwargs)
        if kwargs["tenant_id"] != tenant_id or kwargs["subscriber_id"] != subscriber_id:
            raise LookupError("subscriber not found")
        return statement

    monkeypatch.setattr(
        "isp_radius.api.accounting_reports.get_subscriber_account_statement",
        get_statement,
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    return TestClient(app), principal, subscriber_id, statement, calls


def test_statement_pdf_endpoint_returns_attachment_and_uses_session_tenant(statement_api):
    client, principal, subscriber_id, _statement, calls = statement_api
    response = client.get(
        f"/operator/reports/billing/subscribers/{subscriber_id}/account-statement/pdf",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="subscriber-statement-{subscriber_id}.pdf"'
    )
    assert response.content.startswith(b"%PDF-")
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "subscriber_id": subscriber_id,
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
        "limit": 500,
        "offset": 0,
    }]


def test_statement_pdf_endpoint_rejects_more_than_500_rows_without_truncating(statement_api):
    client, _principal, subscriber_id, statement, _calls = statement_api
    statement["total"] = 501
    response = client.get(
        f"/operator/reports/billing/subscribers/{subscriber_id}/account-statement/pdf",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 422
    assert "500-transaction PDF limit" in response.json()["detail"]


def test_statement_pdf_endpoint_hides_cross_tenant_subscriber(statement_api):
    client, _principal, _subscriber_id, _statement, _calls = statement_api
    response = client.get(
        f"/operator/reports/billing/subscribers/{uuid4()}/account-statement/pdf",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 404
