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
                "debit_total": Decimal("1000.0000"),
                "credit_total": Decimal("100.0000"),
                "normal_balance": Decimal("900.0000"),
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
                "debit_total": Decimal("1100.0000"),
                "credit_total": Decimal("400.0000"),
                "difference": Decimal("700.0000"),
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


def test_trial_balance_csv_exports_accounts_and_currency_totals_safely(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/trial-balance.csv",
        params={"as_of": "2026-12-31"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        'attachment; filename="trial-balance-2026-12-31.csv"'
    )
    rows = list(csv.reader(StringIO(response.text)))
    assert rows[0][0:6] == [
        "Record Type", "Account ID", "Account Code", "Account Name",
        "Account Type", "Currency",
    ]
    assert rows[1][0] == "ACCOUNT"
    assert rows[1][3] == '\'=HYPERLINK("https://bad.example","cash")'
    assert rows[2][4] == "liability"
    assert rows[3][6] == "False"
    assert rows[4][0] == "CURRENCY_TOTAL"
    assert rows[4][5] == "BDT"
    assert rows[4][10] == "1100.0000"
    assert rows[4][11] == "400.0000"
    assert rows[4][12] == "700.0000"
    assert rows[5][5] == "USD"
    assert rows[5][12] == "500.0000"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "as_of": date(2026, 12, 31),
    }]


def test_trial_balance_csv_rejects_more_than_500_accounts(monkeypatch):
    report = _report()
    report["accounts"] = report["accounts"] * 167
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/trial-balance.csv",
        params={"as_of": "2026-12-31"},
    )

    assert response.status_code == 422
    assert "500-account CSV limit" in response.json()["detail"]


def test_trial_balance_csv_returns_not_found_for_missing_tenant(monkeypatch):
    tenant_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="billing@example.test",
        tenant_id=tenant_id, role="billing", session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )

    def missing_tenant(*_args, **_kwargs):
        raise LookupError("tenant not found")

    monkeypatch.setattr(
        "isp_radius.api.accounting_reports.get_trial_balance", missing_tenant
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    response = TestClient(app).get(
        "/operator/reports/accounting/trial-balance.csv",
        params={"as_of": "2026-12-31"},
    )
    assert response.status_code == 404
