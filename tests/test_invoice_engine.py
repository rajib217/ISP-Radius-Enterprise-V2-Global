from datetime import date
from decimal import Decimal

import pytest

from isp_radius.billing.invoices import InvoiceLineInput, _request_digest


def test_invoice_line_amounts_use_four_decimal_half_up_rounding():
    line = InvoiceLineInput(
        description="Monthly broadband",
        quantity=Decimal("1.0000"),
        unit_price=Decimal("100.12345"),
        discount_amount=Decimal("0.1234"),
        tax_rate=Decimal("0"),
    )
    assert line.amounts() == (
        Decimal("100.1235"),
        Decimal("0.1234"),
        Decimal("0.0000"),
        Decimal("100.0001"),
    )


def test_invoice_line_rejects_discount_above_gross():
    line = InvoiceLineInput(
        description="Monthly broadband",
        quantity=Decimal("1"),
        unit_price=Decimal("100"),
        discount_amount=Decimal("100.0001"),
    )
    with pytest.raises(ValueError, match="discount cannot exceed"):
        line.amounts()


@pytest.mark.parametrize(
    "value",
    [1.25, float("nan"), Decimal("NaN"), Decimal("Infinity")],
)
def test_invoice_money_rejects_non_decimal_or_non_finite_values(value):
    with pytest.raises(ValueError):
        InvoiceLineInput(
            description="Manual charge",
            quantity=Decimal("1"),
            unit_price=value,
        )


def test_invoice_tax_rate_is_bounded():
    with pytest.raises(ValueError, match="between zero and one"):
        InvoiceLineInput(
            description="Taxable charge",
            quantity=Decimal("1"),
            unit_price=Decimal("10"),
            tax_rate=Decimal("1.0001"),
        )



def test_plan_line_digest_ignores_client_supplied_unit_price():
    plan_id = "00000000-0000-4000-8000-000000000001"
    common = {
        "subscriber_id": "00000000-0000-4000-8000-000000000002",
        "created_by": "00000000-0000-4000-8000-000000000003",
        "due_date": date(2026, 12, 20),
        "service_period_start": None,
        "service_period_end": None,
    }
    first = InvoiceLineInput(
        description="Monthly service",
        quantity=Decimal("1"),
        unit_price=Decimal("0"),
        service_plan_id=plan_id,
    )
    second = InvoiceLineInput(
        description="Monthly service",
        quantity=Decimal("1"),
        unit_price=Decimal("999999"),
        service_plan_id=plan_id,
    )
    assert _request_digest(**common, lines=(first,)) == _request_digest(
        **common, lines=(second,)
    )


def test_invoice_quantity_must_remain_positive_after_rounding():
    line = InvoiceLineInput(
        description="Tiny quantity",
        quantity=Decimal("0.00001"),
        unit_price=Decimal("1"),
    )
    with pytest.raises(ValueError, match="remain positive"):
        line.amounts()
