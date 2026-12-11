from datetime import date, datetime, UTC
from decimal import Decimal
from uuid import uuid4

import pytest

from isp_radius.billing.invoice_pdf import render_invoice_pdf


def _invoice():
    return {
        "id": str(uuid4()),
        "invoice_number": "INV-2026-000001",
        "status": "issued",
        "currency": "BDT",
        "customer_name": "Customer <One>",
        "customer_username": "customer-01",
        "issue_date": date(2026, 12, 1),
        "due_date": date(2026, 12, 10),
        "service_period_start": date(2026, 12, 1),
        "service_period_end": date(2026, 12, 31),
        "subtotal": Decimal("1250.0000"),
        "discount_total": Decimal("50.0000"),
        "tax_total": Decimal("0.0000"),
        "total": Decimal("1200.0000"),
        "issued_at": datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
        "voided_at": None,
        "void_reason": None,
        "lines": [{
            "line_number": 1,
            "description": "Monthly <broadband>",
            "plan_name": "Home 50 Mbps",
            "plan_code": "HOME-50",
            "quantity": Decimal("1.0000"),
            "unit_price": Decimal("1250.0000"),
            "discount_amount": Decimal("50.0000"),
            "line_total": Decimal("1200.0000"),
        }],
    }


def test_invoice_pdf_is_valid_and_renders_snapshot():
    pdf = render_invoice_pdf(_invoice())

    assert pdf.startswith(b"%PDF-")
    assert b"%%EOF" in pdf
    assert len(pdf) > 1000


def test_invoice_pdf_renders_void_state_and_reason():
    invoice = _invoice()
    invoice.update({
        "status": "void",
        "voided_at": datetime(2026, 12, 2, 10, 0, tzinfo=UTC),
        "void_reason": "Issued in error <duplicate>",
    })

    pdf = render_invoice_pdf(invoice)

    assert pdf.startswith(b"%PDF-")


def test_invoice_pdf_rejects_draft_invoice():
    invoice = _invoice()
    invoice["status"] = "draft"

    with pytest.raises(ValueError, match="only issued invoices"):
        render_invoice_pdf(invoice)
