import pytest

from isp_radius.billing.receipts import _receipt_snapshot


def test_receipt_snapshot_falls_back_to_username_for_blank_name():
    assert _receipt_snapshot(
        subscriber_name=" ",
        subscriber_username="customer-01",
        payer_name=None,
    ) == ("customer-01", "customer-01", None)


def test_receipt_snapshot_preserves_subscriber_and_payer_names():
    assert _receipt_snapshot(
        subscriber_name="Customer One",
        subscriber_username="customer-01",
        payer_name="Payer One",
    ) == ("Customer One", "customer-01", "Payer One")


def test_receipt_snapshot_rejects_overlong_payer_name():
    with pytest.raises(ValueError, match="payer name"):
        _receipt_snapshot(
            subscriber_name="Customer One",
            subscriber_username="customer-01",
            payer_name="P" * 161,
        )
