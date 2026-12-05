from datetime import date
from decimal import Decimal

import pytest

from isp_radius.billing.reconciliation import _parse_csv


HEADER = (
    "transaction_date,direction,amount,currency,reference,"
    "external_transaction_id,description\n"
)


def test_statement_csv_parser_normalizes_rows_and_totals():
    raw = (
        HEADER
        + "2026-12-05,credit,100.2500,BDT,REF-1,,Payment received\n"
        + "2026-12-06,debit,25.0000,BDT,,EXT-2,Refund paid\n"
    ).encode()
    lines, currency, start, end, credits, debits = _parse_csv(raw)

    assert len(lines) == 2
    assert currency == "BDT"
    assert start == date(2026, 12, 5)
    assert end == date(2026, 12, 6)
    assert credits == Decimal("100.2500")
    assert debits == Decimal("25.0000")
    assert lines[0]["direction"] == "credit"
    assert lines[1]["external_transaction_id"] == "EXT-2"


@pytest.mark.parametrize(
    "row",
    [
        "2026-12-05,credit,0,BDT,REF-1,,Zero amount\n",
        "2026-12-05,credit,1.00001,BDT,REF-1,,Too many decimals\n",
        "2026-12-05,transfer,1.0000,BDT,REF-1,,Invalid direction\n",
        "2026-12-05,credit,1.0000,bdt,REF-1,,Invalid currency\n",
        "2026-12-05,credit,1.0000,BDT,,,Missing reference\n",
        "not-a-date,credit,1.0000,BDT,REF-1,,Invalid date\n",
    ],
)
def test_statement_csv_parser_rejects_invalid_rows(row):
    with pytest.raises(ValueError):
        _parse_csv((HEADER + row).encode())


def test_statement_csv_parser_rejects_header_order_or_encoding_errors():
    with pytest.raises(ValueError, match="headers"):
        _parse_csv(b"amount,currency\n1.00,BDT\n")
    with pytest.raises(ValueError, match="UTF-8"):
        _parse_csv(HEADER.encode() + b"\xff")


def test_statement_csv_parser_rejects_duplicate_external_transaction_ids():
    raw = (
        HEADER
        + "2026-12-05,credit,1.0000,BDT,REF-1,EXT-DUP,First\n"
        + "2026-12-05,credit,2.0000,BDT,REF-2,EXT-DUP,Duplicate\n"
    ).encode()
    with pytest.raises(ValueError, match="duplicates an external transaction ID"):
        _parse_csv(raw)
