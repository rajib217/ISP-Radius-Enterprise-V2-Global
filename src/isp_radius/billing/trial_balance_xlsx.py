"""Deterministic XLSX rendering for accounting reports."""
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


def render_trial_balance_xlsx(report: dict[str, object]) -> bytes:
    """Render account detail and currency-separated totals into an XLSX workbook."""
    workbook = Workbook()
    info = workbook.active
    info.title = "Report Info"
    info.append(["Field", "Value"])
    info.append(["Report", "Trial Balance"])
    info.append(["As of", report["as_of"].isoformat()])
    info.append(["Tenant timezone", _safe_text(report["timezone"])])
    _style_sheet(info, widths=[24, 32])

    accounts = workbook.create_sheet("Accounts")
    accounts.append([
        "Account ID", "Account Code", "Account Name", "Account Type",
        "Currency", "Active", "Debit Total", "Credit Total", "Normal Balance",
    ])
    for account in report["accounts"]:
        accounts.append([
            _safe_text(account["account_id"]),
            _safe_text(account["code"]),
            _safe_text(account["name"]),
            _safe_text(account["account_type"]),
            _safe_text(account["currency"]),
            bool(account["is_active"]),
            account["debit_total"],
            account["credit_total"],
            account["normal_balance"],
        ])
    _style_sheet(accounts, widths=[38, 18, 34, 18, 14, 12, 20, 20, 20])
    for row in accounts.iter_rows(min_row=2, min_col=7, max_col=9):
        for cell in row:
            cell.number_format = '#,##0.0000;[Red](#,##0.0000);-'

    totals = workbook.create_sheet("Currency Totals")
    totals.append(["Currency", "Debit Total", "Credit Total", "Difference"])
    for item in report["currency_totals"]:
        totals.append([
            _safe_text(item["currency"]),
            item["debit_total"],
            item["credit_total"],
            item["difference"],
        ])
    _style_sheet(totals, widths=[16, 22, 22, 22])
    for row in totals.iter_rows(min_row=2, min_col=2, max_col=4):
        for cell in row:
            cell.number_format = '#,##0.0000;[Red](#,##0.0000);-'

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
