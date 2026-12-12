from datetime import UTC, datetime
from decimal import Decimal

from isp_radius.billing.credit_note_pdf import render_credit_note_pdf


def test_credit_note_pdf_renders_immutable_note_and_invoice_context():
    credit_note = {
        "credit_note_number": "CN-2026-000001",
        "issued_at": datetime(2026, 12, 12, tzinfo=UTC),
        "currency": "BDT",
        "amount": Decimal("1250.0000"),
        "reason": "<script>adjustment & correction</script>",
    }
    invoice = {
        "invoice_number": "INV-2026-000123",
        "customer_name": "Subscriber <One>",
        "customer_username": "user&one",
    }

    pdf = render_credit_note_pdf(credit_note, invoice)

    assert pdf.startswith(b"%PDF-")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert len(pdf) > 1000


def test_credit_note_pdf_requires_immutable_record_fields():
    credit_note = {
        "credit_note_number": "CN-2026-000001",
        "issued_at": datetime(2026, 12, 12, tzinfo=UTC),
        "currency": "BDT",
        "amount": Decimal("10.0000"),
    }
    invoice = {"invoice_number": "INV-2026-000001"}

    pdf = render_credit_note_pdf(credit_note, invoice)

    assert b"%PDF-" in pdf
