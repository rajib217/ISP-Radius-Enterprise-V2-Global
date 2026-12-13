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
        "date_from": date(2026, 1, 1),
        "date_to": date(2026, 12, 31),
        "timezone": "Asia/Dhaka",
        "accounts": [
            {
                "account_id": str(uuid4()),
                "code": "4000",
                "name": "=HYPERLINK(\"https://bad.example\",\"sales\")",
                "account_type": "revenue",
                "currency": "BDT",
                "debit_total": Decimal("0.0000"),
                "credit_total": Decimal("5000.0000"),
                "reported_amount": Decimal("5000.0000"),
            },
            {
                "account_id": str(uuid4()),
                "code": "5000",
                "name": "Operating Expenses",
                "account_type": "expense",
                "currency": "BDT",
                "debit_total": Decimal("1200.0000"),
                "credit_total": Decimal("0.0000"),
                "reported_amount": Decimal("1200.0000"),
            },
            {
                "account_id": str(uuid4()),
                "code": "4100",
                "name": "USD Sales",
                "account_type": "revenue",
                "currency": "USD",
                "debit_total": Decimal("0.0000"),
                "credit_total": Decimal("100.0000"),
                "reported_amount": Decimal("100.0000"),
            },
        ],
        "currency_totals": [
            {
                "currency": "BDT",
                "revenue": Decimal("5000.0000"),
                "expense": Decimal("1200.0000"),
                "net_income": Decimal("3800.0000"),
            },
            {
                "currency": "USD",
                "revenue": Decimal("100.0000"),
                "expense": Decimal("0.0000"),
                "net_income": Decimal("100.0000"),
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
        return report

    monkeypatch.setattr(
        "isp_radius.api.accounting_reports.get_income_statement", get_report
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    return TestClient(app), principal, calls


def test_income_statement_csv_exports_accounts_and_currency_totals_safely(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/income-statement.csv",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        'attachment; filename="income-statement-2026-01-01-to-2026-12-31.csv"'
    )
    rows = list(csv.reader(StringIO(response.text)))
    assert rows[0][0:6] == [
        "Record Type", "Account ID", "Account Code", "Account Name",
        "Account Type", "Currency",
    ]
    assert rows[1][0] == "ACCOUNT"
    assert rows[1][3] == '\'=HYPERLINK("https://bad.example","sales")'
    assert rows[2][4] == "expense"
    assert rows[4][0] == "CURRENCY_TOTAL"
    assert rows[4][5] == "BDT"
    assert rows[4][12] == "5000.0000"
    assert rows[4][13] == "1200.0000"
    assert rows[4][14] == "3800.0000"
    assert rows[5][5] == "USD"
    assert rows[5][14] == "100.0000"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "date_from": date(2026, 1, 1),
        "date_to": date(2026, 12, 31),
    }]


def test_income_statement_csv_rejects_more_than_500_accounts(monkeypatch):
    report = _report()
    report["accounts"] = report["accounts"] * 167
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/income-statement.csv",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 422
    assert "500-account CSV limit" in response.json()["detail"]


def test_income_statement_csv_returns_not_found_for_missing_tenant(monkeypatch):
    tenant_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="billing@example.test",
        tenant_id=tenant_id, role="billing", session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )

    def missing_tenant(*_args, **_kwargs):
        raise LookupError("tenant not found")

    monkeypatch.setattr(
        "isp_radius.api.accounting_reports.get_income_statement",
        missing_tenant,
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    response = TestClient(app).get(
        "/operator/reports/accounting/income-statement.csv",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
    )
    assert response.status_code == 404
