from datetime import date
from decimal import Decimal
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.billing.financial_statement_pdf import render_trial_balance_pdf
from isp_radius.security.operator_auth import OperatorPrincipal


def _report():
    return {
        "as_of": date(2026, 12, 31),
        "timezone": "Asia/Dhaka",
        "accounts": [
            {
                "account_id": str(uuid4()), "code": "1000",
                "name": "Cash and Bank", "account_type": "asset",
                "currency": "BDT", "is_active": True,
                "debit_total": Decimal("1000.0000"),
                "credit_total": Decimal("100.0000"),
                "normal_balance": Decimal("900.0000"),
            },
            {
                "account_id": str(uuid4()), "code": "2000",
                "name": "Accounts Payable", "account_type": "liability",
                "currency": "BDT", "is_active": True,
                "debit_total": Decimal("100.0000"),
                "credit_total": Decimal("300.0000"),
                "normal_balance": Decimal("200.0000"),
            },
            {
                "account_id": str(uuid4()), "code": "1010",
                "name": "USD Bank", "account_type": "asset",
                "currency": "USD", "is_active": False,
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


def test_trial_balance_pdf_renderer_returns_valid_pdf():
    pdf = render_trial_balance_pdf(_report())
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 1000


def test_trial_balance_pdf_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    report = _report()
    client, principal, calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/trial-balance.pdf",
        params={"as_of": "2026-12-31"},
    )

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == (
        'attachment; filename="trial-balance-2026-12-31.pdf"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert calls == [{
        "tenant_id": principal.tenant_id,
        "as_of": date(2026, 12, 31),
    }]


def test_trial_balance_pdf_rejects_more_than_500_accounts(monkeypatch):
    report = _report()
    report["accounts"] = report["accounts"] * 167
    client, _principal, _calls = _client(monkeypatch, report)

    response = client.get(
        "/operator/reports/accounting/trial-balance.pdf",
        params={"as_of": "2026-12-31"},
    )

    assert response.status_code == 422
    assert "500-account PDF limit" in response.json()["detail"]


def test_trial_balance_pdf_returns_not_found_for_missing_tenant(monkeypatch):
    client, _principal, _calls = _client(monkeypatch, LookupError("tenant not found"))

    response = client.get(
        "/operator/reports/accounting/trial-balance.pdf",
        params={"as_of": "2026-12-31"},
    )

    assert response.status_code == 404
