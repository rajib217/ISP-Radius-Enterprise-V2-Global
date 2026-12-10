"""Deterministic PDF rendering for immutable payment and refund receipt snapshots."""
from __future__ import annotations

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def render_receipt_pdf(receipt: dict[str, object]) -> bytes:
    """Render a receipt snapshot without querying or mutating financial records."""
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=20 * mm,
        leftMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Receipt {receipt['receipt_number']}",
        author="ISP RADIUS Enterprise",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReceiptTitle", parent=styles["Title"], alignment=TA_CENTER,
        textColor=colors.HexColor("#183153"), spaceAfter=5 * mm,
    )
    subtitle_style = ParagraphStyle(
        "ReceiptSubtitle", parent=styles["Normal"], alignment=TA_CENTER,
        textColor=colors.HexColor("#526176"), spaceAfter=8 * mm,
    )
    label_style = ParagraphStyle(
        "ReceiptLabel", parent=styles["BodyText"], textColor=colors.HexColor("#526176"),
    )
    value_style = styles["BodyText"]

    def display(value: object) -> str:
        if value is None or value == "":
            return "Not provided"
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return str(value)

    amount = f"{receipt['amount']} {receipt['currency']}"
    source_type = str(receipt["source_type"]).replace("_", " ").title()
    rows = [
        [Paragraph("Receipt number", label_style),
         Paragraph(escape(display(receipt["receipt_number"])), value_style)],
        [Paragraph("Receipt type", label_style), Paragraph(escape(source_type), value_style)],
        [Paragraph("Subscriber", label_style),
         Paragraph(escape(display(receipt.get("subscriber_name_snapshot"))), value_style)],
        [Paragraph("Username", label_style),
         Paragraph(escape(display(receipt.get("subscriber_username_snapshot"))), value_style)],
        [Paragraph("Payer", label_style),
         Paragraph(escape(display(receipt.get("payer_name_snapshot"))), value_style)],
        [Paragraph("Amount", label_style), Paragraph(escape(amount), value_style)],
        [Paragraph("Channel", label_style),
         Paragraph(escape(display(receipt.get("channel"))), value_style)],
        [Paragraph("Provider", label_style),
         Paragraph(escape(display(receipt.get("provider"))), value_style)],
        [Paragraph("External transaction", label_style),
         Paragraph(escape(display(receipt.get("external_transaction_id"))), value_style)],
        [Paragraph("Reference", label_style),
         Paragraph(escape(display(receipt.get("source_reference"))), value_style)],
        [Paragraph("Reason", label_style),
         Paragraph(escape(display(receipt.get("source_reason"))), value_style)],
        [Paragraph("Transaction time", label_style),
         Paragraph(escape(display(receipt.get("source_occurred_at"))), value_style)],
        [Paragraph("Issued at", label_style),
         Paragraph(escape(display(receipt.get("issued_at"))), value_style)],
        [Paragraph("Issued by", label_style),
         Paragraph(escape(display(receipt.get("issued_by"))), value_style)],
        [Paragraph("Journal entry", label_style),
         Paragraph(escape(display(receipt.get("journal_entry_id"))), value_style)],
    ]
    table = Table(rows, colWidths=[48 * mm, 112 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F2F5F9")),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D7DEE8")),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    document.build([
        Paragraph("PAYMENT RECEIPT" if receipt["source_type"] == "payment"
                  else "REFUND RECEIPT", title_style),
        Paragraph(escape(display(receipt["receipt_number"])), subtitle_style),
        table,
        Spacer(1, 8 * mm),
        Paragraph(
            "This document reproduces the immutable receipt record. "
            "It is not a tax invoice or a jurisdiction-specific fiscal receipt.",
            styles["Italic"],
        ),
    ])
    return buffer.getvalue()
