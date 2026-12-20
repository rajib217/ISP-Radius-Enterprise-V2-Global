from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from isp_radius.billing.bkash import (
    BkashCheckout,
    BkashCredentials,
    BkashError,
    BkashToken,
    BkashTokenizedCheckoutClient,
)
from isp_radius.billing.payment_gateway_lifecycle import GatewayPaymentIntent


class FakeResponse:
    status = 200

    def __init__(self, body: dict[str, object]) -> None:
        self.body = json.dumps(body).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self, size: int = -1) -> bytes:
        return self.body[:size]


class FakeOpener:
    def __init__(self, responses: list[dict[str, object]]) -> None:
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout: float):
        self.requests.append((request, timeout))
        return FakeResponse(self.responses.pop(0))


def credentials() -> BkashCredentials:
    return BkashCredentials(
        app_key="sandbox-app-key",
        app_secret="sandbox-app-secret",
        username="sandbox-user",
        password="sandbox-password",
        environment="sandbox",
    )


def token() -> BkashToken:
    now = datetime.now(UTC)
    return BkashToken(
        id_token="access-token-value-0123456789",
        refresh_token="refresh-token-value-0123456789",
        expires_at=now + timedelta(hours=1),
        refresh_expires_at=now + timedelta(days=28),
    )


def intent(**overrides) -> GatewayPaymentIntent:
    values = {
        "intent_id": "intent-001",
        "tenant_id": "tenant-001",
        "provider": "bkash",
        "account_key": "bkash-bd",
        "order_reference": "INV-2026-0001",
        "amount": Decimal("125.50"),
        "currency": "BDT",
        "expires_at": datetime.now(UTC) + timedelta(hours=1),
        "environment": "sandbox",
    }
    values.update(overrides)
    return GatewayPaymentIntent(**values)


def test_grant_token_uses_documented_server_credentials_and_returns_expiry():
    opener = FakeOpener([{
        "statusCode": "0000",
        "statusMessage": "Successful",
        "id_token": "access-token-value-0123456789",
        "refresh_token": "refresh-token-value-0123456789",
        "expires_in": "3600",
    }])
    client = BkashTokenizedCheckoutClient(credentials(), opener_factory=lambda: opener)
    now = datetime(2026, 12, 20, 6, 0, tzinfo=UTC)

    result = client.grant_token(now=now)

    request, timeout = opener.requests[0]
    assert request.full_url.endswith("/checkout/token/grant")
    assert request.get_header("Username") == "sandbox-user"
    assert request.get_header("Password") == "sandbox-password"
    assert json.loads(request.data) == {
        "app_key": "sandbox-app-key",
        "app_secret": "sandbox-app-secret",
    }
    assert timeout == 20
    assert result.expires_at == now + timedelta(hours=1)
    assert result.refresh_expires_at == now + timedelta(days=28)


def test_refresh_token_uses_refresh_token_and_app_credentials():
    opener = FakeOpener([{
        "statusCode": "0000",
        "id_token": "new-access-token-value-0123456789",
        "refresh_token": "new-refresh-token-value-0123456789",
        "expires_in": 1800,
    }])
    client = BkashTokenizedCheckoutClient(credentials(), opener_factory=lambda: opener)

    result = client.refresh_token("old-refresh-token-value-0123456789")

    request, _ = opener.requests[0]
    assert request.full_url.endswith("/tokenized/checkout/token/refresh")
    assert json.loads(request.data)["refresh_token"] == "old-refresh-token-value-0123456789"
    assert result.expires_at > datetime.now(UTC)


def test_create_payment_uses_server_owned_bdt_facts_and_validates_provider_url():
    opener = FakeOpener([{
        "statusCode": "0000",
        "transactionStatus": "Initiated",
        "intent": "sale",
        "paymentID": "TR0001VK1565072365492",
        "bkashURL": "https://merchantdemo.sandbox.bka.sh/checkout?paymentId=TR0001VK1565072365492",
        "amount": "125.50",
        "currency": "BDT",
        "merchantInvoiceNumber": "INV-2026-0001",
    }])
    client = BkashTokenizedCheckoutClient(credentials(), opener_factory=lambda: opener)

    checkout = client.create_payment(
        token=token(),
        intent=intent(),
        callback_url="https://radius.example.com/payments/bkash/callback/bkash-bd",
    )

    request, _ = opener.requests[0]
    payload = json.loads(request.data)
    assert request.full_url.endswith("/tokenized/checkout/create")
    assert request.get_header("Authorization") == token().id_token
    assert request.get_header("X-app-key") == "sandbox-app-key"
    assert payload == {
        "mode": "0011",
        "payerReference": "INV-2026-0001",
        "callbackURL": "https://radius.example.com/payments/bkash/callback/bkash-bd",
        "amount": "125.50",
        "currency": "BDT",
        "intent": "sale",
        "merchantInvoiceNumber": "INV-2026-0001",
    }
    assert checkout == BkashCheckout(
        "TR0001VK1565072365492",
        "https://merchantdemo.sandbox.bka.sh/checkout?paymentId=TR0001VK1565072365492",
        "Initiated",
    )


def test_create_payment_rejects_wrong_provider_currency_and_callback():
    client = BkashTokenizedCheckoutClient(credentials(), opener_factory=lambda: FakeOpener([]))
    with pytest.raises(BkashError, match="requires a bKash"):
        client.create_payment(
            token=token(),
            intent=intent(provider="stripe"),
            callback_url="https://radius.example.com/callback",
        )
    with pytest.raises(BkashError, match="BDT only"):
        client.create_payment(
            token=token(),
            intent=intent(currency="USD"),
            callback_url="https://radius.example.com/callback",
        )
    with pytest.raises(BkashError, match="HTTPS URL"):
        client.create_payment(
            token=token(),
            intent=intent(),
            callback_url="http://radius.example.com/callback",
        )


def test_create_payment_rejects_untrusted_redirect_host():
    opener = FakeOpener([{
        "statusCode": "0000",
        "transactionStatus": "Initiated",
        "intent": "sale",
        "paymentID": "TR0001VK1565072365492",
        "bkashURL": "https://attacker.example/collect",
        "amount": "125.50",
        "currency": "BDT",
        "merchantInvoiceNumber": "INV-2026-0001",
    }])
    client = BkashTokenizedCheckoutClient(credentials(), opener_factory=lambda: opener)

    with pytest.raises(BkashError, match="approved provider host"):
        client.create_payment(
            token=token(),
            intent=intent(),
            callback_url="https://radius.example.com/callback",
        )


def test_reconcile_completed_query_response_returns_canonical_event():
    client = BkashTokenizedCheckoutClient(credentials(), opener_factory=lambda: FakeOpener([]))
    verified = client.reconcile_completed_payment(
        payment_id="TR0001VK1565072365492",
        intent=intent(),
        provider_status={
            "paymentID": "TR0001VK1565072365492",
            "transactionStatus": "Completed",
            "currency": "BDT",
            "amount": "125.50",
            "intent": "sale",
            "merchantInvoice": "INV-2026-0001",
            "trxID": "8J7A9B2C3D",
            "userVerificationStatus": "Complete",
            "paymentExecuteTime": "2026-12-20T12:00:00 GMT+0600",
        },
    )

    assert verified.status == "confirmed"
    assert verified.amount == Decimal("125.50")
    assert verified.currency == "BDT"
    assert verified.order_reference == "INV-2026-0001"
    assert len(verified.event_id) <= 128
    assert len(verified.payload_digest) == 64


@pytest.mark.parametrize(
    "changes",
    [
        {"paymentID": "TROTHER123"},
        {"transactionStatus": "Initiated"},
        {"currency": "USD"},
        {"amount": "125.51"},
        {"merchantInvoice": "OTHER-ORDER"},
        {"intent": "authorization"},
        {"userVerificationStatus": "Incomplete"},
    ],
)
def test_reconcile_rejects_mismatched_or_incomplete_provider_facts(changes):
    status = {
        "paymentID": "TR0001VK1565072365492",
        "transactionStatus": "Completed",
        "currency": "BDT",
        "amount": "125.50",
        "intent": "sale",
        "merchantInvoice": "INV-2026-0001",
        "trxID": "8J7A9B2C3D",
        "userVerificationStatus": "Complete",
        "paymentExecuteTime": "2026-12-20T12:00:00 GMT+0600",
    }
    status.update(changes)
    client = BkashTokenizedCheckoutClient(credentials(), opener_factory=lambda: FakeOpener([]))

    with pytest.raises(BkashError):
        client.reconcile_completed_payment(
            payment_id="TR0001VK1565072365492",
            provider_status=status,
            intent=intent(),
        )


def test_provider_response_duplicate_json_keys_are_rejected():
    from isp_radius.billing.bkash import _json_object

    with pytest.raises(BkashError, match="invalid JSON"):
        _json_object(b'{"statusCode":"0000","statusCode":"0001"}')



def test_grant_token_accepts_numeric_refresh_token_from_documented_response():
    opener = FakeOpener([{
        "statusCode": "0000",
        "id_token": "access-token-value-0123456789",
        "refresh_token": 12345678901234567890123456789012,
        "expires_in": "3600",
    }])
    client = BkashTokenizedCheckoutClient(credentials(), opener_factory=lambda: opener)
    result = client.grant_token()
    assert result.refresh_token == "12345678901234567890123456789012"



def test_si_aggregator_merchant_association_tlv_is_validated_and_sent_server_side():
    from isp_radius.billing.bkash import _validate_merchant_association_info

    association = "MI05MID54RF09123456One"
    assert _validate_merchant_association_info(association) == association
    with pytest.raises(ValueError, match="exactly one"):
        _validate_merchant_association_info("MI01AMW01B")
    with pytest.raises(ValueError, match="tag or length"):
        _validate_merchant_association_info("XX01A")
    with pytest.raises(ValueError, match="truncated"):
        _validate_merchant_association_info("MI05ABC")

    opener = FakeOpener([{
        "statusCode": "0000",
        "transactionStatus": "Initiated",
        "intent": "sale",
        "paymentID": "TR0001VK1565072365492",
        "bkashURL": "https://merchantdemo.sandbox.bka.sh/checkout?paymentId=TR0001VK1565072365492",
        "amount": "125.50",
        "currency": "BDT",
        "merchantInvoiceNumber": "INV-2026-0001",
    }])
    si_credentials = BkashCredentials(
        app_key="sandbox-app-key",
        app_secret="sandbox-app-secret",
        username="sandbox-user",
        password="sandbox-password",
        environment="sandbox",
        merchant_association_info=association,
    )
    client = BkashTokenizedCheckoutClient(si_credentials, opener_factory=lambda: opener)
    client.create_payment(
        token=token(),
        intent=intent(),
        callback_url="https://radius.example.com/payments/bkash/callback/bkash-bd",
    )
    assert json.loads(opener.requests[0][0].data)["merchantAssociationInfo"] == association



def test_create_payment_rejects_nonstandard_redirect_port():
    opener = FakeOpener([{
        "statusCode": "0000",
        "transactionStatus": "Initiated",
        "intent": "sale",
        "paymentID": "TR0001VK1565072365492",
        "bkashURL": "https://merchantdemo.sandbox.bka.sh:8443/checkout?paymentId=TR0001VK1565072365492",
        "amount": "125.50",
        "currency": "BDT",
        "merchantInvoiceNumber": "INV-2026-0001",
    }])
    client = BkashTokenizedCheckoutClient(credentials(), opener_factory=lambda: opener)
    with pytest.raises(BkashError, match="approved provider host"):
        client.create_payment(
            token=token(),
            intent=intent(),
            callback_url="https://radius.example.com/callback",
        )
