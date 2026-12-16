from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.billing.general_ledger_xlsx import render_general_ledger_xlsx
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
        "closing_balance": Decimal("1350.2500"),
        "total": 2,
        "limit": 500,
        "offset": 0,
        "items": [
            {
                "journal_entry_id": str(uuid4()),
                "reference": "PAY-001",
                "description": "Subscriber payment",
                "effective_at": datetime(2026, 12, 2, 10, tzinfo=UTC),
                "journal_line_id": str(uuid4()),
                "line_number": 1,
                "side": "debit",
                "amount": Decimal("500.2500"),
                "memo": "Bank deposit",
                "running_balance": Decimal("1500.2500"),
            },
            {
                "journal_entry_id": str(uuid4()),
                "reference": "REF-001",
                "description": "Bank fee",
                "effective_at": datetime(2026, 12, 3, 10, tzinfo=UTC),
                "journal_line_id": str(uuid4()),
                "line_number": 2,
                "side": "credit",
                "amount": Decimal("150.0000"),
                "memo": "Monthly fee",
                "running_balance": Decimal("1350.2500"),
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


def test_general_ledger_xlsx_renderer_has_metadata_summary_and_transaction_sheets():
    report = _report()
    workbook = load_workbook(BytesIO(render_general_ledger_xlsx(report)))

    assert workbook.sheetnames == ["Report Info", "Summary", "Transactions"]
    assert workbook["Report Info"]["B5"].value.startswith("'=HYPERLINK(")
    assert workbook["Report Info"]["B8"].value == "2026-12-01"
    summary = workbook["Summary"]
    assert summary["B2"].value == 1000
    assert summary["B3"].value == 1350.25
    assert summary["B4"].value == 2
    transactions = workbook["Transactions"]
    assert transactions.max_row == 3
    assert transactions["B2"].value == "PAY-001"
    assert transactions["D2"].value == "2026-12-02T10:00:00+00:00"
    assert transactions["H2"].value == 500.25
    assert transactions["J3"].value == 1350.25
    assert transactions.freeze_panes == "A2"
    assert transactions.auto_filter.ref == "A1:J3"


def test_general_ledger_xlsx_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        f"/operator/reports/accounting/accounts/{report['account']['account_id']}/ledger.xlsx",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 200
    assert response.content.startswith(b"PK")
    assert response.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["content-disposition"] == (
        f'attachment; filename="general-ledger-{report["account"]["account_id"]}-'
        '2026-12-01-to-2026-12-31.xlsx"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "account_id": report["account"]["account_id"],
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
        "limit": 500,
        "offset": 0,
    }]


def test_general_ledger_xlsx_rejects_more_than_500_lines(monkeypatch):
    report = _report()
    report["total"] = 501
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        f"/operator/reports/accounting/accounts/{report['account']['account_id']}/ledger.xlsx",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 422
    assert "500-line XLSX limit" in response.json()["detail"]


def test_general_ledger_xlsx_returns_not_found_for_unknown_account(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, LookupError("account not found"))

    response = client.get(
        f"/operator/reports/accounting/accounts/{uuid4()}/ledger.xlsx",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 404


def test_general_ledger_xlsx_returns_bad_request_for_invalid_report(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, ValueError("invalid date range"))

    response = client.get(
        f"/operator/reports/accounting/accounts/{uuid4()}/ledger.xlsx",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 400


def test_general_ledger_xlsx_renderer_handles_empty_activity():
    report = _report()
    report["items"] = []
    report["total"] = 0
    report["closing_balance"] = report["opening_balance"]

    workbook = load_workbook(BytesIO(render_general_ledger_xlsx(report)))

    assert workbook["Transactions"].max_row == 1
    assert workbook["Summary"]["B4"].value == 0
