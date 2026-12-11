"""Deterministic PDF rendering for subscriber accounts-receivable statements."""
from __future__ import annotations

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def render_subscriber_statement_pdf(statement: dict[str, object]) -> bytes:
    """Render a bounded statement snapshot without database access or mutation."""
    subscriber = statement["subscriber"]
    items = statement["items"]
    totals = statement["currency_totals"]
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer, pagesize=landscape(A4), rightMargin=12 * mm, leftMargin=12 * mm,
        topMargin=12 * mm, bottomMargin=12 * mm,
        title=f"Account statement {subscriber['username']}",
        author="ISP RADIUS Enterprise",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "StatementTitle", parent=styles["Title"], alignment=TA_CENTER,
        textColor=colors.HexColor("#183153"), spaceAfter=2 * mm,
    )
    meta_style = ParagraphStyle(
        "StatementMeta", parent=styles["Normal"], alignment=TA_CENTER,
        textColor=colors.HexColor("#526176"), spaceAfter=5 * mm,
    )
    small_style = ParagraphStyle(
        "StatementSmall", parent=styles["BodyText"], fontSize=7, leading=9,
    )

    def safe(value: object) -> str:
        if value is None or value == "":
            return "Not provided"
        if hasattr(value, "isoformat"):
            return escape(value.isoformat())
        return escape(str(value))

    story = [
        Paragraph("SUBSCRIBER ACCOUNT STATEMENT", title_style),
        Paragraph(
            f"{safe(subscriber['full_name'])} ({safe(subscriber['username'])})"
            f" &nbsp; | &nbsp; {safe(statement['date_from'])} to "
            f"{safe(statement['date_to'])} &nbsp; | &nbsp; "
            f"Timezone: {safe(statement['timezone'])}", meta_style,
        ),
    ]
    summary_rows = [[
        Paragraph("<b>Currency</b>", small_style),
        Paragraph("<b>Opening balance</b>", small_style),
        Paragraph("<b>Period debits</b>", small_style),
        Paragraph("<b>Period credits</b>", small_style),
        Paragraph("<b>Closing balance</b>", small_style),
        Paragraph("<b>Transactions</b>", small_style),
    ]]
    for total in totals:
        summary_rows.append([
            safe(total["currency"]), safe(total["opening_balance"]),
            safe(total["period_debits"]), safe(total["period_credits"]),
            safe(total["closing_balance"]), safe(total["transaction_count"]),
        ])
    summary = Table(summary_rows, colWidths=[25 * mm, 37 * mm, 37 * mm, 37 * mm, 37 * mm, 25 * mm])
    summary.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EAF0F6")),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D7DEE8")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.extend([summary, Spacer(1, 5 * mm)])
    header = ["Date/time", "Type", "Reference / description", "Currency", "Debit", "Credit", "Running balance"]
    rows = [[Paragraph(f"<b>{name}</b>", small_style) for name in header]]
    for item in items:
        description = safe(item["reference"])
        if item["description"]:
            description += "<br/>" + safe(item["description"])
        rows.append([
            safe(item["occurred_at"]),
            safe(item["transaction_type"].replace("_", " ").title()),
            Paragraph(description, small_style), safe(item["currency"]),
            safe(item["debit_amount"]), safe(item["credit_amount"]),
            safe(item["running_balance"]),
        ])
    ledger = Table(
        rows, colWidths=[35 * mm, 30 * mm, 67 * mm, 20 * mm, 30 * mm, 30 * mm, 35 * mm],
        repeatRows=1, hAlign="LEFT",
    )
    ledger.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#183153")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#D7DEE8")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7F9FC")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (4, 1), (-1, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.extend([
        ledger, Spacer(1, 4 * mm),
        Paragraph(
            "This statement is an accounts-receivable history generated from "
            "recorded financial events. Each currency is shown separately. "
            "It is not a tax invoice or a statutory financial statement.",
            styles["Italic"],
        ),
    ])
    document.build(story)
    return buffer.getvalue()
