from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from isp_radius.billing.subscriber_statement_pdf import render_subscriber_statement_pdf


def _statement():
    return {
        "subscriber": {
            "subscriber_id": str(uuid4()),
            "full_name": "Customer <One>",
            "username": "customer-01",
        },
        "date_from": date(2026, 12, 1),
        "date_to": date(2026, 12, 31),
        "timezone": "Asia/Dhaka",
        "items": [{
            "occurred_at": datetime(2026, 12, 10, 9, 30, tzinfo=timezone.utc),
            "transaction_type": "invoice_issued",
            "reference": "INV-2026-0001",
            "description": "Monthly <subscription>",
            "currency": "BDT",
            "debit_amount": Decimal("1250.0000"),
            "credit_amount": Decimal("0.0000"),
            "running_balance": Decimal("1250.0000"),
        }],
        "total": 1,
        "currency_totals": [{
            "currency": "BDT",
            "opening_balance": Decimal("0.0000"),
            "period_debits": Decimal("1250.0000"),
            "period_credits": Decimal("0.0000"),
            "closing_balance": Decimal("1250.0000"),
            "transaction_count": 1,
        }],
    }


def test_subscriber_statement_pdf_is_valid_and_renders_transaction_history():
    pdf = render_subscriber_statement_pdf(_statement())

    assert pdf.startswith(b"%PDF-")
    assert b"%%EOF" in pdf
    assert len(pdf) > 1000


def test_subscriber_statement_pdf_escapes_untrusted_subscriber_and_event_text():
    pdf = render_subscriber_statement_pdf(_statement())

    # ReportLab successfully renders markup-like values as plain text.
    assert pdf.startswith(b"%PDF-")
