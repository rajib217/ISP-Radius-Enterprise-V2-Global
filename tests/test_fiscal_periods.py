from decimal import Decimal

from isp_radius.finance.periods import _trial_balance_totals


def test_trial_balance_totals_are_balanced_independently_per_currency():
    rows = [
        {
            "currency": "BDT",
            "debit_total": Decimal("100.0000"),
            "credit_total": Decimal("0.0000"),
            "debit_balance": Decimal("100.0000"),
            "credit_balance": Decimal("0.0000"),
        },
        {
            "currency": "BDT",
            "debit_total": Decimal("0.0000"),
            "credit_total": Decimal("100.0000"),
            "debit_balance": Decimal("0.0000"),
            "credit_balance": Decimal("100.0000"),
        },
        {
            "currency": "USD",
            "debit_total": Decimal("50.0000"),
            "credit_total": Decimal("0.0000"),
            "debit_balance": Decimal("50.0000"),
            "credit_balance": Decimal("0.0000"),
        },
        {
            "currency": "USD",
            "debit_total": Decimal("0.0000"),
            "credit_total": Decimal("50.0000"),
            "debit_balance": Decimal("0.0000"),
            "credit_balance": Decimal("50.0000"),
        },
    ]

    totals = _trial_balance_totals(rows)

    assert totals["BDT"]["debit_balance"] == Decimal("100.0000")
    assert totals["BDT"]["credit_balance"] == Decimal("100.0000")
    assert totals["BDT"]["balanced"] is True
    assert totals["USD"]["balanced"] is True
