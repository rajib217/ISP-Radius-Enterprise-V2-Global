import pytest

from isp_radius.billing.accounting_configuration import (
    _account_code,
    _account_name,
    _currency,
)


def test_account_code_is_normalized():
    assert _account_code(" 1100-ar ") == "1100-AR"


@pytest.mark.parametrize("value", ["A", "has space", "BAD/SEGMENT", "", None])
def test_account_code_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        _account_code(value)


def test_account_name_is_trimmed():
    assert _account_name("  Operating Expense  ") == "Operating Expense"


@pytest.mark.parametrize("value", ["", "x", " " * 3, None])
def test_account_name_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        _account_name(value)


@pytest.mark.parametrize("value", ["bdt", "US", "BDT ", "123", None])
def test_currency_requires_three_uppercase_letters(value):
    with pytest.raises(ValueError):
        _currency(value)


def test_currency_accepts_iso_style_code():
    assert _currency("BDT") == "BDT"
