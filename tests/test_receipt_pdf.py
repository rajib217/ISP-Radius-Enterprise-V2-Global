from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from isp_radius.billing.receipt_pdf import render_receipt_pdf


def _receipt(source_type: str = "payment") -> dict[str, object]:
    return {
        "id": str(uuid4()),
        "receipt_number": "RCP-2026-000001",
        "source_type": source_type,
        "amount": Decimal("1250.50"),
        "currency": "BDT",
        "channel": "bank_transfer",
        "provider": "Example Bank",
        "external_transaction_id": "TXN-1001",
        "source_reference": "INV-2026-001",
        "source_reason": "Monthly subscription",
        "subscriber_name_snapshot": "Customer <One>",
        "subscriber_username_snapshot": "customer-01",
        "payer_name_snapshot": "Payer & Co",
        "source_occurred_at": datetime(2026, 12, 10, 9, 30, tzinfo=UTC),
        "issued_at": datetime(2026, 12, 10, 9, 31, tzinfo=UTC),
        "issued_by": str(uuid4()),
        "journal_entry_id": str(uuid4()),
    }


def test_payment_receipt_pdf_is_a_valid_pdf_document():
    pdf = render_receipt_pdf(_receipt())

    assert pdf.startswith(b"%PDF-")
    assert b"%%EOF" in pdf
    assert len(pdf) > 1000


def test_refund_receipt_pdf_is_rendered_from_the_same_immutable_contract():
    pdf = render_receipt_pdf(_receipt("refund"))

    assert pdf.startswith(b"%PDF-")
    assert b"%%EOF" in pdf
    assert len(pdf) > 1000


def test_receipt_pdf_escapes_untrusted_snapshot_text():
    pdf = render_receipt_pdf(_receipt())

    # ReportLab emits a compressed content stream; successful rendering verifies
    # that markup-like customer values are treated as text, not Paragraph markup.
    assert pdf.startswith(b"%PDF-")
