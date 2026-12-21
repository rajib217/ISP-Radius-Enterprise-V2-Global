from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import parse_qs

import pytest

from isp_radius.billing.stripe import (
    StripeCheckoutClient,
    StripeCredentials,
    StripeError,
    _minor_units,
    verify_webhook_signature,
)

SECRET = "whsec_" + "s" * 24
API_KEY = "sk_test_" + "k" * 24


def _intent(**overrides):
    from isp_radius.billing.payment_gateway_lifecycle import GatewayPaymentIntent

    values = {
        "intent_id": "intent-123",
        "tenant_id": "tenant-456",
        "provider": "stripe",
        "account_key": "stripe-bd",
        "order_reference": "order-789",
        "amount": Decimal("125.50"),
        "currency": "BDT",
        "expires_at": datetime.now(UTC) + timedelta(minutes=35),
        "environment": "sandbox",
    }
    values.update(overrides)
    return GatewayPaymentIntent(**values)


def _signed(body: bytes, *, timestamp: int = 1_800_000_000):
    signed = str(timestamp).encode() + b"." + body
    digest = hmac.new(SECRET.encode(), signed, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


class _Response:
    status = 200

    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, limit):
        return self.payload[:limit]


class _Opener:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        return _Response(self.payloads.pop(0))


def _client(opener):
    return StripeCheckoutClient(
        StripeCredentials(API_KEY, SECRET, "sandbox"),
        opener_factory=lambda: opener,
    )


def test_stripe_credentials_bind_key_mode_to_environment():
    StripeCredentials(API_KEY, SECRET, "sandbox")
    StripeCredentials("rk_test_" + "r" * 24, SECRET, "sandbox")
    with pytest.raises(ValueError, match="mode"):
        StripeCredentials(API_KEY, SECRET, "live")
    with pytest.raises(ValueError, match="mode"):
        StripeCredentials("rk_live_" + "r" * 24, SECRET, "sandbox")
    with pytest.raises(ValueError, match="secret key"):
        StripeCredentials("sk_live_short", SECRET, "live")


def test_stripe_signature_verifies_exact_raw_body_and_signed_timestamp():
    body = b'{"id":"evt_1234567890","type":"checkout.session.completed","created":1800000000}'
    event = verify_webhook_signature(
        raw_body=body, signature_header=_signed(body), signing_secret=SECRET,
        now=1_800_000_000,
    )
    assert event["id"] == "evt_1234567890"


@pytest.mark.parametrize("mutation", ["body", "signature", "stale", "duplicate_key"])
def test_stripe_webhook_rejects_tampering_stale_and_ambiguous_payloads(mutation):
    body = b'{"id":"evt_1234567890","type":"checkout.session.completed","created":1800000000}'
    signature = _signed(body)
    now = 1_800_000_000
    if mutation == "body":
        body = body.replace(b"completed", b"async_payment_succeeded")
    elif mutation == "signature":
        signature = signature[:-1] + ("0" if signature[-1] != "0" else "1")
    elif mutation == "stale":
        now += 1000
    else:
        body = b'{"id":"evt_1234567890","id":"evt_abcdefghij","type":"checkout.session.completed","created":1800000000}'
        signature = _signed(body)
    with pytest.raises(StripeError):
        verify_webhook_signature(
            raw_body=body, signature_header=signature, signing_secret=SECRET, now=now,
        )


def test_stripe_webhook_accepts_any_valid_v1_signature_from_rotation_header():
    body = b'{"id":"evt_1234567890","type":"checkout.session.completed","created":1800000000}'
    signature = _signed(body).split("=", 1)[1]
    header = f"t=1800000000,v1={'0' * 64},v1={signature}"
    result = verify_webhook_signature(
        raw_body=body, signature_header=header, signing_secret=SECRET, now=1_800_000_000,
    )
    assert result["type"] == "checkout.session.completed"


def test_minor_units_respect_zero_two_and_three_decimal_currencies():
    assert _minor_units(Decimal("125.50"), "BDT") == 12550
    assert _minor_units(Decimal(125), "JPY") == 125
    assert _minor_units(Decimal("1.234"), "KWD") == 1234
    with pytest.raises(StripeError, match="precision"):
        _minor_units(Decimal("1.001"), "BDT")


def test_checkout_uses_server_owned_amount_and_stable_idempotency_key():
    opener = _Opener([{
        "id": "cs_test_1234567890",
        "url": "https://checkout.stripe.com/c/pay/cs_test_1234567890",
    }])
    intent = _intent()
    result = _client(opener).create_checkout(
        intent=intent,
        success_url="https://isp.example/payments/success?session_id={CHECKOUT_SESSION_ID}",
        cancel_url="https://isp.example/payments/cancel",
    )
    request, timeout = opener.requests[0]
    fields = parse_qs(request.data.decode())
    assert result.provider_session_id == "cs_test_1234567890"
    assert fields["line_items[0][price_data][unit_amount]"] == ["12550"]
    assert fields["metadata[intent_id]"] == ["intent-123"]
    assert fields["expires_at"] == [str(int(intent.expires_at.timestamp()))]
    assert fields["client_reference_id"] == ["order-789"]
    assert request.get_header("Idempotency-key") == "isp-radius-checkout-intent-123"
    assert timeout == 8.0


def test_checkout_rejects_payment_intent_expiry_outside_stripe_window():
    opener = _Opener([])
    client = _client(opener)
    for expiry in (
        datetime.now(UTC) + timedelta(minutes=10),
        datetime.now(UTC) + timedelta(hours=25),
    ):
        with pytest.raises(StripeError, match="between 30 minutes and 24 hours"):
            client.create_checkout(
                intent=_intent(expires_at=expiry),
                success_url="https://isp.example/success",
                cancel_url="https://isp.example/cancel",
            )
    assert opener.requests == []


def test_checkout_rejects_untrusted_stripe_redirect_host():
    opener = _Opener([{
        "id": "cs_test_1234567890",
        "url": "https://checkout.stripe.com.evil.example/c/pay/session",
    }])
    with pytest.raises(StripeError, match="valid Checkout Session"):
        _client(opener).create_checkout(
            intent=_intent(),
            success_url="https://isp.example/success",
            cancel_url="https://isp.example/cancel",
        )


def test_checkout_rejects_http_redirect_urls_and_mode_mismatch():
    opener = _Opener([])
    client = _client(opener)
    with pytest.raises(StripeError, match="HTTPS"):
        client.create_checkout(
            intent=_intent(),
            success_url="http://isp.example/success",
            cancel_url="https://isp.example/cancel",
        )
    with pytest.raises(StripeError, match="environment"):
        client.create_checkout(
            intent=_intent(environment="live"),
            success_url="https://isp.example/success",
            cancel_url="https://isp.example/cancel",
        )
    assert opener.requests == []


def test_reconciliation_retrieves_session_and_payment_intent_before_confirmation():
    event_body = json.dumps({
        "id": "evt_1234567890",
        "type": "checkout.session.completed",
        "created": 1_800_000_000,
        "data": {"object": {"id": "cs_test_1234567890"}},
    }, separators=(",", ":")).encode()
    session = {
        "id": "cs_test_1234567890",
        "status": "complete",
        "payment_status": "paid",
        "client_reference_id": "order-789",
        "metadata": {"intent_id": "intent-123", "tenant_id": "tenant-456"},
        "amount_total": 12550,
        "currency": "bdt",
        "livemode": False,
        "payment_intent": {"id": "pi_1234567890"},
    }
    payment_intent = {
        "id": "pi_1234567890",
        "status": "succeeded",
        "amount_received": 12550,
        "currency": "bdt",
        "livemode": False,
        "metadata": {"intent_id": "intent-123", "tenant_id": "tenant-456"},
    }
    opener = _Opener([session, payment_intent])
    client = _client(opener)
    event = verify_webhook_signature(
        raw_body=event_body, signature_header=_signed(event_body),
        signing_secret=SECRET, now=1_800_000_000,
    )
    result = client.reconcile_checkout_event(
        event=event, intent=_intent(), raw_body=event_body,
    )
    assert result is not None
    assert result.status == "confirmed"
    assert result.external_transaction_id == "pi_1234567890"
    assert result.amount == Decimal("125.50")
    assert len(opener.requests) == 2
    assert opener.requests[0][0].full_url.endswith(
        "/checkout/sessions/cs_test_1234567890?expand%5B%5D=payment_intent"
    )
    assert opener.requests[1][0].full_url.endswith("/payment_intents/pi_1234567890")


def test_reconciliation_never_confirms_amount_or_tenant_mismatch():
    event = {
        "id": "evt_1234567890",
        "type": "checkout.session.completed",
        "created": 1_800_000_000,
        "data": {"object": {"id": "cs_test_1234567890"}},
    }
    session = {
        "id": "cs_test_1234567890",
        "status": "complete",
        "payment_status": "paid",
        "client_reference_id": "order-789",
        "metadata": {"intent_id": "intent-123", "tenant_id": "wrong-tenant"},
        "amount_total": 12550,
        "currency": "bdt",
        "livemode": False,
    }
    opener = _Opener([session])
    result = _client(opener).reconcile_checkout_event(
        event=event, intent=_intent(), raw_body=b"{}",
    )
    assert result is None
    assert len(opener.requests) == 1


def test_unrelated_stripe_events_do_not_create_verified_payment_events():
    opener = _Opener([])
    result = _client(opener).reconcile_checkout_event(
        event={"id": "evt_1234567890", "type": "customer.updated"},
        intent=_intent(), raw_body=b"{}",
    )
    assert result is None
    assert opener.requests == []


def test_reconcile_checkout_session_queries_session_payment_intent_and_charge():
    charge_created = 1_800_000_100
    session = {
        "id": "cs_test_1234567890",
        "status": "complete",
        "payment_status": "paid",
        "client_reference_id": "order-789",
        "metadata": {"intent_id": "intent-123", "tenant_id": "tenant-456"},
        "amount_total": 12550,
        "currency": "bdt",
        "livemode": False,
        "payment_intent": "pi_1234567890",
    }
    payment_intent = {
        "id": "pi_1234567890",
        "status": "succeeded",
        "amount_received": 12550,
        "currency": "bdt",
        "livemode": False,
        "metadata": {"intent_id": "intent-123", "tenant_id": "tenant-456"},
        "latest_charge": "ch_1234567890",
    }
    charge = {
        "id": "ch_1234567890",
        "payment_intent": "pi_1234567890",
        "paid": True,
        "status": "succeeded",
        "amount": 12550,
        "currency": "bdt",
        "livemode": False,
        "created": charge_created,
    }
    opener = _Opener([session, payment_intent, charge])
    client = _client(opener)

    event = client.reconcile_checkout_session(
        session_id="cs_test_1234567890",
        intent=_intent(),
    )

    assert event is not None
    assert event.status == "confirmed"
    assert event.order_reference == "order-789"
    assert event.external_transaction_id == "pi_1234567890"
    assert event.occurred_at == datetime.fromtimestamp(charge_created, tz=UTC)
    assert event.event_id.startswith("stripe-reconcile:")
    assert len(event.payload_digest) == 64
    assert [request.full_url for request, _timeout in opener.requests] == [
        "https://api.stripe.com/v1/checkout/sessions/cs_test_1234567890?expand%5B%5D=payment_intent",
        "https://api.stripe.com/v1/payment_intents/pi_1234567890",
        "https://api.stripe.com/v1/charges/ch_1234567890",
    ]


def test_reconcile_checkout_session_rejects_charge_mismatch():
    session = {
        "id": "cs_test_1234567890",
        "status": "complete",
        "payment_status": "paid",
        "client_reference_id": "order-789",
        "metadata": {"intent_id": "intent-123", "tenant_id": "tenant-456"},
        "amount_total": 12550,
        "currency": "bdt",
        "livemode": False,
        "payment_intent": "pi_1234567890",
    }
    payment_intent = {
        "id": "pi_1234567890",
        "status": "succeeded",
        "amount_received": 12550,
        "currency": "bdt",
        "livemode": False,
        "metadata": {"intent_id": "intent-123", "tenant_id": "tenant-456"},
        "latest_charge": "ch_1234567890",
    }
    charge = {
        "id": "ch_1234567890",
        "payment_intent": "pi_1234567890",
        "paid": True,
        "status": "succeeded",
        "amount": 12549,
        "currency": "bdt",
        "livemode": False,
        "created": 1_800_000_100,
    }
    client = _client(_Opener([session, payment_intent, charge]))
    with pytest.raises(StripeError, match="Charge"):
        client.reconcile_checkout_session(
            session_id="cs_test_1234567890",
            intent=_intent(),
        )
