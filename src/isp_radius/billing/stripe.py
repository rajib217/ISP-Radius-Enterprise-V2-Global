"""Strict Stripe Checkout and webhook reconciliation client.

This module never writes payments or ledger entries. It creates provider sessions,
authenticates the exact raw webhook bytes, and retrieves Stripe-side objects before
returning a canonical VerifiedGatewayEvent to the existing payment processor.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.client import HTTPResponse
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from isp_radius.billing.gateways import VerifiedGatewayEvent
from isp_radius.billing.payment_gateway_lifecycle import (
    GatewayCheckoutSession,
    GatewayPaymentIntent,
)

_API_BASE = "https://api.stripe.com/v1"
_MAX_RESPONSE_BYTES = 131_072
_MAX_WEBHOOK_BYTES = 65_536
_CURRENCY_EXPONENTS = {"BIF": 0, "CLP": 0, "DJF": 0, "GNF": 0, "JPY": 0, "KMF": 0,
                       "KRW": 0, "MGA": 0, "PYG": 0, "RWF": 0, "UGX": 0, "VND": 0,
                       "VUV": 0, "XAF": 0, "XOF": 0, "XPF": 0, "BHD": 3, "JOD": 3,
                       "KWD": 3, "OMR": 3, "TND": 3}


class StripeError(ValueError):
    """Stripe request, signature, or reconciliation failed closed."""


class StripeUnavailable(StripeError):
    """Stripe could not be reached or returned an unusable response."""


@dataclass(frozen=True, slots=True)
class StripeCredentials:
    secret_key: str
    webhook_signing_secret: str
    environment: str

    def __post_init__(self) -> None:
        if not isinstance(self.secret_key, str) or not re.fullmatch(
            r"(?:sk|rk)_(test|live)_[A-Za-z0-9]{16,}", self.secret_key
        ):
            raise ValueError("Stripe secret key is invalid")
        if (
            not isinstance(self.webhook_signing_secret, str)
            or not self.webhook_signing_secret.startswith("whsec_")
            or not 16 <= len(self.webhook_signing_secret) <= 255
        ):
            raise ValueError("Stripe webhook signing secret is invalid")
        if self.environment not in {"sandbox", "live"}:
            raise ValueError("Stripe environment must be sandbox or live")
        if (self.environment == "sandbox") != (self.secret_key.split("_", 2)[1] == "test"):
            raise ValueError("Stripe key mode does not match gateway environment")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON response key")
        result[key] = value
    return result


def _json_object(raw: bytes, error_type=StripeUnavailable) -> dict[str, object]:
    try:
        value = json.loads(raw, object_pairs_hook=_reject_duplicate_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise error_type("Stripe returned or sent invalid JSON") from None
    if not isinstance(value, dict):
        raise error_type("Stripe returned or sent invalid JSON")
    return value


def _minor_units(amount: Decimal, currency: str) -> int:
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
        raise StripeError("Stripe amount must be a finite positive Decimal")
    exponent = _CURRENCY_EXPONENTS.get(currency, 2)
    scaled = amount * (Decimal(10) ** exponent)
    if scaled != scaled.to_integral_value():
        raise StripeError("Stripe amount has unsupported currency precision")
    value = int(scaled)
    if value > 99_999_999:
        raise StripeError("Stripe amount exceeds the supported limit")
    return value


def _signature_parts(header: str) -> tuple[int, list[str]]:
    if not isinstance(header, str) or len(header) > 4096:
        raise StripeError("Stripe signature header is invalid")
    timestamp = None
    signatures = []
    for part in header.split(","):
        key, separator, value = part.partition("=")
        if not separator or not value:
            raise StripeError("Stripe signature header is malformed")
        if key == "t":
            if timestamp is not None or not value.isascii() or not value.isdigit():
                raise StripeError("Stripe signature timestamp is invalid")
            timestamp = int(value)
        elif key == "v1" and re.fullmatch(r"[0-9a-f]{64}", value):
            signatures.append(value)
    if timestamp is None or not signatures:
        raise StripeError("Stripe signature header is incomplete")
    return timestamp, signatures


def verify_webhook_signature(
    *, raw_body: bytes, signature_header: str, signing_secret: str,
    tolerance_seconds: int = 300, now: int | None = None,
) -> dict[str, object]:
    """Authenticate Stripe's exact raw body and signed timestamp."""
    if not isinstance(raw_body, bytes) or not 1 <= len(raw_body) <= _MAX_WEBHOOK_BYTES:
        raise StripeError("Stripe webhook body is invalid or too large")
    if not 1 <= tolerance_seconds <= 900:
        raise ValueError("Stripe signature tolerance must be between 1 and 900 seconds")
    timestamp, signatures = _signature_parts(signature_header)
    current = int(time.time()) if now is None else now
    if abs(current - timestamp) > tolerance_seconds:
        raise StripeError("Stripe webhook timestamp is outside the allowed tolerance")
    signed_payload = str(timestamp).encode("ascii") + b"." + raw_body
    expected = hmac.new(
        signing_secret.encode("utf-8"), signed_payload, hashlib.sha256
    ).hexdigest()
    if not any(hmac.compare_digest(expected, candidate) for candidate in signatures):
        raise StripeError("Stripe webhook signature verification failed")
    event = _json_object(raw_body, StripeError)
    if not isinstance(event.get("id"), str) or not re.fullmatch(r"evt_[A-Za-z0-9]+", event["id"]):
        raise StripeError("Stripe webhook event ID is invalid")
    if not isinstance(event.get("type"), str) or len(event["type"]) > 128:
        raise StripeError("Stripe webhook event type is invalid")
    if not isinstance(event.get("created"), int) or event["created"] <= 0:
        raise StripeError("Stripe webhook event timestamp is invalid")
    return event


class StripeCheckoutClient:
    """Fixed-host Stripe API client with no redirects and bounded responses."""

    def __init__(
        self, credentials: StripeCredentials, *, timeout_seconds: float = 8.0,
        opener_factory: Callable | None = None,
    ) -> None:
        if not 1 <= timeout_seconds <= 30:
            raise ValueError("Stripe timeout must be between 1 and 30 seconds")
        self.credentials = credentials
        self.timeout_seconds = timeout_seconds
        self._opener = opener_factory() if opener_factory else build_opener(_NoRedirect())

    def _request(self, path: str, *, method: str, fields: dict[str, str] | None = None,
                 idempotency_key: str | None = None) -> dict[str, object]:
        if not path.startswith("/") or ".." in path or path.startswith("//"):
            raise StripeError("Stripe API path is invalid")
        data = urlencode(fields or {}).encode("utf-8") if fields is not None else None
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.credentials.secret_key}",
            "User-Agent": "ISP-Radius-Enterprise/2",
        }
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        request = Request(f"{_API_BASE}{path}", data=data, method=method, headers=headers)
        try:
            response: HTTPResponse = self._opener.open(request, timeout=self.timeout_seconds)
            with response:
                if response.status < 200 or response.status >= 300:
                    raise StripeUnavailable("Stripe returned an unsuccessful HTTP status")
                body = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            raise StripeUnavailable("Stripe returned an unsuccessful HTTP status") from exc
        except (URLError, TimeoutError, ssl.SSLError, OSError) as exc:
            raise StripeUnavailable("Stripe service is unavailable") from exc
        if len(body) > _MAX_RESPONSE_BYTES:
            raise StripeUnavailable("Stripe response exceeded the size limit")
        return _json_object(body)

    def create_checkout(
        self, *, intent: GatewayPaymentIntent, success_url: str, cancel_url: str,
        customer_email: str | None = None,
    ) -> GatewayCheckoutSession:
        if intent.provider != "stripe":
            raise StripeError("Stripe checkout requires a Stripe payment intent")
        if intent.environment != self.credentials.environment:
            raise StripeError("Stripe key mode does not match payment intent environment")
        remaining = intent.expires_at - datetime.now(UTC)
        if remaining < timedelta(minutes=30) or remaining > timedelta(hours=24):
            raise StripeError(
                "Stripe Checkout requires payment intent expiry between 30 minutes and 24 hours"
            )
        for name, value in (("success URL", success_url), ("cancel URL", cancel_url)):
            if not isinstance(value, str) or not value.startswith("https://") or len(value) > 2048:
                raise StripeError(f"Stripe {name} must be an HTTPS URL")
        if customer_email is not None and (
            not isinstance(customer_email, str) or len(customer_email) > 254
            or "@" not in customer_email
        ):
            raise StripeError("Stripe customer email is invalid")
        amount = _minor_units(intent.amount, intent.currency)
        fields = {
            "mode": "payment",
            "expires_at": str(int(intent.expires_at.timestamp())),
            "success_url": success_url,
            "cancel_url": cancel_url,
            "client_reference_id": intent.order_reference,
            "line_items[0][quantity]": "1",
            "line_items[0][price_data][currency]": intent.currency.lower(),
            "line_items[0][price_data][unit_amount]": str(amount),
            "line_items[0][price_data][product_data][name]": "Internet service payment",
            "metadata[intent_id]": intent.intent_id,
            "metadata[tenant_id]": intent.tenant_id,
            "payment_intent_data[metadata][intent_id]": intent.intent_id,
            "payment_intent_data[metadata][tenant_id]": intent.tenant_id,
        }
        if customer_email:
            fields["customer_email"] = customer_email
        result = self._request(
            "/checkout/sessions", method="POST", fields=fields,
            idempotency_key=f"isp-radius-checkout-{intent.intent_id}",
        )
        session_id, redirect_url = result.get("id"), result.get("url")
        parsed_url = urlsplit(redirect_url) if isinstance(redirect_url, str) else None
        if (
            not isinstance(session_id, str)
            or not re.fullmatch(r"cs_(test|live)_[A-Za-z0-9]+", session_id)
            or parsed_url is None
            or parsed_url.scheme != "https"
            or parsed_url.hostname != "checkout.stripe.com"
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.fragment
            or len(redirect_url) > 2048
        ):
            raise StripeError("Stripe did not return a valid Checkout Session")
        if (intent.environment == "sandbox") != session_id.startswith("cs_test_"):
            raise StripeError("Stripe Checkout Session mode does not match the payment intent")
        return GatewayCheckoutSession(provider_session_id=session_id, redirect_url=redirect_url)

    def reconcile_checkout_event(
        self, *, event: dict[str, object], intent: GatewayPaymentIntent,
        raw_body: bytes,
    ) -> VerifiedGatewayEvent | None:
        """Retrieve Checkout Session and PaymentIntent; return only exact paid settlement."""
        if intent.provider != "stripe" or intent.environment != self.credentials.environment:
            raise StripeError("Stripe event does not match the configured payment intent")
        event_type = event.get("type")
        if event_type not in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}:
            return None
        data = event.get("data")
        obj = data.get("object") if isinstance(data, dict) else None
        session_id = obj.get("id") if isinstance(obj, dict) else None
        if not isinstance(session_id, str) or not re.fullmatch(r"cs_(test|live)_[A-Za-z0-9]+", session_id):
            raise StripeError("Stripe Checkout Session ID is invalid")
        if (intent.environment == "sandbox") != session_id.startswith("cs_test_"):
            raise StripeError("Stripe Checkout Session mode mismatch")
        session = self._request(
            f"/checkout/sessions/{session_id}?expand%5B%5D=payment_intent", method="GET",
        )
        metadata = session.get("metadata")
        if (
            session.get("id") != session_id
            or session.get("status") != "complete"
            or session.get("payment_status") != "paid"
            or session.get("client_reference_id") != intent.order_reference
            or not isinstance(metadata, dict)
            or metadata.get("intent_id") != intent.intent_id
            or metadata.get("tenant_id") != intent.tenant_id
        ):
            return None
        amount_total = session.get("amount_total")
        currency = session.get("currency")
        if amount_total != _minor_units(intent.amount, intent.currency) or currency != intent.currency.lower():
            raise StripeError("Stripe Checkout Session amount or currency mismatch")
        if bool(session.get("livemode")) != (intent.environment == "live"):
            raise StripeError("Stripe Checkout Session live mode mismatch")
        payment_intent = session.get("payment_intent")
        payment_intent_id = payment_intent.get("id") if isinstance(payment_intent, dict) else payment_intent
        if not isinstance(payment_intent_id, str) or not re.fullmatch(r"pi_[A-Za-z0-9]+", payment_intent_id):
            raise StripeError("Stripe PaymentIntent ID is invalid")
        confirmed = self._request(f"/payment_intents/{payment_intent_id}", method="GET")
        pi_metadata = confirmed.get("metadata")
        if (
            confirmed.get("id") != payment_intent_id
            or confirmed.get("status") != "succeeded"
            or confirmed.get("amount_received") != _minor_units(intent.amount, intent.currency)
            or confirmed.get("currency") != intent.currency.lower()
            or bool(confirmed.get("livemode")) != (intent.environment == "live")
            or not isinstance(pi_metadata, dict)
            or pi_metadata.get("intent_id") != intent.intent_id
            or pi_metadata.get("tenant_id") != intent.tenant_id
        ):
            return None
        event_id = event.get("id")
        created = event.get("created")
        if not isinstance(event_id, str) or not isinstance(created, int):
            raise StripeError("Stripe event identity is invalid")
        return VerifiedGatewayEvent(
            event_id=event_id,
            order_reference=intent.order_reference,
            external_transaction_id=payment_intent_id,
            status="confirmed",
            amount=intent.amount,
            currency=intent.currency,
            occurred_at=datetime.fromtimestamp(created, tz=UTC),
            payload_digest=hashlib.sha256(raw_body).hexdigest(),
        )


    def reconcile_checkout_session(
        self, *, session_id: str, intent: GatewayPaymentIntent,
    ) -> VerifiedGatewayEvent | None:
        """Query Checkout Session, PaymentIntent and Charge for authoritative settlement."""
        if intent.provider != "stripe" or intent.environment != self.credentials.environment:
            raise StripeError("Stripe session does not match the configured payment intent")
        if not isinstance(session_id, str) or not re.fullmatch(
            r"cs_(test|live)_[A-Za-z0-9]+", session_id,
        ):
            raise StripeError("Stripe Checkout Session ID is invalid")
        if (intent.environment == "sandbox") != session_id.startswith("cs_test_"):
            raise StripeError("Stripe Checkout Session mode mismatch")

        session = self._request(
            f"/checkout/sessions/{session_id}?expand%5B%5D=payment_intent",
            method="GET",
        )
        metadata = session.get("metadata")
        if session.get("status") != "complete" or session.get("payment_status") != "paid":
            return None
        if (
            session.get("id") != session_id
            or session.get("client_reference_id") != intent.order_reference
            or not isinstance(metadata, dict)
            or metadata.get("intent_id") != intent.intent_id
            or metadata.get("tenant_id") != intent.tenant_id
        ):
            raise StripeError("Stripe Checkout Session identity or tenant binding mismatch")
        expected_amount = _minor_units(intent.amount, intent.currency)
        if (
            session.get("amount_total") != expected_amount
            or session.get("currency") != intent.currency.lower()
        ):
            raise StripeError("Stripe Checkout Session amount or currency mismatch")
        if bool(session.get("livemode")) != (intent.environment == "live"):
            raise StripeError("Stripe Checkout Session live mode mismatch")

        payment_intent = session.get("payment_intent")
        payment_intent_id = (
            payment_intent.get("id") if isinstance(payment_intent, dict) else payment_intent
        )
        if not isinstance(payment_intent_id, str) or not re.fullmatch(
            r"pi_[A-Za-z0-9]+", payment_intent_id,
        ):
            raise StripeError("Stripe PaymentIntent ID is invalid")
        confirmed = self._request(f"/payment_intents/{payment_intent_id}", method="GET")
        pi_metadata = confirmed.get("metadata")
        if confirmed.get("status") != "succeeded":
            return None
        if (
            confirmed.get("id") != payment_intent_id
            or not isinstance(pi_metadata, dict)
            or pi_metadata.get("intent_id") != intent.intent_id
            or pi_metadata.get("tenant_id") != intent.tenant_id
        ):
            raise StripeError("Stripe PaymentIntent identity or tenant binding mismatch")
        if (
            confirmed.get("amount_received") != expected_amount
            or confirmed.get("currency") != intent.currency.lower()
        ):
            raise StripeError("Stripe PaymentIntent amount or currency mismatch")
        if bool(confirmed.get("livemode")) != (intent.environment == "live"):
            raise StripeError("Stripe PaymentIntent live mode mismatch")

        latest_charge = confirmed.get("latest_charge")
        charge_id = latest_charge.get("id") if isinstance(latest_charge, dict) else latest_charge
        if not isinstance(charge_id, str) or not re.fullmatch(r"ch_[A-Za-z0-9]+", charge_id):
            return None
        charge = self._request(f"/charges/{charge_id}", method="GET")
        if charge.get("paid") is not True or charge.get("status") != "succeeded":
            return None
        if (
            charge.get("id") != charge_id
            or charge.get("payment_intent") != payment_intent_id
        ):
            raise StripeError("Stripe Charge identity does not match the PaymentIntent")
        if (
            charge.get("amount") != expected_amount
            or charge.get("currency") != intent.currency.lower()
        ):
            raise StripeError("Stripe Charge amount or currency mismatch")
        if bool(charge.get("livemode")) != (intent.environment == "live"):
            raise StripeError("Stripe Charge live mode mismatch")
        created = charge.get("created")
        if not isinstance(created, int) or created <= 0:
            raise StripeError("Stripe Charge creation timestamp is invalid")

        normalized = {
            "session_id": session_id,
            "payment_intent_id": payment_intent_id,
            "charge_id": charge_id,
            "tenant_id": intent.tenant_id,
            "intent_id": intent.intent_id,
            "order_reference": intent.order_reference,
            "amount": expected_amount,
            "currency": intent.currency.lower(),
            "livemode": intent.environment == "live",
            "charge_created": created,
        }
        digest = hashlib.sha256(
            json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        event_id = "stripe-reconcile:" + hashlib.sha256(
            f"{session_id}:{payment_intent_id}:{charge_id}".encode("utf-8")
        ).hexdigest()
        return VerifiedGatewayEvent(
            event_id=event_id,
            order_reference=intent.order_reference,
            external_transaction_id=payment_intent_id,
            status="confirmed",
            amount=intent.amount,
            currency=intent.currency,
            occurred_at=datetime.fromtimestamp(created, tz=UTC),
            payload_digest=digest,
        )
