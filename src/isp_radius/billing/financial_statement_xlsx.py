"""Deterministic XLSX rendering for financial statements."""
from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def _safe_text(value: object) -> object:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _style_sheet(sheet, *, widths: list[int]) -> None:
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="243B53")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    sheet.row_dimensions[1].height = 30
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top")
    sheet.sheet_view.showGridLines = False


def _info_sheet(workbook: Workbook, rows: list[list[object]]) -> None:
    sheet = workbook.active
    sheet.title = "Report Info"
    sheet.append(["Field", "Value"])
    for row in rows:
        sheet.append([_safe_text(value) for value in row])
    _style_sheet(sheet, widths=[28, 44])


def _format_money(sheet, *, min_row: int, min_col: int, max_col: int) -> None:
    for row in sheet.iter_rows(
        min_row=min_row, min_col=min_col, max_col=max_col
    ):
        for cell in row:
            cell.number_format = '#,##0.0000;[Red](#,##0.0000);-'


def _save(workbook: Workbook) -> bytes:
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def render_balance_sheet_xlsx(report: dict[str, object]) -> bytes:
    """Render balance sheet account detail and currency-separated totals."""
    workbook = Workbook()
    _info_sheet(workbook, [
        ["Report", "Balance Sheet"],
        ["As of", report["as_of"].isoformat()],
        ["Tenant timezone", report["timezone"]],
        ["Earnings basis", report["earnings_basis"]],
        ["Is balanced", bool(report["is_balanced"])],
    ])

    accounts = workbook.create_sheet("Accounts")
    accounts.append([
        "Section", "Account ID", "Account Code", "Account Name",
        "Currency", "Active", "Debit Total", "Credit Total",
        "Normal Balance",
    ])
    for section, key in (
        ("Assets", "assets"),
        ("Liabilities", "liabilities"),
        ("Equity", "equity_accounts"),
    ):
        for account in report[key]:
            accounts.append([
                section,
                _safe_text(account["account_id"]),
                _safe_text(account["code"]),
                _safe_text(account["name"]),
                _safe_text(account["currency"]),
                bool(account["is_active"]),
                account["debit_total"],
                account["credit_total"],
                account["normal_balance"],
            ])
    _style_sheet(accounts, widths=[16, 38, 18, 34, 14, 12, 20, 20, 20])
    _format_money(accounts, min_row=2, min_col=7, max_col=9)

    totals = workbook.create_sheet("Currency Totals")
    totals.append([
        "Currency", "Assets", "Liabilities", "Equity Accounts",
        "Unclosed Accumulated Earnings", "Total Equity",
        "Total Liabilities and Equity", "Balance Difference", "Is Balanced",
    ])
    for item in report["currency_totals"]:
        totals.append([
            _safe_text(item["currency"]),
            item["assets"],
            item["liabilities"],
            item["equity_accounts"],
            item["unclosed_accumulated_earnings"],
            item["total_equity"],
            item["total_liabilities_and_equity"],
            item["balance_difference"],
            bool(item["is_balanced"]),
        ])
    _style_sheet(totals, widths=[14, 18, 18, 20, 30, 18, 30, 20, 14])
    _format_money(totals, min_row=2, min_col=2, max_col=8)
    return _save(workbook)


def render_income_statement_xlsx(report: dict[str, object]) -> bytes:
    """Render revenue/expense detail and currency-separated income totals."""
    workbook = Workbook()
    _info_sheet(workbook, [
        ["Report", "Income Statement"],
        ["Date from", report["date_from"].isoformat()],
        ["Date to", report["date_to"].isoformat()],
        ["Tenant timezone", report["timezone"]],
    ])

    accounts = workbook.create_sheet("Accounts")
    accounts.append([
        "Account ID", "Account Code", "Account Name", "Account Type",
        "Currency", "Debit Total", "Credit Total", "Reported Amount",
    ])
    for account in report["accounts"]:
        accounts.append([
            _safe_text(account["account_id"]),
            _safe_text(account["code"]),
            _safe_text(account["name"]),
            _safe_text(account["account_type"]),
            _safe_text(account["currency"]),
            account["debit_total"],
            account["credit_total"],
            account["reported_amount"],
        ])
    _style_sheet(accounts, widths=[38, 18, 34, 18, 14, 20, 20, 22])
    _format_money(accounts, min_row=2, min_col=6, max_col=8)

    totals = workbook.create_sheet("Currency Totals")
    totals.append(["Currency", "Revenue", "Expense", "Net Income"])
    for item in report["currency_totals"]:
        totals.append([
            _safe_text(item["currency"]),
            item["revenue"],
            item["expense"],
            item["net_income"],
        ])
    _style_sheet(totals, widths=[16, 22, 22, 22])
    _format_money(totals, min_row=2, min_col=2, max_col=4)
    return _save(workbook)


def render_cash_flow_statement_xlsx(report: dict[str, object]) -> bytes:
    """Render direct-method cash-flow detail and currency-separated totals."""
    workbook = Workbook()
    _info_sheet(workbook, [
        ["Report", "Cash Flow Statement"],
        ["Method", report["method"]],
        ["Date from", report["date_from"].isoformat()],
        ["Date to", report["date_to"].isoformat()],
        ["Tenant timezone", report["timezone"]],
        ["Is reconciled", bool(report["is_reconciled"])],
        ["Classification complete", bool(report["classification_complete"])],
    ])

    accounts = workbook.create_sheet("Cash Accounts")
    accounts.append(["Account ID", "Account Code", "Account Name", "Currency"])
    for account in report["cash_accounts"]:
        accounts.append([
            _safe_text(account["account_id"]),
            _safe_text(account["code"]),
            _safe_text(account["name"]),
            _safe_text(account["currency"]),
        ])
    _style_sheet(accounts, widths=[38, 18, 34, 14])

    totals = workbook.create_sheet("Currency Totals")
    totals.append([
        "Currency", "Opening Cash", "Operating Cash Flow",
        "Investing Cash Flow", "Financing Cash Flow",
        "Unclassified Cash Flow", "Unclassified Cash Movement",
        "Net Change in Cash", "Closing Cash", "Ledger Closing Cash",
        "Reconciliation Difference", "Is Reconciled",
        "Classification Complete",
    ])
    for item in report["currency_totals"]:
        totals.append([
            _safe_text(item["currency"]),
            item["opening_cash"],
            item["operating_cash_flow"],
            item["investing_cash_flow"],
            item["financing_cash_flow"],
            item["unclassified_cash_flow"],
            item["unclassified_cash_movement"],
            item["net_change_in_cash"],
            item["closing_cash"],
            item["ledger_closing_cash"],
            item["reconciliation_difference"],
            bool(item["is_reconciled"]),
            bool(item["classification_complete"]),
        ])
    _style_sheet(
        totals,
        widths=[14, 18, 22, 22, 22, 22, 25, 22, 18, 22, 26, 16, 24],
    )
    _format_money(totals, min_row=2, min_col=2, max_col=11)
    return _save(workbook)
