from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import pytest

from isp_radius.billing.sslcommerz import (
    SSLCommerzCredentials,
    SSLCommerzError,
    SSLCommerzV4Client,
    parse_ipn_form,
    parse_transaction_timestamp,
    validation_payload_digest,
)


class _Response(BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class _Opener:
    def __init__(self, body):
        self.body = body
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        return _Response(self.body)


def _credentials(**overrides):
    values = {
        "store_id": "test-store",
        "store_passwd": "test-password",
        "environment": "sandbox",
    }
    values.update(overrides)
    return SSLCommerzCredentials(**values)


def test_credentials_require_bounded_store_values_and_known_environment():
    with pytest.raises(ValueError, match="store ID"):
        _credentials(store_id="")
    with pytest.raises(ValueError, match="store password"):
        _credentials(store_passwd="x" * 31)
    with pytest.raises(ValueError, match="environment"):
        _credentials(environment="https://attacker.example")


def test_ipn_form_parser_rejects_duplicate_fields_and_oversized_body():
    assert parse_ipn_form(b"status=VALID&val_id=val-1") == {
        "status": "VALID",
        "val_id": "val-1",
    }
    with pytest.raises(SSLCommerzError, match="duplicate"):
        parse_ipn_form(b"val_id=one&val_id=two")
    with pytest.raises(SSLCommerzError, match="malformed"):
        parse_ipn_form(b"not-a-pair")
    with pytest.raises(SSLCommerzError, match="too large"):
        parse_ipn_form(b"x" * 32_769)


def test_checkout_uses_fixed_sandbox_host_and_server_supplied_urls():
    opener = _Opener(
        b'{"status":"SUCCESS","sessionkey":"session-1",'
        b'"GatewayPageURL":"https://sandbox.sslcommerz.com/gwprocess/v4/example"}'
    )
    client = SSLCommerzV4Client(_credentials(), opener_factory=lambda: opener)
    checkout = client.create_checkout(
        transaction_id="ISPORDER1001",
        amount=__import__("decimal").Decimal("125.00"),
        currency="BDT",
        success_url="https://billing.example.test/payments/success",
        fail_url="https://billing.example.test/payments/fail",
        cancel_url="https://billing.example.test/payments/cancel",
        ipn_url="https://billing.example.test/webhooks/payments/sslcommerz/account-01",
        customer_name="গ্রাহক",
        customer_email="customer@example.test",
        customer_phone="+8801700000000",
    )
    assert checkout.session_key == "session-1"
    assert urlsplit(opener.requests[0][0].full_url).netloc == "sandbox.sslcommerz.com"
    assert opener.requests[0][1] == 8.0
    fields = parse_qs(opener.requests[0][0].data.decode("utf-8"))
    assert fields["tran_id"] == ["ISPORDER1001"]
    assert fields["total_amount"] == ["125.00"]
    assert fields["cus_name"] == ["গ্রাহক"]


def test_checkout_rejects_out_of_range_amount_and_untrusted_redirect_host():
    opener = _Opener(
        b'{"status":"SUCCESS","sessionkey":"session-1",'
        b'"GatewayPageURL":"https://attacker.example/steal"}'
    )
    client = SSLCommerzV4Client(_credentials(), opener_factory=lambda: opener)
    args = {
        "transaction_id": "ISPORDER1001",
        "amount": __import__("decimal").Decimal("125.00"),
        "currency": "BDT",
        "success_url": "https://billing.example.test/success",
        "fail_url": "https://billing.example.test/fail",
        "cancel_url": "https://billing.example.test/cancel",
        "ipn_url": "https://billing.example.test/ipn",
        "customer_name": "Customer",
        "customer_email": "customer@example.test",
        "customer_phone": "+8801700000000",
    }
    with pytest.raises(SSLCommerzError, match="configured merchant environment"):
        client.create_checkout(**args)
    with pytest.raises(SSLCommerzError, match="limits"):
        client.create_checkout(**{**args, "amount": __import__("decimal").Decimal("9.99")})


def test_validation_api_must_confirm_exact_ipn_validation_id_and_transaction():
    opener = _Opener(
        b'{"status":"VALID","val_id":"val-123","tran_id":"ISPORDER1001",'
        b'"bank_tran_id":"BANK-123","amount":"125.00","currency":"BDT",'
        b'"risk_level":"0","tran_date":"2026-12-18 10:30:00"}'
    )
    client = SSLCommerzV4Client(_credentials(), opener_factory=lambda: opener)
    validated = client.validate_notification(
        notification={"val_id": "val-123", "tran_id": "ISPORDER1001"}
    )
    assert validated.transaction_id == "ISPORDER1001"
    assert validated.bank_transaction_id == "BANK-123"
    assert validated.amount.as_tuple().exponent == -2
    assert validated.risk_level == 0
    request_url = opener.requests[0][0].full_url
    assert request_url.startswith(
        "https://sandbox.sslcommerz.com/validator/api/validationserverAPI.php?"
    )
    assert "store_passwd=test-password" in request_url


def test_risk_level_one_is_exposed_for_manual_hold_not_hidden_as_safe():
    opener = _Response(
        b'{"status":"VALID","val_id":"val-risk","tran_id":"ISPORDER1001",'
        b'"bank_tran_id":"BANK-RISK","amount":"125.00","currency":"BDT",'
        b'"risk_level":1,"tran_date":"2026-12-18 10:30:00"}'
    )
    client = SSLCommerzV4Client(
        _credentials(), opener_factory=lambda: type("Factory", (), {
            "open": lambda self, request, timeout: opener
        })()
    )
    result = client.validate_notification(
        notification={"val_id": "val-risk", "tran_id": "ISPORDER1001"}
    )
    assert result.status == "VALID"
    assert result.risk_level == 1


@pytest.mark.parametrize(
    "body",
    [
        b'{"status":"VALID","status":"FAILED"}',
        b'[]',
        b'{"status":"VALID"',
    ],
)
def test_validation_rejects_ambiguous_or_malformed_provider_json(body):
    client = SSLCommerzV4Client(
        _credentials(), opener_factory=lambda: _Opener(body)
    )
    with pytest.raises(SSLCommerzError, match="JSON"):
        client.validate_notification(notification={"val_id": "val-1"})


def test_validation_rejects_mismatched_ipn_transaction_and_currency():
    body = (
        b'{"status":"VALID","val_id":"val-1","tran_id":"ISPORDER1001",'
        b'"bank_tran_id":"BANK-1","amount":"125.00","currency":"USD",'
        b'"risk_level":0,"tran_date":"2026-12-18 10:30:00"}'
    )
    client = SSLCommerzV4Client(_credentials(), opener_factory=lambda: _Opener(body))
    with pytest.raises(SSLCommerzError, match="transaction ID mismatch"):
        client.validate_notification(
            notification={"val_id": "val-1", "tran_id": "OTHERORDER"}
        )
    with pytest.raises(SSLCommerzError, match="currency"):
        client.validate_notification(
            notification={"val_id": "val-1", "tran_id": "ISPORDER1001"}
        )



def test_provider_local_transaction_timestamp_is_interpreted_as_dhaka_time():
    from datetime import UTC, datetime

    assert parse_transaction_timestamp("2026-12-18 10:30:00") == datetime(
        2026, 12, 18, 4, 30, tzinfo=UTC,
    )
    assert parse_transaction_timestamp("2026-12-18T10:30:00+06:00") == datetime(
        2026, 12, 18, 4, 30, tzinfo=UTC,
    )
    with pytest.raises(SSLCommerzError, match="unsupported format"):
        parse_transaction_timestamp("2026-12-18T10:30:00")


def test_validation_digest_is_deterministic_and_covers_normalized_facts():
    from datetime import UTC, datetime
    from decimal import Decimal

    from isp_radius.billing.sslcommerz import SSLCommerzValidation

    validation = SSLCommerzValidation(
        validation_id="val-123",
        transaction_id="ISPORDER1001",
        bank_transaction_id="BANK-123",
        status="VALID",
        amount=Decimal("125.00"),
        currency="BDT",
        risk_level=1,
        transaction_at="2026-12-18 10:30:00",
    )
    occurred_at = datetime(2026, 12, 18, 4, 30, tzinfo=UTC)
    digest = validation_payload_digest(validation, occurred_at=occurred_at)
    assert digest == validation_payload_digest(validation, occurred_at=occurred_at)
    assert len(digest) == 64



def test_checkout_accepts_four_decimal_storage_when_value_is_exactly_two_decimals():
    opener = _Opener(
        b'{"status":"SUCCESS","sessionkey":"session-1",'
        b'"GatewayPageURL":"https://sandbox.sslcommerz.com/gwprocess/v4/example"}'
    )
    client = SSLCommerzV4Client(_credentials(), opener_factory=lambda: opener)
    args = {
        "transaction_id": "ISPORDER1001",
        "amount": __import__("decimal").Decimal("125.0000"),
        "currency": "BDT",
        "success_url": "https://billing.example.test/success",
        "fail_url": "https://billing.example.test/fail",
        "cancel_url": "https://billing.example.test/cancel",
        "ipn_url": "https://billing.example.test/ipn",
        "customer_name": "Customer",
        "customer_email": "customer@example.test",
        "customer_phone": "+8801700000000",
    }
    checkout = client.create_checkout(**args)
    assert checkout.session_key == "session-1"
    with pytest.raises(SSLCommerzError, match="limits"):
        client.create_checkout(**{**args, "amount": __import__("decimal").Decimal("125.001")})



@pytest.mark.parametrize(
    ("environment", "gateway_url", "accepted"),
    [
        ("sandbox", "https://sandbox.sslcommerz.com/gwprocess/v4/session", True),
        ("live", "https://securepay.sslcommerz.com/gwprocess/v4/session", True),
        ("sandbox", "https://securepay.sslcommerz.com/gwprocess/v4/session", False),
        ("live", "https://sandbox.sslcommerz.com/gwprocess/v4/session", False),
        ("sandbox", "https://sandbox.sslcommerz.com:8443/gwprocess/v4/session", False),
        ("live", "https://securepay.sslcommerz.com:8443/gwprocess/v4/session", False),
    ],
)
def test_checkout_redirect_is_pinned_to_environment_and_standard_https_port(
    environment, gateway_url, accepted,
):
    opener = _Opener(
        (
            '{"status":"SUCCESS","sessionkey":"session-1",'
            f'"GatewayPageURL":"{gateway_url}"' + "}"
        ).encode()
    )
    client = SSLCommerzV4Client(
        _credentials(environment=environment),
        opener_factory=lambda: opener,
    )
    args = {
        "transaction_id": "ISPORDER1001",
        "amount": __import__("decimal").Decimal("125.00"),
        "currency": "BDT",
        "success_url": "https://billing.example.test/success",
        "fail_url": "https://billing.example.test/fail",
        "cancel_url": "https://billing.example.test/cancel",
        "ipn_url": "https://billing.example.test/ipn",
        "customer_name": "Customer",
        "customer_email": "customer@example.test",
        "customer_phone": "+8801700000000",
    }
    if accepted:
        assert client.create_checkout(**args).gateway_page_url == gateway_url
    else:
        with pytest.raises(SSLCommerzError, match="configured merchant environment"):
            client.create_checkout(**args)
