"""PDF rendering for bounded, currency-separated financial statements."""

from __future__ import annotations  # noqa: I001

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    TableStyle,
)


_NAVY = colors.HexColor("#183153")
_MUTED = colors.HexColor("#526176")
_GRID = colors.HexColor("#D7DEE8")
_PALE = colors.HexColor("#F5F7FA")


def _document(buffer: BytesIO, title: str) -> SimpleDocTemplate:
    return SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=12 * mm,
        leftMargin=12 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=title,
        author="ISP RADIUS Enterprise",
    )


def _styles():
    styles = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "FinancialTitle",
            parent=styles["Title"],
            alignment=TA_RIGHT,
            textColor=_NAVY,
            fontSize=16,
            spaceAfter=2 * mm,
        ),
        "meta": ParagraphStyle(
            "FinancialMeta",
            parent=styles["Normal"],
            textColor=_MUTED,
            fontSize=8,
            spaceAfter=5 * mm,
        ),
        "cell": ParagraphStyle(
            "FinancialCell",
            parent=styles["BodyText"],
            fontSize=7,
            leading=8.5,
        ),
        "right": ParagraphStyle(
            "FinancialRight",
            parent=styles["BodyText"],
            fontSize=7,
            leading=8.5,
            alignment=TA_RIGHT,
        ),
        "header": ParagraphStyle(
            "FinancialHeader",
            parent=styles["BodyText"],
            fontSize=7,
            leading=8.5,
            textColor=colors.white,
            fontName="Helvetica-Bold",
        ),
    }


def _value(item: object) -> str:
    if item is None or item == "":
        return ""
    if hasattr(item, "isoformat"):
        return item.isoformat()
    return str(item)


def _cell(item: object, styles, *, right: bool = False) -> Paragraph:
    return Paragraph(
        escape(_value(item)),
        styles["right"] if right else styles["cell"],
    )


def _table(data, widths, *, repeat_rows: int = 1) -> LongTable:
    table = LongTable(
        data,
        colWidths=[width * mm for width in widths],
        repeatRows=repeat_rows,
        hAlign="LEFT",
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), _NAVY),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, _PALE]),
        ("GRID", (0, 0), (-1, -1), 0.3, _GRID),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return table


def render_balance_sheet_pdf(report: dict[str, object]) -> bytes:
    """Render balance-sheet accounts and per-currency balancing summaries."""
    buffer = BytesIO()
    as_of = report["as_of"]
    document = _document(buffer, f"Balance Sheet {as_of}")
    styles = _styles()
    story = [
        Paragraph("BALANCE SHEET", styles["title"]),
        Paragraph(
            f"As of {escape(_value(as_of))} · Tenant timezone: "
            f"{escape(_value(report['timezone']))} · "
            f"Unclosed earnings basis: {escape(_value(report['earnings_basis']))}",
            styles["meta"],
        ),
    ]

    for totals in report["currency_totals"]:
        currency = escape(_value(totals["currency"]))
        story.append(Paragraph(f"Currency summary: {currency}", getSampleStyleSheet()["Heading3"]))
        headers = ["Assets", "Liabilities", "Equity accounts", "Unclosed earnings",
                   "Total equity", "Liabilities + equity", "Difference", "Balanced"]
        values = [
            totals["assets"], totals["liabilities"], totals["equity_accounts"],
            totals["unclosed_accumulated_earnings"], totals["total_equity"],
            totals["total_liabilities_and_equity"], totals["balance_difference"],
            totals["is_balanced"],
        ]
        summary = [[_cell(x, styles) for x in headers]]
        summary.append([_cell(x, styles, right=True) for x in values])
        story.extend([_table(summary, [30, 30, 30, 30, 25, 33, 25, 18]), Spacer(1, 4 * mm)])

    headers = ["Section", "Code", "Account name", "Currency", "Active",
               "Debit total", "Credit total", "Normal balance"]
    data = [[Paragraph(escape(x), styles["header"]) for x in headers]]
    for section, label in (
        ("assets", "Assets"),
        ("liabilities", "Liabilities"),
        ("equity_accounts", "Equity"),
    ):
        for account in report[section]:
            data.append([
                _cell(label, styles), _cell(account["code"], styles),
                _cell(account["name"], styles), _cell(account["currency"], styles),
                _cell(account["is_active"], styles),
                _cell(account["debit_total"], styles, right=True),
                _cell(account["credit_total"], styles, right=True),
                _cell(account["normal_balance"], styles, right=True),
            ])
    story.extend([
        Paragraph("Balance sheet accounts", getSampleStyleSheet()["Heading2"]),
        _table(data, [22, 18, 66, 18, 16, 32, 32, 32]),
    ])
    document.build(story)
    return buffer.getvalue()


def render_income_statement_pdf(report: dict[str, object]) -> bytes:
    """Render income/expense accounts and per-currency net-income summaries."""
    buffer = BytesIO()
    date_from, date_to = report["date_from"], report["date_to"]
    document = _document(buffer, f"Income Statement {date_from} to {date_to}")
    styles = _styles()
    story = [
        Paragraph("INCOME STATEMENT", styles["title"]),
        Paragraph(
            f"Period: {escape(_value(date_from))} to {escape(_value(date_to))} · "
            f"Tenant timezone: {escape(_value(report['timezone']))} · "
            "Basis: posted journal activity",
            styles["meta"],
        ),
    ]

    for totals in report["currency_totals"]:
        currency = escape(_value(totals["currency"]))
        story.append(Paragraph(f"Currency summary: {currency}", getSampleStyleSheet()["Heading3"]))
        headers = ["Revenue", "Expenses", "Net income"]
        values = [totals["revenue"], totals["expense"], totals["net_income"]]
        summary = [[_cell(x, styles) for x in headers]]
        summary.append([_cell(x, styles, right=True) for x in values])
        story.extend([_table(summary, [70, 70, 70]), Spacer(1, 4 * mm)])

    headers = ["Code", "Account name", "Type", "Currency",
               "Debit total", "Credit total", "Reported amount"]
    data = [[Paragraph(escape(x), styles["header"]) for x in headers]]
    for account in report["accounts"]:
        data.append([
            _cell(account["code"], styles), _cell(account["name"], styles),
            _cell(account["account_type"], styles), _cell(account["currency"], styles),
            _cell(account["debit_total"], styles, right=True),
            _cell(account["credit_total"], styles, right=True),
            _cell(account["reported_amount"], styles, right=True),
        ])
    story.extend([
        Paragraph("Revenue and expense accounts", getSampleStyleSheet()["Heading2"]),
        _table(data, [20, 78, 24, 18, 38, 38, 38]),
    ])
    document.build(story)
    return buffer.getvalue()


def render_trial_balance_pdf(report: dict[str, object]) -> bytes:
    """Render all chart-of-accounts balances and per-currency debit/credit totals."""
    buffer = BytesIO()
    as_of = report["as_of"]
    document = _document(buffer, f"Trial Balance {as_of}")
    styles = _styles()
    story = [
        Paragraph("TRIAL BALANCE", styles["title"]),
        Paragraph(
            f"As of {escape(_value(as_of))} · Tenant timezone: "
            f"{escape(_value(report['timezone']))} · Basis: posted/reversed journals",
            styles["meta"],
        ),
    ]

    for totals in report["currency_totals"]:
        currency = escape(_value(totals["currency"]))
        story.append(
            Paragraph(
                f"Currency summary: {currency}",
                getSampleStyleSheet()["Heading3"],
            )
        )
        headers = ["Debit total", "Credit total", "Difference"]
        values = [
            totals["debit_total"],
            totals["credit_total"],
            totals["difference"],
        ]
        summary = [[_cell(value, styles) for value in headers]]
        summary.append([_cell(value, styles, right=True) for value in values])
        story.extend([
            _table(summary, [55, 55, 55]),
            Spacer(1, 4 * mm),
        ])

    headers = [
        "Code", "Account name", "Type", "Currency", "Active",
        "Debit total", "Credit total", "Normal balance",
    ]
    data = [[Paragraph(escape(value), styles["header"]) for value in headers]]
    for account in report["accounts"]:
        data.append([
            _cell(account["code"], styles),
            _cell(account["name"], styles),
            _cell(account["account_type"], styles),
            _cell(account["currency"], styles),
            _cell(account["is_active"], styles),
            _cell(account["debit_total"], styles, right=True),
            _cell(account["credit_total"], styles, right=True),
            _cell(account["normal_balance"], styles, right=True),
        ])
    story.extend([
        Paragraph("Account balances", getSampleStyleSheet()["Heading2"]),
        _table(data, [20, 76, 24, 18, 16, 32, 32, 32]),
    ])
    document.build(story)
    return buffer.getvalue()


def render_cash_flow_statement_pdf(report: dict[str, object]) -> bytes:
    """Render direct-method cash flows and reconciliation per currency."""
    buffer = BytesIO()
    date_from, date_to = report["date_from"], report["date_to"]
    document = _document(buffer, f"Cash Flow Statement {date_from} to {date_to}")
    styles = _styles()
    story = [
        Paragraph("CASH FLOW STATEMENT", styles["title"]),
        Paragraph(
            f"Period: {escape(_value(date_from))} to {escape(_value(date_to))} · "
            f"Tenant timezone: {escape(_value(report['timezone']))} · "
            f"Method: {escape(_value(report['method']))}",
            styles["meta"],
        ),
    ]

    for totals in report["currency_totals"]:
        currency = escape(_value(totals["currency"]))
        story.append(
            Paragraph(
                f"Currency summary: {currency}",
                getSampleStyleSheet()["Heading3"],
            )
        )
        headers = [
            "Opening cash", "Operating", "Investing", "Financing",
            "Unclassified", "Net change", "Closing cash",
            "Ledger closing", "Difference", "Reconciled",
        ]
        values = [
            totals["opening_cash"], totals["operating_cash_flow"],
            totals["investing_cash_flow"], totals["financing_cash_flow"],
            totals["unclassified_cash_flow"], totals["net_change_in_cash"],
            totals["closing_cash"], totals["ledger_closing_cash"],
            totals["reconciliation_difference"], totals["is_reconciled"],
        ]
        summary = [[_cell(value, styles) for value in headers]]
        summary.append([_cell(value, styles, right=True) for value in values])
        story.extend([
            _table(summary, [23, 23, 23, 23, 23, 23, 23, 23, 23, 18]),
            Spacer(1, 3 * mm),
            Paragraph(
                "Classification complete: "
                + escape(_value(totals["classification_complete"]))
                + " · Unclassified cash movement: "
                + escape(_value(totals["unclassified_cash_movement"])),
                styles["meta"],
            ),
        ])

    headers = ["Code", "Cash-equivalent account", "Currency"]
    data = [[Paragraph(escape(value), styles["header"]) for value in headers]]
    for account in report["cash_accounts"]:
        data.append([
            _cell(account["code"], styles),
            _cell(account["name"], styles),
            _cell(account["currency"], styles),
        ])
    story.extend([
        Paragraph("Cash-equivalent accounts included", getSampleStyleSheet()["Heading2"]),
        _table(data, [30, 110, 30]),
        Spacer(1, 3 * mm),
        Paragraph(
            "This report uses posted and reversed journal entries and the "
            "effective-dated cash-flow account classifications configured for "
            "the tenant. Currency totals are kept separate; no FX conversion "
            "or cross-currency aggregation is performed.",
            styles["meta"],
        ),
    ])
    document.build(story)
    return buffer.getvalue()


def render_general_ledger_pdf(report: dict[str, object]) -> bytes:
    """Render a bounded account ledger with opening, running and closing balances."""
    buffer = BytesIO()
    account = report["account"]
    date_from, date_to = report["date_from"], report["date_to"]
    document = _document(
        buffer,
        f"General Ledger {account['code']} {date_from} to {date_to}",
    )
    styles = _styles()
    normal_side = (
        "debit" if account["account_type"] in {"asset", "expense"} else "credit"
    )
    story = [
        Paragraph("GENERAL LEDGER", styles["title"]),
        Paragraph(
            f"Account: {escape(_value(account['code']))} · "
            f"{escape(_value(account['name']))} · "
            f"Type: {escape(_value(account['account_type']))} · "
            f"Currency: {escape(_value(account['currency']))}",
            styles["meta"],
        ),
        Paragraph(
            f"Period: {escape(_value(date_from))} to {escape(_value(date_to))} · "
            f"Tenant timezone: {escape(_value(report['timezone']))} · "
            f"Normal balance side: {normal_side}",
            styles["meta"],
        ),
    ]
    summary_headers = ["Opening balance", "Closing balance", "Transaction lines"]
    summary_values = [
        report["opening_balance"], report["closing_balance"], report["total"],
    ]
    summary = [[_cell(value, styles) for value in summary_headers]]
    summary.append([_cell(value, styles, right=True) for value in summary_values])
    story.extend([
        _table(summary, [55, 55, 55]),
        Spacer(1, 4 * mm),
        Paragraph("Journal activity", getSampleStyleSheet()["Heading2"]),
    ])
    headers = [
        "Effective at", "Reference", "Description", "Line", "Side",
        "Amount", "Memo", "Running balance",
    ]
    data = [[Paragraph(escape(value), styles["header"]) for value in headers]]
    for item in report["items"]:
        data.append([
            _cell(item["effective_at"], styles),
            _cell(item["reference"], styles),
            _cell(item["description"], styles),
            _cell(item["line_number"], styles, right=True),
            _cell(item["side"], styles),
            _cell(item["amount"], styles, right=True),
            _cell(item["memo"], styles),
            _cell(item["running_balance"], styles, right=True),
        ])
    if not report["items"]:
        data.append([_cell("No journal activity in this period", styles), *[
            _cell("", styles) for _ in range(7)
        ]])
    story.append(_table(data, [28, 24, 43, 12, 14, 22, 42, 25]))
    story.extend([
        Spacer(1, 4 * mm),
        Paragraph(
            "Read-only report based on posted and reversed journal entries. "
            "Running balances use the account's normal-balance convention. "
            "The report preserves the tenant-local inclusive date range and "
            "does not combine currencies or perform FX conversion.",
            styles["meta"],
        ),
    ])
    document.build(story)
    return buffer.getvalue()
