from decimal import Decimal

import pytest

from isp_radius.billing.credit_notes import _money


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal(1), Decimal("1.0000")),
        (Decimal("12.34565"), Decimal("12.3457")),
        (Decimal("12.34564"), Decimal("12.3456")),
    ],
)
def test_credit_note_amount_uses_decimal_four_place_rounding(value, expected):
    assert _money(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        1.25,
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal(-1),
        Decimal(0),
        Decimal("0.00001"),
        Decimal(1000000000000000),
    ],
)
def test_credit_note_amount_rejects_invalid_or_out_of_range_values(value):
    with pytest.raises(ValueError):
        _money(value)
