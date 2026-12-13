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
        "method": "direct",
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
        "timezone": "Asia/Dhaka",
        "cash_accounts": [
            {
                "account_id": str(uuid4()),
                "code": "1000",
                "name": "=HYPERLINK(\"https://bad.example\",\"cash\")",
                "currency": "BDT",
            },
            {
                "account_id": str(uuid4()),
                "code": "1010",
                "name": "USD Bank",
                "currency": "USD",
            },
        ],
        "currency_totals": [
            {
                "currency": "BDT",
                "opening_cash": Decimal("1000.0000"),
                "operating_cash_flow": Decimal("200.0000"),
                "investing_cash_flow": Decimal("-50.0000"),
                "financing_cash_flow": Decimal("0.0000"),
                "unclassified_cash_flow": Decimal("0.0000"),
                "unclassified_cash_movement": Decimal("0.0000"),
                "net_change_in_cash": Decimal("150.0000"),
                "closing_cash": Decimal("1150.0000"),
                "ledger_closing_cash": Decimal("1150.0000"),
                "reconciliation_difference": Decimal("0.0000"),
                "is_reconciled": True,
                "classification_complete": True,
            },
            {
                "currency": "USD",
                "opening_cash": Decimal("500.0000"),
                "operating_cash_flow": Decimal("0.0000"),
                "investing_cash_flow": Decimal("0.0000"),
                "financing_cash_flow": Decimal("100.0000"),
                "unclassified_cash_flow": Decimal("25.0000"),
                "unclassified_cash_movement": Decimal("25.0000"),
                "net_change_in_cash": Decimal("125.0000"),
                "closing_cash": Decimal("625.0000"),
                "ledger_closing_cash": Decimal("625.0000"),
                "reconciliation_difference": Decimal("0.0000"),
                "is_reconciled": True,
                "classification_complete": False,
            },
        ],
        "is_reconciled": True,
        "classification_complete": False,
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
        "isp_radius.api.accounting_reports.get_cash_flow_statement", get_report
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    return TestClient(app), principal, calls


def test_cash_flow_csv_exports_cash_accounts_and_currency_totals_safely(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/cash-flow-statement.csv",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        'attachment; filename="cash-flow-statement-2026-12-01-to-2026-12-31.csv"'
    )
    rows = list(csv.reader(StringIO(response.text)))
    assert rows[0][0:5] == [
        "Record Type", "Account ID", "Account Code", "Account Name", "Currency",
    ]
    assert rows[1][0] == "CASH_ACCOUNT"
    assert rows[1][3] == '\'=HYPERLINK("https://bad.example","cash")'
    assert rows[2][4] == "USD"
    assert rows[3][0] == "CURRENCY_TOTAL"
    assert rows[3][4] == "BDT"
    assert rows[3][14] == "150.0000"
    assert rows[4][4] == "USD"
    assert rows[4][14] == "125.0000"
    assert rows[4][19] == "False"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
    }]


def test_cash_flow_csv_rejects_more_than_500_cash_accounts(monkeypatch):
    report = _report()
    report["cash_accounts"] = report["cash_accounts"] * 251
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/cash-flow-statement.csv",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 422
    assert "500-account CSV limit" in response.json()["detail"]


def test_cash_flow_csv_returns_not_found_for_missing_tenant(monkeypatch):
    tenant_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="billing@example.test",
        tenant_id=tenant_id, role="billing", session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )

    def missing_tenant(*_args, **_kwargs):
        raise LookupError("tenant not found")

    monkeypatch.setattr(
        "isp_radius.api.accounting_reports.get_cash_flow_statement",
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
        "/operator/reports/accounting/cash-flow-statement.csv",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )
    assert response.status_code == 404
