from datetime import date
from decimal import Decimal

import pytest

from isp_radius.billing.reports import _cash_flow_activity, _date_range, _pagination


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
