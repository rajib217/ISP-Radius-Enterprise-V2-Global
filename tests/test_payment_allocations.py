from decimal import Decimal

import pytest

from isp_radius.billing.allocations import _amount


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("1"), Decimal("1.0000")),
        (Decimal("1.23445"), Decimal("1.2345")),
        (Decimal("1.23444"), Decimal("1.2344")),
    ],
)
def test_allocation_amount_uses_decimal_four_place_rounding(value, expected):
    assert _amount(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        1.25,
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-1"),
        Decimal("0"),
        Decimal("0.00001"),
        Decimal("1000000000000000"),
    ],
)
def test_allocation_amount_rejects_invalid_or_out_of_range_values(value):
    with pytest.raises(ValueError):
        _amount(value)
