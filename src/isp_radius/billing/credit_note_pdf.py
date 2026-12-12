"""Deterministic PDF rendering for immutable credit-note records."""
from __future__ import annotations

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def render_credit_note_pdf(
    credit_note: dict[str, object], invoice: dict[str, object]
) -> bytes:
    """Render an issued credit note and its source invoice context without writes."""
    buffer = BytesIO()
    number = str(credit_note["credit_note_number"])
    currency = str(credit_note["currency"])
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title=f"Credit Note {number}",
        author="ISP RADIUS Enterprise",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "CreditNoteTitle", parent=styles["Title"], alignment=TA_CENTER,
        textColor=colors.HexColor("#183153"), spaceAfter=2 * mm,
    )
    subtitle_style = ParagraphStyle(
        "CreditNoteSubtitle", parent=styles["Normal"], alignment=TA_CENTER,
        textColor=colors.HexColor("#526176"), spaceAfter=7 * mm,
    )
    label_style = ParagraphStyle(
        "CreditNoteLabel", parent=styles["BodyText"],
        textColor=colors.HexColor("#526176"),
    )
    right_style = ParagraphStyle(
        "CreditNoteRight", parent=styles["BodyText"], alignment=TA_RIGHT,
    )

    def display(value: object) -> str:
        if value is None or value == "":
            return "Not provided"
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return str(value)

    rows = [
        [Paragraph("Credit note", label_style),
         Paragraph(escape(number), styles["BodyText"]),
         Paragraph("Issued", label_style),
         Paragraph(escape(display(credit_note["issued_at"])), styles["BodyText"])],
        [Paragraph("Source invoice", label_style),
         Paragraph(escape(display(invoice.get("invoice_number"))), styles["BodyText"]),
         Paragraph("Currency", label_style),
         Paragraph(escape(currency), styles["BodyText"])],
        [Paragraph("Subscriber", label_style),
         Paragraph(escape(display(invoice.get("customer_name"))), styles["BodyText"]),
         Paragraph("Username", label_style),
         Paragraph(escape(display(invoice.get("customer_username"))), styles["BodyText"])],
    ]
    details = Table(rows, colWidths=[30 * mm, 60 * mm, 25 * mm, 59 * mm])
    details.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F2F5F9")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#F2F5F9")),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D7DEE8")),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    amount = escape(f"{display(credit_note['amount'])} {currency}")
    totals = Table(
        [[Paragraph("Credit amount", label_style), Paragraph(amount, right_style)]],
        colWidths=[45 * mm, 45 * mm], hAlign="RIGHT",
    )
    totals.setStyle(TableStyle([
        ("LINEABOVE", (0, 0), (-1, 0), 0.8, colors.HexColor("#183153")),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    story = [
        Paragraph("CREDIT NOTE", title_style),
        Paragraph(escape(number), subtitle_style),
        details,
        Spacer(1, 10 * mm),
        Paragraph("Reason", styles["Heading2"]),
        Paragraph(escape(display(credit_note.get("reason"))), styles["BodyText"]),
        Spacer(1, 10 * mm),
        totals,
        Spacer(1, 10 * mm),
        Paragraph(
            "This document reproduces the immutable credit-note record. "
            "It is not a tax invoice or a claim of jurisdiction-specific fiscal compliance.",
            styles["Italic"],
        ),
    ]
    document.build(story)
    return buffer.getvalue()
