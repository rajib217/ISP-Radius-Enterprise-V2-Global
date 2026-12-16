from datetime import date
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.billing.balance_sheet_xlsx import render_balance_sheet_xlsx
from isp_radius.security.operator_auth import OperatorPrincipal


def _report():
    return {
        "as_of": date(2026, 12, 12),
        "timezone": "Asia/Dhaka",
        "assets": [{
            "account_id": str(uuid4()),
            "code": "1000",
            "name": "=HYPERLINK(\"https://bad.example\",\"cash\")",
            "currency": "BDT",
            "is_active": True,
            "debit_total": Decimal("1000.0000"),
            "credit_total": Decimal("100.0000"),
            "normal_balance": Decimal("900.0000"),
        }],
        "liabilities": [{
            "account_id": str(uuid4()),
            "code": "2000",
            "name": "Accounts Payable",
            "currency": "BDT",
            "is_active": True,
            "debit_total": Decimal("0.0000"),
            "credit_total": Decimal("300.0000"),
            "normal_balance": Decimal("300.0000"),
        }],
        "equity_accounts": [{
            "account_id": str(uuid4()),
            "code": "3000",
            "name": "Owner Equity",
            "currency": "BDT",
            "is_active": False,
            "debit_total": Decimal("0.0000"),
            "credit_total": Decimal("0.0000"),
            "normal_balance": Decimal("0.0000"),
        }],
        "currency_totals": [
            {
                "currency": "BDT",
                "assets": Decimal("900.0000"),
                "liabilities": Decimal("300.0000"),
                "equity_accounts": Decimal("0.0000"),
                "unclosed_accumulated_earnings": Decimal("600.0000"),
                "total_equity": Decimal("600.0000"),
                "total_liabilities_and_equity": Decimal("900.0000"),
                "balance_difference": Decimal("0.0000"),
                "is_balanced": True,
            },
            {
                "currency": "USD",
                "assets": Decimal("500.0000"),
                "liabilities": Decimal("0.0000"),
                "equity_accounts": Decimal("100.0000"),
                "unclosed_accumulated_earnings": Decimal("50.0000"),
                "total_equity": Decimal("150.0000"),
                "total_liabilities_and_equity": Decimal("150.0000"),
                "balance_difference": Decimal("350.0000"),
                "is_balanced": False,
            },
        ],
        "earnings_basis": "cumulative_unclosed_revenue_less_expenses",
        "is_balanced": False,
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
        "isp_radius.api.accounting_reports.get_balance_sheet", get_report
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    return TestClient(app), principal, calls


def test_balance_sheet_xlsx_renderer_has_account_sections_and_currency_summary():
    report = _report()
    workbook = load_workbook(BytesIO(render_balance_sheet_xlsx(report)))

    assert workbook.sheetnames == [
        "Report Info", "Assets", "Liabilities", "Equity", "Currency Summary"
    ]
    assert workbook["Report Info"]["B3"].value == "Asia/Dhaka"
    assert workbook["Report Info"]["B6"].value is False
    assets = workbook["Assets"]
    assert assets["C2"].value.startswith("'=HYPERLINK(")
    assert assets["C2"].data_type == "s"
    assert assets["H2"].value == 900
    assert workbook["Liabilities"]["C2"].value == "Accounts Payable"
    assert workbook["Equity"]["E2"].value is False
    totals = workbook["Currency Summary"]
    assert totals.max_row == 3
    assert totals["A2"].value == "BDT"
    assert totals["B2"].value == 900
    assert totals["E2"].value == 600
    assert totals["H2"].value == 0
    assert totals["I2"].value is True
    assert totals["A3"].value == "USD"
    assert totals["H3"].value == 350
    assert totals["I3"].value is False


def test_balance_sheet_xlsx_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/balance-sheet.xlsx",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 200
    assert response.content.startswith(b"PK")
    assert response.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["content-disposition"] == (
        'attachment; filename="balance-sheet-2026-12-12.xlsx"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "as_of": date(2026, 12, 12),
    }]


def test_balance_sheet_xlsx_rejects_more_than_500_accounts(monkeypatch):
    report = _report()
    report["assets"] = report["assets"] * 501
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/balance-sheet.xlsx",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 422
    assert "500-account XLSX limit" in response.json()["detail"]


def test_balance_sheet_xlsx_returns_not_found_for_missing_tenant(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, LookupError("tenant not found"))

    response = client.get(
        "/operator/reports/accounting/balance-sheet.xlsx",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 404


def test_balance_sheet_xlsx_returns_bad_request_for_invalid_report(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, ValueError("invalid as-of date"))

    response = client.get(
        "/operator/reports/accounting/balance-sheet.xlsx",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 400
