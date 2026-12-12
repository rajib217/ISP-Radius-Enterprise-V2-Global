"""Deterministic PDF rendering for accounts-receivable aging reports."""
from __future__ import annotations

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle


def render_ar_aging_pdf(report: dict[str, object]) -> bytes:
    """Render a bounded, currency-separated aging report without database access."""
    buffer = BytesIO()
    as_of = report["as_of"]
    document = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=10 * mm,
        leftMargin=10 * mm,
        topMargin=13 * mm,
        bottomMargin=13 * mm,
        title=f"Accounts Receivable Aging {as_of}",
        author="ISP RADIUS Enterprise",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "AgingTitle", parent=styles["Title"], alignment=TA_RIGHT,
        textColor=colors.HexColor("#183153"), fontSize=16, spaceAfter=2 * mm,
    )
    meta_style = ParagraphStyle(
        "AgingMeta", parent=styles["Normal"], textColor=colors.HexColor("#526176"),
        fontSize=8, spaceAfter=5 * mm,
    )
    cell_style = ParagraphStyle(
        "AgingCell", parent=styles["BodyText"], fontSize=6.5, leading=8,
    )
    header_style = ParagraphStyle(
        "AgingHeader", parent=cell_style, textColor=colors.white,
        fontName="Helvetica-Bold",
    )
    right_style = ParagraphStyle(
        "AgingRight", parent=cell_style, alignment=TA_RIGHT,
    )

    def value(item: object) -> str:
        if item is None or item == "":
            return ""
        if hasattr(item, "isoformat"):
            return item.isoformat()
        return str(item)

    def cell(item: object, *, right: bool = False) -> Paragraph:
        style = right_style if right else cell_style
        return Paragraph(escape(value(item)), style)

    story = [
        Paragraph("ACCOUNTS RECEIVABLE AGING", title_style),
        Paragraph(
            f"As of {escape(value(as_of))} · Tenant timezone: "
            f"{escape(value(report['timezone']))} · {int(report['total'])} outstanding invoices",
            meta_style,
        ),
    ]
    for totals in report["currency_totals"]:
        currency = escape(value(totals["currency"]))
        story.append(Paragraph(f"Currency summary: {currency}", styles["Heading3"]))
        summary = [[
            "Invoices", "Total outstanding", "Current", "1-30 days",
            "31-60 days", "61-90 days", "91+ days",
        ], [
            value(totals["invoice_count"]), value(totals["total_outstanding"]),
            value(totals["current"]), value(totals["days_1_30"]),
            value(totals["days_31_60"]), value(totals["days_61_90"]),
            value(totals["days_91_plus"]),
        ]]
        summary_table = LongTable(
            [[cell(x) for x in summary[0]], [cell(x, right=True) for x in summary[1]]],
            colWidths=[23 * mm, 38 * mm, 31 * mm, 31 * mm, 31 * mm, 31 * mm, 31 * mm],
        )
        summary_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#183153")),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#D7DEE8")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.extend([summary_table, Spacer(1, 4 * mm)])

    headers = [
        "Invoice", "Customer", "Username", "Issue date", "Due date", "Currency",
        "Invoice total", "Debit", "Allocated", "Reversed", "Credit",
        "Outstanding", "Days late", "Bucket",
    ]
    widths = [20, 25, 18, 16, 16, 12, 20, 16, 18, 16, 16, 21, 12, 20]
    data = [[Paragraph(escape(item), header_style) for item in headers]]
    for item in report["items"]:
        data.append([
            cell(item["invoice_number"]), cell(item["customer_name"]),
            cell(item["customer_username"]), cell(item["issue_date"]),
            cell(item["due_date"]), cell(item["currency"]),
            cell(item["invoice_total"], right=True),
            cell(item["debited_amount"], right=True),
            cell(item["allocated_amount"], right=True),
            cell(item["reversed_allocation_amount"], right=True),
            cell(item["credited_amount"], right=True),
            cell(item["outstanding_amount"], right=True),
            cell(item["days_overdue"], right=True), cell(item["aging_bucket"]),
        ])
    table = LongTable(
        data, colWidths=[w * mm for w in widths], repeatRows=1, hAlign="LEFT",
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#183153")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F5F7FA")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D7DEE8")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.extend([Paragraph("Outstanding invoices", styles["Heading2"]), table])
    document.build(story)
    return buffer.getvalue()
