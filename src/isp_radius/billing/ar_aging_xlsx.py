"""XLSX rendering for accounts-receivable aging reports."""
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


def render_ar_aging_xlsx(report: dict[str, object]) -> bytes:
    """Render invoice-level receivables and currency-separated aging totals."""
    workbook = Workbook()
    info = workbook.active
    info.title = "Report Info"
    info.append(["Field", "Value"])
    info.append(["Report", "Accounts Receivable Aging"])
    info.append(["As Of", report["as_of"].isoformat()])
    info.append(["Tenant Timezone", _safe_text(report["timezone"])])
    info.append(["Outstanding Invoices", report["total"]])
    _style_sheet(info, [26, 36])

    invoices = workbook.create_sheet("Invoices")
    invoices.append([
        "Invoice ID", "Subscriber ID", "Invoice Number", "Customer Name",
        "Username", "Issue Date", "Due Date", "Currency", "Invoice Total",
        "Debit Notes", "Allocated Payments", "Reversed Allocations",
        "Credit Notes", "Outstanding", "Days Overdue", "Aging Bucket",
    ])
    for item in report["items"]:
        invoices.append([
            _safe_text(item["invoice_id"]),
            _safe_text(item["subscriber_id"]),
            _safe_text(item["invoice_number"]),
            _safe_text(item["customer_name"]),
            _safe_text(item["customer_username"]),
            item["issue_date"],
            item["due_date"],
            _safe_text(item["currency"]),
            item["invoice_total"],
            item["debited_amount"],
            item["allocated_amount"],
            item["reversed_allocation_amount"],
            item["credited_amount"],
            item["outstanding_amount"],
            item["days_overdue"],
            _safe_text(item["aging_bucket"]),
        ])
    _style_sheet(invoices, [38, 38, 22, 30, 22, 14, 14, 12, 18, 18, 20, 22, 18, 18, 16, 18])
    for row in invoices.iter_rows(min_row=2, min_col=9, max_col=14):
        for cell in row:
            cell.number_format = '#,##0.0000;[Red](#,##0.0000);-'

    totals = workbook.create_sheet("Currency Aging")
    totals.append([
        "Currency", "Invoice Count", "Total Outstanding", "Current",
        "1-30 Days", "31-60 Days", "61-90 Days", "91+ Days",
    ])
    for item in report["currency_totals"]:
        totals.append([
            _safe_text(item["currency"]),
            item["invoice_count"],
            item["total_outstanding"],
            item["current"],
            item["days_1_30"],
            item["days_31_60"],
            item["days_61_90"],
            item["days_91_plus"],
        ])
    _style_sheet(totals, [14, 16, 22, 20, 20, 20, 20, 20])
    for row in totals.iter_rows(min_row=2, min_col=3, max_col=8):
        for cell in row:
            cell.number_format = '#,##0.0000;[Red](#,##0.0000);-'

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
