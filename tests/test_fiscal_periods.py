from decimal import Decimal

from isp_radius.finance.periods import _closing_journal_lines, _trial_balance_totals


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


def test_closing_journal_lines_transfer_positive_net_income_to_equity():
    lines, net_income = _closing_journal_lines(
        [
            ("revenue-1", "revenue", Decimal("0.0000"), Decimal("100.0000")),
            ("expense-1", "expense", Decimal("30.0000"), Decimal("0.0000")),
        ],
        retained_earnings_account_id="retained",
    )
    assert lines == [
        ("revenue-1", "debit", Decimal("100.0000")),
        ("expense-1", "credit", Decimal("30.0000")),
        ("retained", "credit", Decimal("70.0000")),
    ]
    assert net_income == Decimal("70.0000")


def test_closing_journal_lines_transfer_net_loss_and_contra_revenue():
    lines, net_income = _closing_journal_lines(
        [
            ("contra-revenue", "revenue", Decimal("5.0000"), Decimal("0.0000")),
            ("expense-1", "expense", Decimal("20.0000"), Decimal("0.0000")),
        ],
        retained_earnings_account_id="retained",
    )
    assert lines == [
        ("contra-revenue", "credit", Decimal("5.0000")),
        ("expense-1", "credit", Decimal("20.0000")),
        ("retained", "debit", Decimal("25.0000")),
    ]
    assert net_income == Decimal("-25.0000")


def test_closing_journal_lines_zero_accounts_when_net_income_is_zero():
    lines, net_income = _closing_journal_lines(
        [
            ("revenue-1", "revenue", Decimal("0.0000"), Decimal("50.0000")),
            ("expense-1", "expense", Decimal("50.0000"), Decimal("0.0000")),
        ],
        retained_earnings_account_id="retained",
    )
    assert lines == [
        ("revenue-1", "debit", Decimal("50.0000")),
        ("expense-1", "credit", Decimal("50.0000")),
    ]
    assert net_income == Decimal("0.0000")
