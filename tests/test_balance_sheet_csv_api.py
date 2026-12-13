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
        "equity_accounts": [],
        "currency_totals": [{
            "currency": "BDT",
            "assets": Decimal("900.0000"),
            "liabilities": Decimal("300.0000"),
            "equity_accounts": Decimal("0.0000"),
            "unclosed_accumulated_earnings": Decimal("600.0000"),
            "total_equity": Decimal("600.0000"),
            "total_liabilities_and_equity": Decimal("900.0000"),
            "balance_difference": Decimal("0.0000"),
            "is_balanced": True,
        }],
        "earnings_basis": "cumulative_unclosed_revenue_less_expenses",
        "is_balanced": True,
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


def test_balance_sheet_csv_exports_account_rows_and_currency_totals_safely(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/balance-sheet.csv",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        'attachment; filename="balance-sheet-2026-12-12.csv"'
    )
    rows = list(csv.reader(StringIO(response.text)))
    assert rows[0][0:6] == [
        "Record Type", "Section", "Account ID", "Account Code",
        "Account Name", "Currency",
    ]
    assert rows[1][0:6] == [
        "ACCOUNT", "ASSETS", report["assets"][0]["account_id"], "1000",
        '\'=HYPERLINK("https://bad.example","cash")', "BDT",
    ]
    assert rows[2][1] == "LIABILITIES"
    assert rows[3][0] == "CURRENCY_TOTAL"
    assert rows[3][5] == "BDT"
    assert rows[3][10] == "900.0000"
    assert rows[3][14] == "600.0000"
    assert rows[3][16] == "0.0000"
    assert rows[3][17] == "True"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "as_of": date(2026, 12, 12),
    }]


def test_balance_sheet_csv_rejects_more_than_500_accounts(monkeypatch):
    report = _report()
    report["assets"] = report["assets"] * 501
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/balance-sheet.csv",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 422
    assert "500-account CSV limit" in response.json()["detail"]


def test_balance_sheet_csv_returns_not_found_for_missing_tenant(monkeypatch):
    tenant_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="billing@example.test",
        tenant_id=tenant_id, role="billing", session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )

    def missing_tenant(*_args, **_kwargs):
        raise LookupError("tenant not found")

    monkeypatch.setattr(
        "isp_radius.api.accounting_reports.get_balance_sheet", missing_tenant
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    response = TestClient(app).get(
        "/operator/reports/accounting/balance-sheet.csv",
        params={"as_of": "2026-12-12"},
    )
    assert response.status_code == 404
