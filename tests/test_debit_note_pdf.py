from datetime import UTC, datetime
from decimal import Decimal

from isp_radius.billing.debit_note_pdf import render_debit_note_pdf


def test_debit_note_pdf_renders_immutable_note_and_invoice_context():
    debit_note = {
        "debit_note_number": "DN-2026-000001",
        "issued_at": datetime(2026, 12, 12, tzinfo=UTC),
        "currency": "BDT",
        "amount": Decimal("1250.0000"),
        "reason": "<script>additional service charge & correction</script>",
    }
    invoice = {
        "invoice_number": "INV-2026-000123",
        "customer_name": "Subscriber <One>",
        "customer_username": "user&one",
    }

    pdf = render_debit_note_pdf(debit_note, invoice)

    assert pdf.startswith(b"%PDF-")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert len(pdf) > 1000


def test_debit_note_pdf_renders_when_optional_invoice_context_is_missing():
    debit_note = {
        "debit_note_number": "DN-2026-000001",
        "issued_at": datetime(2026, 12, 12, tzinfo=UTC),
        "currency": "BDT",
        "amount": Decimal("10.0000"),
    }
    pdf = render_debit_note_pdf(debit_note, {})

    assert pdf.startswith(b"%PDF-")
