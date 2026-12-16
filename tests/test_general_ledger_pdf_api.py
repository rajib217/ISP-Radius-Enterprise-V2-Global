from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.billing.financial_statement_pdf import render_general_ledger_pdf
from isp_radius.security.operator_auth import OperatorPrincipal


def _report():
    return {
        "account": {
            "account_id": str(uuid4()),
            "code": "1000",
            "name": "Cash at Bank",
            "account_type": "asset",
            "currency": "BDT",
        },
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
        "timezone": "Asia/Dhaka",
        "opening_balance": Decimal("1000.00"),
        "closing_balance": Decimal("1350.00"),
        "total": 2,
        "limit": 500,
        "offset": 0,
        "items": [
            {
                "journal_entry_id": str(uuid4()),
                "reference": "PAY-001",
                "description": "Subscriber payment",
                "effective_at": datetime(2026, 12, 2, 10, tzinfo=timezone.utc),
                "journal_line_id": str(uuid4()),
                "line_number": 1,
                "side": "debit",
                "amount": Decimal("500.00"),
                "memo": "Bank deposit",
                "running_balance": Decimal("1500.00"),
            },
            {
                "journal_entry_id": str(uuid4()),
                "reference": "REF-001",
                "description": "Bank fee",
                "effective_at": datetime(2026, 12, 3, 10, tzinfo=timezone.utc),
                "journal_line_id": str(uuid4()),
                "line_number": 2,
                "side": "credit",
                "amount": Decimal("150.00"),
                "memo": "Monthly fee",
                "running_balance": Decimal("1350.00"),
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


def test_general_ledger_pdf_renderer_returns_valid_pdf():
    pdf = render_general_ledger_pdf(_report())
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 1000


def test_general_ledger_pdf_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        f"/operator/reports/accounting/accounts/{report['account']['account_id']}/ledger.pdf",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="general-ledger-{report["account"]["account_id"]}-'
        '2026-12-01-to-2026-12-31.pdf"'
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


def test_general_ledger_pdf_rejects_more_than_500_lines(monkeypatch):
    report = _report()
    report["total"] = 501
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        f"/operator/reports/accounting/accounts/{report['account']['account_id']}/ledger.pdf",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 422
    assert "500-line PDF limit" in response.json()["detail"]


def test_general_ledger_pdf_returns_not_found_for_unknown_account(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, LookupError("account not found"))

    response = client.get(
        f"/operator/reports/accounting/accounts/{uuid4()}/ledger.pdf",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 404


def test_general_ledger_pdf_returns_bad_request_for_invalid_report(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, ValueError("invalid date range"))

    response = client.get(
        f"/operator/reports/accounting/accounts/{uuid4()}/ledger.pdf",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 400


def test_general_ledger_pdf_renderer_handles_empty_activity():
    report = _report()
    report["items"] = []
    report["total"] = 0
    report["closing_balance"] = report["opening_balance"]

    pdf = render_general_ledger_pdf(report)

    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 1000
