from datetime import date
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.billing.trial_balance_xlsx import render_trial_balance_xlsx
from isp_radius.security.operator_auth import OperatorPrincipal


def _report():
    return {
        "as_of": date(2026, 12, 31),
        "timezone": "Asia/Dhaka",
        "accounts": [
            {
                "account_id": str(uuid4()),
                "code": "1000",
                "name": "=HYPERLINK(\"https://bad.example\",\"cash\")",
                "account_type": "asset",
                "currency": "BDT",
                "is_active": True,
                "debit_total": Decimal("1000.1250"),
                "credit_total": Decimal("100.0000"),
                "normal_balance": Decimal("900.1250"),
            },
            {
                "account_id": str(uuid4()),
                "code": "2000",
                "name": "Accounts Payable",
                "account_type": "liability",
                "currency": "BDT",
                "is_active": True,
                "debit_total": Decimal("100.0000"),
                "credit_total": Decimal("300.0000"),
                "normal_balance": Decimal("200.0000"),
            },
            {
                "account_id": str(uuid4()),
                "code": "1010",
                "name": "USD Bank",
                "account_type": "asset",
                "currency": "USD",
                "is_active": False,
                "debit_total": Decimal("500.0000"),
                "credit_total": Decimal("0.0000"),
                "normal_balance": Decimal("500.0000"),
            },
        ],
        "currency_totals": [
            {
                "currency": "BDT",
                "debit_total": Decimal("1100.1250"),
                "credit_total": Decimal("400.0000"),
                "difference": Decimal("700.1250"),
            },
            {
                "currency": "USD",
                "debit_total": Decimal("500.0000"),
                "credit_total": Decimal("0.0000"),
                "difference": Decimal("500.0000"),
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
        "isp_radius.api.accounting_reports.get_trial_balance", get_report
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    return TestClient(app), principal, calls


def test_trial_balance_xlsx_renderer_has_separate_account_and_currency_sheets():
    report = _report()
    payload = render_trial_balance_xlsx(report)
    workbook = load_workbook(BytesIO(payload), data_only=False)

    assert workbook.sheetnames == ["Report Info", "Accounts", "Currency Totals"]
    assert workbook["Report Info"]["B3"].value == "2026-12-31"
    assert workbook["Report Info"]["B4"].value == "Asia/Dhaka"
    accounts = workbook["Accounts"]
    assert accounts.max_row == 4
    assert accounts["C2"].value.startswith("'=HYPERLINK(")
    assert accounts["C2"].data_type == "s"
    assert accounts["E4"].value == "USD"
    assert accounts["F4"].value is False
    assert accounts["G2"].value == 1000.125
    assert accounts.freeze_panes == "A2"
    assert accounts.auto_filter.ref == "A1:I4"
    totals = workbook["Currency Totals"]
    assert totals.max_row == 3
    assert totals["A2"].value == "BDT"
    assert totals["B2"].value == 1100.125
    assert totals["D2"].value == 700.125
    assert totals["A3"].value == "USD"


def test_trial_balance_xlsx_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/trial-balance.xlsx",
        params={"as_of": "2026-12-31"},
    )

    assert response.status_code == 200
    assert response.content.startswith(b"PK")
    assert response.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["content-disposition"] == (
        'attachment; filename="trial-balance-2026-12-31.xlsx"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "as_of": date(2026, 12, 31),
    }]


def test_trial_balance_xlsx_rejects_more_than_500_accounts(monkeypatch):
    report = _report()
    report["accounts"] = report["accounts"] * 167
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/trial-balance.xlsx",
        params={"as_of": "2026-12-31"},
    )

    assert response.status_code == 422
    assert "500-account XLSX limit" in response.json()["detail"]


def test_trial_balance_xlsx_returns_not_found_for_missing_tenant(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, LookupError("tenant not found"))

    response = client.get(
        "/operator/reports/accounting/trial-balance.xlsx",
        params={"as_of": "2026-12-31"},
    )

    assert response.status_code == 404


def test_trial_balance_xlsx_returns_bad_request_for_invalid_report(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, ValueError("invalid as-of date"))

    response = client.get(
        "/operator/reports/accounting/trial-balance.xlsx",
        params={"as_of": "2026-12-31"},
    )

    assert response.status_code == 400
