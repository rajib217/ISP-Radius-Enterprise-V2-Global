from datetime import date
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.billing.ar_aging_xlsx import render_ar_aging_xlsx
from isp_radius.security.operator_auth import OperatorPrincipal


def _report():
    return {
        "as_of": date(2026, 12, 12),
        "timezone": "Asia/Dhaka",
        "items": [
            {
                "invoice_id": str(uuid4()),
                "subscriber_id": str(uuid4()),
                "invoice_number": "INV-2026-0001",
                "customer_name": "=HYPERLINK(\"https://bad.example\",\"Customer\")",
                "customer_username": "customer-01",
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
            },
            {
                "invoice_id": str(uuid4()),
                "subscriber_id": str(uuid4()),
                "invoice_number": "INV-2026-0002",
                "customer_name": "USD Customer",
                "customer_username": "usd-01",
                "issue_date": date(2026, 12, 1),
                "due_date": date(2026, 12, 20),
                "currency": "USD",
                "invoice_total": Decimal("75.5000"),
                "debited_amount": Decimal("0.0000"),
                "allocated_amount": Decimal("0.0000"),
                "reversed_allocation_amount": Decimal("0.0000"),
                "credited_amount": Decimal("0.0000"),
                "outstanding_amount": Decimal("75.5000"),
                "days_overdue": 0,
                "aging_bucket": "current",
            },
        ],
        "total": 2,
        "limit": 500,
        "offset": 0,
        "currency_totals": [
            {
                "currency": "BDT", "invoice_count": 1,
                "total_outstanding": Decimal("1350.0000"),
                "current": Decimal("0.0000"), "days_1_30": Decimal("1350.0000"),
                "days_31_60": Decimal("0.0000"), "days_61_90": Decimal("0.0000"),
                "days_91_plus": Decimal("0.0000"),
            },
            {
                "currency": "USD", "invoice_count": 1,
                "total_outstanding": Decimal("75.5000"),
                "current": Decimal("75.5000"), "days_1_30": Decimal("0.0000"),
                "days_31_60": Decimal("0.0000"), "days_61_90": Decimal("0.0000"),
                "days_91_plus": Decimal("0.0000"),
            },
        ],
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
        if isinstance(report, Exception):
            raise report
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


def test_ar_aging_xlsx_renderer_has_invoice_and_currency_sheets():
    report = _report()
    workbook = load_workbook(BytesIO(render_ar_aging_xlsx(report)))

    assert workbook.sheetnames == ["Report Info", "Invoices", "Currency Aging"]
    assert workbook["Report Info"]["B3"].value == "2026-12-12"
    invoices = workbook["Invoices"]
    assert invoices.max_row == 3
    assert invoices["D2"].value.startswith("'=HYPERLINK(")
    assert invoices["D2"].data_type == "s"
    assert invoices["F2"].value.date() == date(2026, 11, 1)
    assert invoices["N2"].value == 1350
    assert invoices["P2"].value == "days_1_30"
    totals = workbook["Currency Aging"]
    assert totals.max_row == 3
    assert totals["A2"].value == "BDT"
    assert totals["C2"].value == 1350
    assert totals["E2"].value == 1350
    assert totals["A3"].value == "USD"
    assert totals["D3"].value == 75.5
    assert invoices.freeze_panes == "A2"


def test_ar_aging_xlsx_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/accounts-receivable-aging.xlsx",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 200
    assert response.content.startswith(b"PK")
    assert response.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["content-disposition"] == (
        'attachment; filename="ar-aging-2026-12-12.xlsx"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "as_of": date(2026, 12, 12),
        "limit": 500,
        "offset": 0,
    }]


def test_ar_aging_xlsx_rejects_more_than_500_invoices(monkeypatch):
    report = _report()
    report["total"] = 501
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/accounts-receivable-aging.xlsx",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 422
    assert "500-invoice XLSX limit" in response.json()["detail"]


def test_ar_aging_xlsx_returns_not_found_for_missing_tenant(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, LookupError("tenant not found"))

    response = client.get(
        "/operator/reports/accounting/accounts-receivable-aging.xlsx",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 404


def test_ar_aging_xlsx_returns_bad_request_for_invalid_report(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, ValueError("invalid as-of date"))

    response = client.get(
        "/operator/reports/accounting/accounts-receivable-aging.xlsx",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 400
