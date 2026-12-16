"""XLSX rendering for balance-sheet reports."""
from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def _safe_text(value: object) -> object:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _style_sheet(sheet, widths: list[int]) -> None:
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.sheet_view.showGridLines = False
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


def _account_sheet(workbook: Workbook, title: str, accounts: list[dict]) -> None:
    sheet = workbook.create_sheet(title)
    sheet.append([
        "Account ID", "Account Code", "Account Name", "Currency", "Active",
        "Debit Total", "Credit Total", "Normal Balance",
    ])
    for account in accounts:
        sheet.append([
            _safe_text(account["account_id"]),
            _safe_text(account["code"]),
            _safe_text(account["name"]),
            _safe_text(account["currency"]),
            bool(account["is_active"]),
            account["debit_total"],
            account["credit_total"],
            account["normal_balance"],
        ])
    _style_sheet(sheet, [38, 18, 34, 14, 12, 20, 20, 20])
    for row in sheet.iter_rows(min_row=2, min_col=6, max_col=8):
        for cell in row:
            cell.number_format = '#,##0.0000;[Red](#,##0.0000);-'


def render_balance_sheet_xlsx(report: dict[str, object]) -> bytes:
    """Render balance-sheet sections and currency reconciliation to XLSX."""
    workbook = Workbook()
    info = workbook.active
    info.title = "Report Info"
    info.append(["Field", "Value"])
    for field, value in [
        ("Report", "Balance Sheet"),
        ("As Of", report["as_of"].isoformat()),
        ("Tenant Timezone", report["timezone"]),
        ("Earnings Basis", report["earnings_basis"]),
        ("Balanced Across Currencies", report["is_balanced"]),
    ]:
        info.append([field, _safe_text(value)])
    _style_sheet(info, [30, 48])

    _account_sheet(workbook, "Assets", report["assets"])
    _account_sheet(workbook, "Liabilities", report["liabilities"])
    _account_sheet(workbook, "Equity", report["equity_accounts"])

    totals = workbook.create_sheet("Currency Summary")
    totals.append([
        "Currency", "Assets", "Liabilities", "Equity Accounts",
        "Unclosed Accumulated Earnings", "Total Equity",
        "Total Liabilities and Equity", "Balance Difference", "Balanced",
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
    _style_sheet(totals, [14, 20, 20, 20, 30, 20, 30, 20, 12])
    for row in totals.iter_rows(min_row=2, min_col=2, max_col=8):
        for cell in row:
            cell.number_format = '#,##0.0000;[Red](#,##0.0000);-'

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
