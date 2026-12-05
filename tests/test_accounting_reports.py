from datetime import date

import pytest

from isp_radius.billing.reports import _date_range, _pagination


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
