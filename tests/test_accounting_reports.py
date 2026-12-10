from datetime import date
from decimal import Decimal

import pytest

from isp_radius.billing.reports import (
    _ar_aging_bucket,
    _cash_flow_activity,
    _date_range,
    _pagination,
    _journal_filters,
)


def test_accounting_report_date_range_requires_ordered_dates():
    _date_range(date(2026, 1, 1), date(2026, 1, 31))
    with pytest.raises(ValueError, match="date_from"):
        _date_range(date(2026, 2, 1), date(2026, 1, 31))


@pytest.mark.parametrize("limit,offset", [(0, 0), (501, 0), (1, -1), (1, 1_000_001)])
def test_accounting_report_pagination_is_bounded(limit, offset):
    with pytest.raises(ValueError):
        _pagination(limit, offset)


def test_accounting_report_pagination_accepts_supported_bounds():
    _pagination(1, 0)
    _pagination(500, 1_000_000)


def test_cash_flow_activity_reconciles_classified_and_unclassified_movements():
    flows = _cash_flow_activity(
        Decimal("35.0000"),
        Decimal("-20.0000"),
        Decimal("30.0000"),
        Decimal("-40.0000"),
    )

    assert flows == {
        "operating_cash_flow": Decimal("20.0000"),
        "investing_cash_flow": Decimal("-30.0000"),
        "financing_cash_flow": Decimal("40.0000"),
        "unclassified_cash_flow": Decimal("5.0000"),
    }
    assert sum(flows.values()) == Decimal("35.0000")



@pytest.mark.parametrize(
    ("due_date", "expected_days", "expected_bucket"),
    [
        (date(2026, 12, 31), 0, "current"),
        (date(2026, 12, 30), 1, "days_1_30"),
        (date(2026, 12, 1), 30, "days_1_30"),
        (date(2026, 11, 30), 31, "days_31_60"),
        (date(2026, 11, 1), 60, "days_31_60"),
        (date(2026, 10, 31), 61, "days_61_90"),
        (date(2026, 10, 2), 90, "days_61_90"),
        (date(2026, 10, 1), 91, "days_91_plus"),
    ],
)
def test_ar_aging_bucket_boundaries(due_date, expected_days, expected_bucket):
    assert _ar_aging_bucket(date(2026, 12, 31), due_date) == (
        expected_days,
        expected_bucket,
    )



def test_journal_report_filters_accept_supported_values():
    _journal_filters(
        date_from=date(2026, 1, 1),
        date_to=date(2026, 12, 31),
        status="posted",
        currency="BDT",
        reference="INV-",
    )


@pytest.mark.parametrize(
    ("filters", "message"),
    [
        (
            {"date_from": date(2026, 1, 1), "date_to": None},
            "provided together",
        ),
        (
            {"date_from": date(2026, 2, 1), "date_to": date(2026, 1, 1)},
            "date_from",
        ),
        ({"status": "draft"}, "status"),
        ({"currency": "bdt"}, "currency"),
        ({"currency": "BD"}, "currency"),
        ({"reference": "   "}, "reference"),
        ({"reference": "x" * 97}, "reference"),
    ],
)
def test_journal_report_rejects_invalid_filters(filters, message):
    values = {
        "date_from": None,
        "date_to": None,
        "status": None,
        "currency": None,
        "reference": None,
    }
    values.update(filters)
    with pytest.raises(ValueError, match=message):
        _journal_filters(**values)
