"""XLSX rendering for general-ledger reports."""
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


def render_general_ledger_xlsx(report: dict[str, object]) -> bytes:
    """Render report metadata, account activity and balance summary to XLSX."""
    workbook = Workbook()
    info = workbook.active
    info.title = "Report Info"
    account = report["account"]
    info.append(["Field", "Value"])
    for field, value in [
        ("Report", "General Ledger"),
        ("Account ID", account["account_id"]),
        ("Account Code", account["code"]),
        ("Account Name", account["name"]),
        ("Account Type", account["account_type"]),
        ("Currency", account["currency"]),
        ("Date From", report["date_from"].isoformat()),
        ("Date To", report["date_to"].isoformat()),
        ("Tenant Timezone", report["timezone"]),
    ]:
        info.append([field, _safe_text(value)])
    _style_sheet(info, [24, 42])

    summary = workbook.create_sheet("Summary")
    summary.append(["Metric", "Value", "Currency"])
    summary.append(["Opening Balance", report["opening_balance"], account["currency"]])
    summary.append(["Closing Balance", report["closing_balance"], account["currency"]])
    summary.append(["Total Journal Lines", report["total"], ""])
    _style_sheet(summary, [28, 24, 16])
    for row in (2, 3):
        summary.cell(row=row, column=2).number_format = '#,##0.0000;[Red](#,##0.0000);-'

    transactions = workbook.create_sheet("Transactions")
    transactions.append([
        "Journal Entry ID", "Reference", "Description", "Effective At",
        "Journal Line ID", "Line Number", "Side", "Amount", "Memo",
        "Running Balance",
    ])
    for item in report["items"]:
        transactions.append([
            _safe_text(item["journal_entry_id"]),
            _safe_text(item["reference"]),
            _safe_text(item["description"]),
            item["effective_at"].isoformat(),
            _safe_text(item["journal_line_id"]),
            item["line_number"],
            _safe_text(item["side"]),
            item["amount"],
            _safe_text(item["memo"]),
            item["running_balance"],
        ])
    _style_sheet(transactions, [38, 20, 34, 28, 38, 14, 14, 20, 34, 22])
    for row in transactions.iter_rows(min_row=2, min_col=8, max_col=8):
        row[0].number_format = '#,##0.0000;[Red](#,##0.0000);-'
    for row in transactions.iter_rows(min_row=2, min_col=10, max_col=10):
        row[0].number_format = '#,##0.0000;[Red](#,##0.0000);-'

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
