"""Deterministic PDF rendering for immutable issued invoice snapshots."""
from __future__ import annotations

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


def render_invoice_pdf(invoice: dict[str, object]) -> bytes:
    """Render an issued invoice snapshot without database access or mutations."""
    if invoice.get("status") not in {"issued", "void"}:
        raise ValueError("only issued invoices can be rendered")

    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title=f"Invoice {invoice['invoice_number']}",
        author="ISP RADIUS Enterprise",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "InvoiceTitle",
        parent=styles["Title"],
        alignment=TA_CENTER,
        textColor=colors.HexColor("#183153"),
        spaceAfter=2 * mm,
    )
    subtitle_style = ParagraphStyle(
        "InvoiceSubtitle",
        parent=styles["Normal"],
        alignment=TA_CENTER,
        textColor=colors.HexColor("#526176"),
        spaceAfter=7 * mm,
    )
    label_style = ParagraphStyle(
        "InvoiceLabel",
        parent=styles["BodyText"],
        textColor=colors.HexColor("#526176"),
    )
    right_style = ParagraphStyle(
        "InvoiceRight",
        parent=styles["BodyText"],
        alignment=TA_RIGHT,
    )
    small_style = ParagraphStyle(
        "InvoiceSmall",
        parent=styles["BodyText"],
        fontSize=8,
        leading=10,
    )

    def display(value: object) -> str:
        if value is None or value == "":
            return "Not provided"
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return str(value)

    currency = str(invoice["currency"])
    status = str(invoice["status"]).upper()
    heading = "VOID INVOICE" if status == "VOID" else "INVOICE"
    details = [
        [Paragraph("Invoice number", label_style),
         Paragraph(escape(display(invoice["invoice_number"])), styles["BodyText"]),
         Paragraph("Status", label_style),
         Paragraph(escape(status), styles["BodyText"])],
        [Paragraph("Issue date", label_style),
         Paragraph(escape(display(invoice["issue_date"])), styles["BodyText"]),
         Paragraph("Due date", label_style),
         Paragraph(escape(display(invoice["due_date"])), styles["BodyText"])],
        [Paragraph("Subscriber", label_style),
         Paragraph(escape(display(invoice.get("customer_name"))), styles["BodyText"]),
         Paragraph("Username", label_style),
         Paragraph(escape(display(invoice.get("customer_username"))), styles["BodyText"])],
        [Paragraph("Service period", label_style),
         Paragraph(
             escape(
                 f"{display(invoice.get('service_period_start'))} to "
                 f"{display(invoice.get('service_period_end'))}"
                 if invoice.get("service_period_start") or invoice.get("service_period_end")
                 else "Not provided"
             ),
             styles["BodyText"],
         ),
         Paragraph("Currency", label_style),
         Paragraph(escape(currency), styles["BodyText"])],
    ]
    details_table = Table(
        details,
        colWidths=[29 * mm, 61 * mm, 25 * mm, 59 * mm],
        hAlign="LEFT",
    )
    details_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F2F5F9")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#F2F5F9")),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D7DEE8")),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))

    line_rows = [[
        Paragraph("#", small_style),
        Paragraph("Description", small_style),
        Paragraph("Qty", small_style),
        Paragraph("Unit price", small_style),
        Paragraph("Discount", small_style),
        Paragraph("Line total", small_style),
    ]]
    for line in invoice.get("lines", []):
        description = display(line.get("description"))
        plan_name = line.get("plan_name")
        plan_code = line.get("plan_code")
        if plan_name:
            description += f" ({plan_name})"
        if plan_code:
            description += f" [{plan_code}]"
        line_rows.append([
            Paragraph(escape(display(line.get("line_number"))), small_style),
            Paragraph(escape(description), small_style),
            Paragraph(escape(display(line.get("quantity"))), right_style),
            Paragraph(escape(f"{display(line.get('unit_price'))} {currency}"), right_style),
            Paragraph(escape(f"{display(line.get('discount_amount'))} {currency}"), right_style),
            Paragraph(escape(f"{display(line.get('line_total'))} {currency}"), right_style),
        ])
    line_table = Table(
        line_rows,
        colWidths=[10 * mm, 68 * mm, 17 * mm, 25 * mm, 25 * mm, 29 * mm],
        repeatRows=1,
        hAlign="LEFT",
    )
    line_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EEF5")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#183153")),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D7DEE8")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (2, 1), (-1, -1), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))

    totals = [
        [Paragraph("Subtotal", label_style),
         Paragraph(escape(f"{display(invoice['subtotal'])} {currency}"), right_style)],
        [Paragraph("Discount", label_style),
         Paragraph(escape(f"{display(invoice['discount_total'])} {currency}"), right_style)],
        [Paragraph("Tax", label_style),
         Paragraph(escape(f"{display(invoice['tax_total'])} {currency}"), right_style)],
        [Paragraph("Total due", styles["Heading3"]),
         Paragraph(escape(f"{display(invoice['total'])} {currency}"), right_style)],
    ]
    totals_table = Table(totals, colWidths=[42 * mm, 48 * mm], hAlign="RIGHT")
    totals_table.setStyle(TableStyle([
        ("LINEABOVE", (0, -1), (-1, -1), 0.8, colors.HexColor("#183153")),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))

    story = [
        Paragraph(heading, title_style),
        Paragraph(escape(display(invoice["invoice_number"])), subtitle_style),
        details_table,
        Spacer(1, 7 * mm),
        Paragraph("Invoice items", styles["Heading2"]),
        line_table,
        Spacer(1, 5 * mm),
        totals_table,
    ]
    if status == "VOID":
        story.extend([
            Spacer(1, 6 * mm),
            Paragraph(
                f"<b>Voided:</b> {escape(display(invoice.get('voided_at')))}",
                styles["BodyText"],
            ),
            Paragraph(
                f"<b>Void reason:</b> {escape(display(invoice.get('void_reason')))}",
                styles["BodyText"],
            ),
        ])
    story.extend([
        Spacer(1, 8 * mm),
        Paragraph(
            "This document reproduces the immutable issued invoice record. "
            "It does not make a claim of statutory tax or jurisdiction-specific fiscal compliance.",
            styles["Italic"],
        ),
    ])
    document.build(story)
    return buffer.getvalue()
