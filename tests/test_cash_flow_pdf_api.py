from datetime import date
from decimal import Decimal
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.billing.financial_statement_pdf import render_cash_flow_statement_pdf
from isp_radius.security.operator_auth import OperatorPrincipal


def _report():
    return {
        "method": "direct",
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
        "timezone": "Asia/Dhaka",
        "cash_accounts": [
            {
                "account_id": str(uuid4()), "code": "1000",
                "name": "Cash at Bank", "currency": "BDT",
            },
            {
                "account_id": str(uuid4()), "code": "1010",
                "name": "USD Bank", "currency": "USD",
            },
        ],
        "currency_totals": [
            {
                "currency": "BDT",
                "opening_cash": Decimal("1000.00"),
                "operating_cash_flow": Decimal("500.00"),
                "investing_cash_flow": Decimal("-100.00"),
                "financing_cash_flow": Decimal("50.00"),
                "unclassified_cash_flow": Decimal("0.00"),
                "unclassified_cash_movement": Decimal("0.00"),
                "net_change_in_cash": Decimal("450.00"),
                "closing_cash": Decimal("1450.00"),
                "ledger_closing_cash": Decimal("1450.00"),
                "reconciliation_difference": Decimal("0.00"),
                "is_reconciled": True,
                "classification_complete": True,
            },
            {
                "currency": "USD",
                "opening_cash": Decimal("200.00"),
                "operating_cash_flow": Decimal("25.00"),
                "investing_cash_flow": Decimal("0.00"),
                "financing_cash_flow": Decimal("0.00"),
                "unclassified_cash_flow": Decimal("0.00"),
                "unclassified_cash_movement": Decimal("0.00"),
                "net_change_in_cash": Decimal("25.00"),
                "closing_cash": Decimal("225.00"),
                "ledger_closing_cash": Decimal("225.00"),
                "reconciliation_difference": Decimal("0.00"),
                "is_reconciled": True,
                "classification_complete": True,
            },
        ],
        "is_reconciled": True,
        "classification_complete": True,
    }


def _client(monkeypatch, report):
    tenant_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="billing@example.test",
        tenant_id=tenant_id, role="billing", session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )
    calls = []

    def get_report(connection, **kwargs):
        calls.append(kwargs)
        if isinstance(report, Exception):
            raise report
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


def test_cash_flow_pdf_renderer_returns_valid_pdf():
    pdf = render_cash_flow_statement_pdf(_report())
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 1000


def test_cash_flow_pdf_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/cash-flow-statement.pdf",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == (
        'attachment; filename="cash-flow-statement-2026-12-01-to-2026-12-31.pdf"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
    }]


def test_cash_flow_pdf_rejects_more_than_500_cash_accounts(monkeypatch):
    report = _report()
    report["cash_accounts"] = report["cash_accounts"] * 251
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/cash-flow-statement.pdf",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 422
    assert "500-account PDF limit" in response.json()["detail"]


def test_cash_flow_pdf_returns_not_found_for_missing_tenant(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, LookupError("tenant not found"))

    response = client.get(
        "/operator/reports/accounting/cash-flow-statement.pdf",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 404


def test_cash_flow_pdf_returns_bad_request_for_invalid_report(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, ValueError("invalid cash account setup"))

    response = client.get(
        "/operator/reports/accounting/cash-flow-statement.pdf",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 400
