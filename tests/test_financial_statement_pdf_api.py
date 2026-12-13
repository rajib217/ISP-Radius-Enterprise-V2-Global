from datetime import date
from decimal import Decimal
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.billing.financial_statement_pdf import (
    render_balance_sheet_pdf,
    render_income_statement_pdf,
)
from isp_radius.security.operator_auth import OperatorPrincipal


def _balance_sheet():
    return {
        "as_of": date(2026, 12, 12),
        "timezone": "Asia/Dhaka",
        "assets": [{
            "account_id": str(uuid4()), "code": "1000",
            "name": "Cash and Bank", "currency": "BDT", "is_active": True,
            "debit_total": Decimal("1000.0000"),
            "credit_total": Decimal("100.0000"),
            "normal_balance": Decimal("900.0000"),
        }],
        "liabilities": [{
            "account_id": str(uuid4()), "code": "2000",
            "name": "Accounts Payable", "currency": "BDT", "is_active": True,
            "debit_total": Decimal("0.0000"),
            "credit_total": Decimal("300.0000"),
            "normal_balance": Decimal("300.0000"),
        }],
        "equity_accounts": [{
            "account_id": str(uuid4()), "code": "3000",
            "name": "Owner Equity", "currency": "BDT", "is_active": True,
            "debit_total": Decimal("0.0000"),
            "credit_total": Decimal("0.0000"),
            "normal_balance": Decimal("0.0000"),
        }],
        "currency_totals": [{
            "currency": "BDT", "assets": Decimal("900.0000"),
            "liabilities": Decimal("300.0000"),
            "equity_accounts": Decimal("0.0000"),
            "unclosed_accumulated_earnings": Decimal("600.0000"),
            "total_equity": Decimal("600.0000"),
            "total_liabilities_and_equity": Decimal("900.0000"),
            "balance_difference": Decimal("0.0000"), "is_balanced": True,
        }],
        "earnings_basis": "cumulative_unclosed_revenue_less_expenses",
        "is_balanced": True,
    }


def _income_statement():
    return {
        "date_from": date(2026, 1, 1),
        "date_to": date(2026, 12, 31),
        "timezone": "Asia/Dhaka",
        "accounts": [
            {
                "account_id": str(uuid4()), "code": "4000",
                "name": "Service Revenue", "account_type": "revenue",
                "currency": "BDT", "debit_total": Decimal("0.0000"),
                "credit_total": Decimal("5000.0000"),
                "reported_amount": Decimal("5000.0000"),
            },
            {
                "account_id": str(uuid4()), "code": "5000",
                "name": "Operating Expenses", "account_type": "expense",
                "currency": "BDT", "debit_total": Decimal("1200.0000"),
                "credit_total": Decimal("0.0000"),
                "reported_amount": Decimal("1200.0000"),
            },
            {
                "account_id": str(uuid4()), "code": "4100",
                "name": "USD Revenue", "account_type": "revenue",
                "currency": "USD", "debit_total": Decimal("0.0000"),
                "credit_total": Decimal("100.0000"),
                "reported_amount": Decimal("100.0000"),
            },
        ],
        "currency_totals": [
            {
                "currency": "BDT", "revenue": Decimal("5000.0000"),
                "expense": Decimal("1200.0000"),
                "net_income": Decimal("3800.0000"),
            },
            {
                "currency": "USD", "revenue": Decimal("100.0000"),
                "expense": Decimal("0.0000"),
                "net_income": Decimal("100.0000"),
            },
        ],
    }


def _client(monkeypatch, *, balance=None, income=None):
    tenant_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()),
        email="billing@example.test",
        tenant_id=tenant_id,
        role="billing",
        session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )
    calls = {"balance": [], "income": []}

    def get_balance(connection, **kwargs):
        calls["balance"].append(kwargs)
        if isinstance(balance, Exception):
            raise balance
        return balance

    def get_income(connection, **kwargs):
        calls["income"].append(kwargs)
        if isinstance(income, Exception):
            raise income
        return income

    monkeypatch.setattr(
        "isp_radius.api.accounting_reports.get_balance_sheet", get_balance
    )
    monkeypatch.setattr(
        "isp_radius.api.accounting_reports.get_income_statement", get_income
    )
    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    return TestClient(app), principal, calls


def test_balance_sheet_pdf_renderer_returns_valid_pdf():
    pdf = render_balance_sheet_pdf(_balance_sheet())
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 1000


def test_income_statement_pdf_renderer_returns_valid_pdf():
    pdf = render_income_statement_pdf(_income_statement())
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 1000


def test_balance_sheet_pdf_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    report = _balance_sheet()
    client, principal, calls = _client(monkeypatch, balance=report)

    response = client.get(
        "/operator/reports/accounting/balance-sheet.pdf",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == (
        'attachment; filename="balance-sheet-2026-12-12.pdf"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert calls["balance"] == [{
        "tenant_id": principal.tenant_id,
        "as_of": date(2026, 12, 12),
    }]


def test_income_statement_pdf_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    report = _income_statement()
    client, principal, calls = _client(monkeypatch, income=report)

    response = client.get(
        "/operator/reports/accounting/income-statement.pdf",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == (
        'attachment; filename="income-statement-2026-01-01-to-2026-12-31.pdf"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert calls["income"] == [{
        "tenant_id": principal.tenant_id,
        "date_from": date(2026, 1, 1),
        "date_to": date(2026, 12, 31),
    }]


def test_balance_sheet_pdf_rejects_more_than_500_accounts(monkeypatch):
    report = _balance_sheet()
    report["assets"] = report["assets"] * 501
    client, _principal, _calls = _client(monkeypatch, balance=report)

    response = client.get(
        "/operator/reports/accounting/balance-sheet.pdf",
        params={"as_of": "2026-12-12"},
    )

    assert response.status_code == 422
    assert "500-account PDF limit" in response.json()["detail"]


def test_income_statement_pdf_rejects_more_than_500_accounts(monkeypatch):
    report = _income_statement()
    report["accounts"] = report["accounts"] * 167
    client, _principal, _calls = _client(monkeypatch, income=report)

    response = client.get(
        "/operator/reports/accounting/income-statement.pdf",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
    )

    assert response.status_code == 422
    assert "500-account PDF limit" in response.json()["detail"]


def test_financial_statement_pdf_returns_not_found_for_missing_tenant(monkeypatch):
    client, _principal, _calls = _client(
        monkeypatch,
        balance=LookupError("tenant not found"),
        income=LookupError("tenant not found"),
    )

    balance_response = client.get(
        "/operator/reports/accounting/balance-sheet.pdf",
        params={"as_of": "2026-12-12"},
    )
    income_response = client.get(
        "/operator/reports/accounting/income-statement.pdf",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
    )

    assert balance_response.status_code == 404
    assert income_response.status_code == 404
