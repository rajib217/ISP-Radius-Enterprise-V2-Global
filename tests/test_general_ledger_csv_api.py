import csv
from datetime import date, datetime, timezone
from decimal import Decimal
from io import StringIO
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.security.operator_auth import OperatorPrincipal


def _report():
    return {
        "account": {
            "account_id": str(uuid4()),
            "code": "1000",
            "name": "=HYPERLINK(\"https://bad.example\",\"cash\")",
            "account_type": "asset",
            "currency": "BDT",
        },
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
        "timezone": "Asia/Dhaka",
        "opening_balance": Decimal("1000.0000"),
        "closing_balance": Decimal("1200.0000"),
        "items": [
            {
                "journal_entry_id": str(uuid4()),
                "reference": "JRN-001",
                "description": "Opening deposit",
                "effective_at": datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc),
                "journal_line_id": str(uuid4()),
                "line_number": 1,
                "side": "debit",
                "amount": Decimal("300.0000"),
                "memo": "Bank deposit",
                "running_balance": Decimal("1300.0000"),
            },
            {
                "journal_entry_id": str(uuid4()),
                "reference": "JRN-002",
                "description": "Cash withdrawal",
                "effective_at": datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc),
                "journal_line_id": str(uuid4()),
                "line_number": 2,
                "side": "credit",
                "amount": Decimal("100.0000"),
                "memo": "ATM withdrawal",
                "running_balance": Decimal("1200.0000"),
            },
        ],
        "total": 2,
        "limit": 500,
        "offset": 0,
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
        "isp_radius.api.accounting_reports.get_general_ledger", get_report
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    return TestClient(app), principal, calls


def test_general_ledger_csv_exports_report_and_transaction_rows_safely(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)
    account_id = report["account"]["account_id"]

    response = client.get(
        f"/operator/reports/accounting/accounts/{account_id}/ledger.csv",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="general-ledger-{account_id}-2026-12-01-to-2026-12-31.csv"'
    )
    rows = list(csv.reader(StringIO(response.text)))
    assert rows[0][0:6] == [
        "Record Type", "Account ID", "Account Code", "Account Name",
        "Account Type", "Currency",
    ]
    assert rows[1][0] == "REPORT"
    assert rows[1][3] == '\'=HYPERLINK("https://bad.example","cash")'
    assert rows[1][19] == "1000.0000"
    assert rows[1][20] == "1200.0000"
    assert rows[1][21] == "2"
    assert rows[2][0] == "TRANSACTION"
    assert rows[2][10] == "JRN-001"
    assert rows[2][16] == "300.0000"
    assert rows[3][15] == "credit"
    assert rows[3][18] == "1200.0000"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "account_id": account_id,
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
        "limit": 500,
        "offset": 0,
    }]


def test_general_ledger_csv_rejects_more_than_500_lines(monkeypatch):
    report = _report()
    report["total"] = 501
    client, _principal, _calls = _client(monkeypatch, report)
    account_id = report["account"]["account_id"]

    response = client.get(
        f"/operator/reports/accounting/accounts/{account_id}/ledger.csv",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 422
    assert "500-line CSV limit" in response.json()["detail"]


def test_general_ledger_csv_returns_not_found_for_missing_account(monkeypatch):
    tenant_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="billing@example.test",
        tenant_id=tenant_id, role="billing", session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )

    def missing_account(*_args, **_kwargs):
        raise LookupError("account not found")

    monkeypatch.setattr(
        "isp_radius.api.accounting_reports.get_general_ledger",
        missing_account,
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    response = TestClient(app).get(
        f"/operator/reports/accounting/accounts/{uuid4()}/ledger.csv",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )
    assert response.status_code == 404
