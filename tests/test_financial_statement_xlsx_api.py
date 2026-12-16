from datetime import date
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.billing.financial_statement_xlsx import (
    render_balance_sheet_xlsx,
    render_cash_flow_statement_xlsx,
    render_income_statement_xlsx,
)
from isp_radius.security.operator_auth import OperatorPrincipal


def _balance_sheet():
    return {
        "as_of": date(2026, 12, 12),
        "timezone": "Asia/Dhaka",
        "earnings_basis": "cumulative_unclosed_revenue_less_expenses",
        "is_balanced": True,
        "assets": [{
            "account_id": str(uuid4()), "code": "1000",
            "name": "=Untrusted Asset", "currency": "BDT", "is_active": True,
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


def _cash_flow():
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


def _client(monkeypatch, reports):
    tenant_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="billing@example.test",
        tenant_id=tenant_id, role="billing", session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )
    calls = {"balance": [], "income": [], "cash_flow": []}

    def getter(key):
        def get_report(connection, **kwargs):
            calls[key].append(kwargs)
            report = reports[key]
            if isinstance(report, Exception):
                raise report
            return report
        return get_report

    for key, function in (
        ("balance", "get_balance_sheet"),
        ("income", "get_income_statement"),
        ("cash_flow", "get_cash_flow_statement"),
    ):
        monkeypatch.setattr(
            f"isp_radius.api.accounting_reports.{function}", getter(key)
        )

    app = FastAPI()
    app.include_router(
        create_accounting_reports_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
        )
    )
    return TestClient(app), principal, calls


def _load(response):
    return load_workbook(BytesIO(response.content), data_only=True)


def test_balance_sheet_xlsx_renderer_preserves_numeric_values_and_safe_text():
    workbook = load_workbook(BytesIO(render_balance_sheet_xlsx(_balance_sheet())))
    assert workbook.sheetnames == ["Report Info", "Accounts", "Currency Totals"]
    accounts = workbook["Accounts"]
    assert accounts["D2"].value == "'=Untrusted Asset"
    assert accounts["G2"].data_type == "n"
    assert accounts["G2"].value == 1000
    assert workbook["Currency Totals"]["B2"].value == 900


def test_income_statement_xlsx_renderer_separates_currency_totals():
    workbook = load_workbook(BytesIO(render_income_statement_xlsx(_income_statement())))
    assert workbook.sheetnames == ["Report Info", "Accounts", "Currency Totals"]
    totals = workbook["Currency Totals"]
    assert totals.max_row == 3
    assert totals["A2"].value == "BDT"
    assert totals["D2"].value == 3800
    assert totals["A3"].value == "USD"
    assert totals["D3"].value == 100


def test_cash_flow_xlsx_renderer_includes_cash_accounts_and_reconciliation():
    workbook = load_workbook(BytesIO(render_cash_flow_statement_xlsx(_cash_flow())))
    assert workbook.sheetnames == ["Report Info", "Cash Accounts", "Currency Totals"]
    assert workbook["Cash Accounts"].max_row == 3
    totals = workbook["Currency Totals"]
    assert totals["H2"].value == 450
    assert totals["J2"].value == 1450
    assert totals["L2"].value is True
    assert totals["M2"].value is True


def test_balance_sheet_xlsx_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    report = _balance_sheet()
    client, principal, calls = _client(
        monkeypatch, {"balance": report, "income": _income_statement(), "cash_flow": _cash_flow()}
    )
    response = client.get(
        "/operator/reports/accounting/balance-sheet.xlsx",
        params={"as_of": "2026-12-12"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["content-disposition"] == (
        'attachment; filename="balance-sheet-2026-12-12.xlsx"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert _load(response).sheetnames == ["Report Info", "Accounts", "Currency Totals"]
    assert calls["balance"] == [{
        "tenant_id": principal.tenant_id, "as_of": date(2026, 12, 12),
    }]


def test_income_statement_xlsx_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    client, principal, calls = _client(
        monkeypatch, {"balance": _balance_sheet(), "income": _income_statement(), "cash_flow": _cash_flow()}
    )
    response = client.get(
        "/operator/reports/accounting/income-statement.xlsx",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
    )
    assert response.status_code == 200
    assert response.headers["content-disposition"] == (
        'attachment; filename="income-statement-2026-01-01-to-2026-12-31.xlsx"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert _load(response).sheetnames == ["Report Info", "Accounts", "Currency Totals"]
    assert calls["income"] == [{
        "tenant_id": principal.tenant_id,
        "date_from": date(2026, 1, 1),
        "date_to": date(2026, 12, 31),
    }]


def test_cash_flow_xlsx_endpoint_is_tenant_scoped_and_safe(monkeypatch):
    client, principal, calls = _client(
        monkeypatch, {"balance": _balance_sheet(), "income": _income_statement(), "cash_flow": _cash_flow()}
    )
    response = client.get(
        "/operator/reports/accounting/cash-flow-statement.xlsx",
        params={"date_from": "2026-12-01", "date_to": "2026-12-31"},
    )
    assert response.status_code == 200
    assert response.headers["content-disposition"] == (
        'attachment; filename="cash-flow-statement-2026-12-01-to-2026-12-31.xlsx"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    workbook = _load(response)
    assert workbook.sheetnames == ["Report Info", "Cash Accounts", "Currency Totals"]
    assert workbook["Currency Totals"]["A3"].value == "USD"
    assert calls["cash_flow"] == [{
        "tenant_id": principal.tenant_id,
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
    }]


def test_financial_statement_xlsx_endpoints_enforce_account_caps(monkeypatch):
    balance = _balance_sheet()
    balance["assets"] = balance["assets"] * 501
    income = _income_statement()
    income["accounts"] = income["accounts"] * 167
    cash_flow = _cash_flow()
    cash_flow["cash_accounts"] = cash_flow["cash_accounts"] * 251
    client, _principal, _calls = _client(
        monkeypatch, {"balance": balance, "income": income, "cash_flow": cash_flow}
    )
    requests = [
        ("/operator/reports/accounting/balance-sheet.xlsx", {"as_of": "2026-12-12"}),
        ("/operator/reports/accounting/income-statement.xlsx", {
            "date_from": "2026-01-01", "date_to": "2026-12-31",
        }),
        ("/operator/reports/accounting/cash-flow-statement.xlsx", {
            "date_from": "2026-12-01", "date_to": "2026-12-31",
        }),
    ]
    for path, params in requests:
        response = client.get(path, params=params)
        assert response.status_code == 422


def test_financial_statement_xlsx_endpoints_map_missing_tenant_to_404(monkeypatch):
    client, _principal, _calls = _client(
        monkeypatch, {
            "balance": LookupError("tenant not found"),
            "income": LookupError("tenant not found"),
            "cash_flow": LookupError("tenant not found"),
        }
    )
    requests = [
        ("/operator/reports/accounting/balance-sheet.xlsx", {"as_of": "2026-12-12"}),
        ("/operator/reports/accounting/income-statement.xlsx", {
            "date_from": "2026-01-01", "date_to": "2026-12-31",
        }),
        ("/operator/reports/accounting/cash-flow-statement.xlsx", {
            "date_from": "2026-12-01", "date_to": "2026-12-31",
        }),
    ]
    for path, params in requests:
        assert client.get(path, params=params).status_code == 404


def test_financial_statement_xlsx_endpoints_map_invalid_reports_to_400(monkeypatch):
    client, _principal, _calls = _client(
        monkeypatch, {
            "balance": ValueError("invalid as-of date"),
            "income": ValueError("invalid income statement range"),
            "cash_flow": ValueError("invalid cash-flow range"),
        }
    )
    requests = [
        ("/operator/reports/accounting/balance-sheet.xlsx", {"as_of": "2026-12-12"}),
        ("/operator/reports/accounting/income-statement.xlsx", {
            "date_from": "2026-01-01", "date_to": "2026-12-31",
        }),
        ("/operator/reports/accounting/cash-flow-statement.xlsx", {
            "date_from": "2026-12-01", "date_to": "2026-12-31",
        }),
    ]
    for path, params in requests:
        assert client.get(path, params=params).status_code == 400
