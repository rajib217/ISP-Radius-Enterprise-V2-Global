import csv
from datetime import date
from decimal import Decimal
from io import StringIO
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.security.operator_auth import OperatorPrincipal


def _report():
    return {
        "as_of": date(2026, 12, 12),
        "timezone": "Asia/Dhaka",
        "items": [{
            "invoice_id": str(uuid4()),
            "subscriber_id": str(uuid4()),
            "invoice_number": "INV-2026-0001",
            "customer_name": "=HYPERLINK(\"https://bad.example\",\"click\")",
            "customer_username": "@formula",
            "issue_date": date(2026, 11, 1),
            "due_date": date(2026, 11, 15),
            "currency": "BDT",
            "invoice_total": Decimal("1500.0000"),
            "debited_amount": Decimal("100.0000"),
            "allocated_amount": Decimal("200.0000"),
            "reversed_allocation_amount": Decimal("0.0000"),
            "credited_amount": Decimal("50.0000"),
            "outstanding_amount": Decimal("1350.0000"),
            "days_overdue": 27,
            "aging_bucket": "days_1_30",
        }],
        "total": 1,
        "limit": 500,
        "offset": 0,
        "currency_totals": [],
    }


def _client(monkeypatch, report):
    tenant_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()),
        email="billing@example.test",
        tenant_id=tenant_id,
        role="billing",
        session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )
    calls = []

    def get_report(connection, **kwargs):
        calls.append(kwargs)
        return report

    monkeypatch.setattr(
        "isp_radius.api.accounting_reports.get_ar_aging_report", get_report
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    return TestClient(app), principal, calls


def test_ar_aging_csv_exports_tenant_scoped_rows_and_safe_spreadsheet_text(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/accounts-receivable-aging.csv",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        'attachment; filename="ar-aging-2026-12-12.csv"'
    )
    rows = list(csv.reader(StringIO(response.text)))
    assert rows[0][0:4] == ["Invoice ID", "Subscriber ID", "Invoice Number", "Customer Name"]
    assert rows[1][3].startswith("'=HYPERLINK(")
    assert rows[1][4] == "'@formula"
    assert rows[1][7] == "BDT"
    assert rows[1][13] == "1350.0000"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "as_of": date(2026, 12, 12),
        "limit": 500,
        "offset": 0,
    }]


def test_ar_aging_csv_rejects_export_over_500_invoices_without_truncation(monkeypatch):
    report = _report()
    report["total"] = 501
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/accounts-receivable-aging.csv",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 422
    assert "500-invoice CSV limit" in response.json()["detail"]


def test_ar_aging_csv_returns_not_found_for_missing_tenant(monkeypatch):
    tenant_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="billing@example.test",
        tenant_id=tenant_id, role="billing", session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )

    def missing_tenant(*_args, **_kwargs):
        raise LookupError("tenant not found")

    monkeypatch.setattr(
        "isp_radius.api.accounting_reports.get_ar_aging_report", missing_tenant
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    response = TestClient(app).get(
        "/operator/reports/accounting/accounts-receivable-aging.csv",
        params={"as_of": "2026-12-12"},
    )
    assert response.status_code == 404
