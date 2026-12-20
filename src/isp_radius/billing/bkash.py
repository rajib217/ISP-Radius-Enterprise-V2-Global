"""Strict bKash Tokenized Checkout v1.2.0-beta API client.

The browser callback is only a reconciliation trigger. This client never writes
payments or ledger entries; callers must query bKash and reconcile immutable intent
facts before producing a VerifiedGatewayEvent.
"""
from __future__ import annotations

import hashlib
import json
import re
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from http.client import HTTPResponse
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from isp_radius.billing.gateways import VerifiedGatewayEvent
from isp_radius.billing.payment_gateway_lifecycle import GatewayPaymentIntent

_SANDBOX_BASE = "https://tokenized.sandbox.bka.sh/v1.2.0-beta"
_LIVE_BASE = "https://tokenized.pay.bka.sh/v1.2.0-beta"
_MAX_RESPONSE_BYTES = 131_072
_MAX_TOKEN_BYTES = 4096
_PAYMENT_ID = re.compile(r"^[A-Za-z0-9_-]{6,128}$")
_TRANSACTION_ID = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
_INVOICE_REFERENCE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
_SANDBOX_CHECKOUT_HOSTS = {"merchantdemo.sandbox.bka.sh", "payment.sandbox.bka.sh"}
_LIVE_CHECKOUT_HOSTS = {"payment.bkash.com", "payment.pay.bka.sh", "payment.bka.sh"}


def _validate_merchant_association_info(value: str) -> str:
    """Validate the SI/Aggregator MI/MW/RF TLV value without rewriting it."""
    if not isinstance(value, str) or not 5 <= len(value) <= 512:
        raise ValueError("bKash merchant association TLV is invalid")
    offset = 0
    tags: dict[str, str] = {}
    while offset < len(value):
        if offset + 4 > len(value):
            raise ValueError("bKash merchant association TLV is truncated")
        tag = value[offset:offset + 2]
        length_text = value[offset + 2:offset + 4]
        if tag not in {"MI", "MW", "RF"} or not length_text.isdigit():
            raise ValueError("bKash merchant association TLV tag or length is invalid")
        length = int(length_text)
        start = offset + 4
        end = start + length
        if length < 1 or tag in tags:
            raise ValueError("bKash merchant association TLV value is invalid")
        if end > len(value):
            raise ValueError("bKash merchant association TLV value is truncated")
        tag_value = value[start:end]
        if not tag_value.isascii() or not tag_value.isprintable():
            raise ValueError("bKash merchant association TLV value must be printable ASCII")
        tags[tag] = tag_value
        offset = end
    if ("MI" in tags) == ("MW" in tags):
        raise ValueError("bKash merchant association TLV requires exactly one of MI or MW")
    return value


class BkashError(ValueError):
    """A bKash request, response or reconciliation failed closed."""


class BkashUnavailable(BkashError):
    """bKash could not be reached or returned an unusable response."""


class BkashRejected(BkashError):
    """bKash explicitly rejected an API operation without creating payment state."""


@dataclass(frozen=True, slots=True)
class BkashCredentials:
    app_key: str
    app_secret: str
    username: str
    password: str
    environment: str
    api_profile: str = "tokenized-v1.2.0-beta"
    merchant_association_info: str | None = None

    def __post_init__(self) -> None:
        for field, value, maximum in (
            ("app key", self.app_key, 255),
            ("app secret", self.app_secret, 1024),
            ("username", self.username, 255),
            ("password", self.password, 1024),
        ):
            if not isinstance(value, str) or not 1 <= len(value) <= maximum or value != value.strip():
                raise ValueError(f"bKash {field} is invalid")
        if any(character.isspace() for character in self.app_key):
            raise ValueError("bKash app key contains invalid header whitespace")
        if any(
            ord(character) < 0x20 or ord(character) == 0x7F
            for character in self.username + self.password
        ):
            raise ValueError("bKash username or password contains an invalid header character")
        if self.environment not in {"sandbox", "live"}:
            raise ValueError("bKash environment must be sandbox or live")
        if self.api_profile != "tokenized-v1.2.0-beta":
            raise ValueError("Unsupported bKash API profile")
        if self.merchant_association_info is not None:
            _validate_merchant_association_info(self.merchant_association_info)


@dataclass(frozen=True, slots=True)
class BkashToken:
    id_token: str
    refresh_token: str
    expires_at: datetime
    refresh_expires_at: datetime

    def __post_init__(self) -> None:
        if (
            not isinstance(self.id_token, str) or not 16 <= len(self.id_token) <= _MAX_TOKEN_BYTES
            or self.id_token != self.id_token.strip()
            or any(character.isspace() for character in self.id_token)
        ):
            raise ValueError("bKash access token is invalid")
        if (
            not isinstance(self.refresh_token, str)
            or not 16 <= len(self.refresh_token) <= _MAX_TOKEN_BYTES
            or self.refresh_token != self.refresh_token.strip()
            or any(character.isspace() for character in self.refresh_token)
        ):
            raise ValueError("bKash refresh token is invalid")
        for field, value in (("access", self.expires_at), ("refresh", self.refresh_expires_at)):
            if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"bKash {field} token expiry must be timezone-aware")
        if self.refresh_expires_at <= self.expires_at:
            raise ValueError("bKash refresh token expiry must follow access token expiry")


@dataclass(frozen=True, slots=True)
class BkashCheckout:
    payment_id: str
    checkout_url: str
    transaction_status: str


def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON response key")
        result[key] = value
    return result


def _json_object(raw: bytes) -> dict[str, object]:
    try:
        value = json.loads(raw, object_pairs_hook=_reject_duplicate_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise BkashUnavailable("bKash returned invalid JSON") from None
    if not isinstance(value, dict):
        raise BkashUnavailable("bKash returned an invalid response")
    return value


def _amount(value: object) -> Decimal:
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        raise BkashError("bKash amount is invalid")
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise BkashError("bKash amount is invalid") from None
    if not amount.is_finite() or amount <= 0:
        raise BkashError("bKash amount must be positive BDT with at most two decimals")
    try:
        if amount.quantize(Decimal("0.01")) != amount:
            raise BkashError("bKash amount must be positive BDT with at most two decimals")
    except InvalidOperation:
        raise BkashError("bKash amount must be positive BDT with at most two decimals") from None
    return amount


def _provider_amount(value: object) -> Decimal:
    try:
        return _amount(value)
    except BkashError:
        raise BkashError("bKash provider amount is invalid") from None


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise BkashError("bKash transaction timestamp is invalid")
    candidate = value.strip()
    for fmt in (
        "%Y-%m-%dT%H:%M:%S GMT%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S%z",
    ):
        try:
            parsed = datetime.strptime(candidate, fmt)
            return parsed.astimezone(UTC)
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        raise BkashError("bKash transaction timestamp has an unsupported format") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise BkashError("bKash transaction timestamp must include a timezone")
    return parsed.astimezone(UTC)


def _require_success(payload: dict[str, object], operation: str) -> None:
    if payload.get("statusCode") != "0000":
        raise BkashRejected(f"bKash {operation} was rejected")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class BkashTokenizedCheckoutClient:
    """Fixed-host bKash client with bounded HTTPS requests and no redirects."""

    def __init__(
        self,
        credentials: BkashCredentials,
        *,
        timeout_seconds: float = 20.0,
        opener_factory: Callable | None = None,
    ) -> None:
        if not 1 <= timeout_seconds <= 30:
            raise ValueError("bKash timeout must be between 1 and 30 seconds")
        self.credentials = credentials
        self.timeout_seconds = timeout_seconds
        self._base_url = _SANDBOX_BASE if credentials.environment == "sandbox" else _LIVE_BASE
        if opener_factory is not None:
            self._opener = opener_factory()
        else:
            tls_context = ssl.create_default_context()
            tls_context.minimum_version = ssl.TLSVersion.TLSv1_2
            self._opener = build_opener(_NoRedirect(), HTTPSHandler(context=tls_context))

    def _request(
        self,
        path: str,
        *,
        body: dict[str, str],
        headers: dict[str, str] | None = None,
    ) -> dict[str, object]:
        if not path.startswith("/") or ".." in path or path.startswith("//"):
            raise BkashError("bKash API path is invalid")
        data = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
        request = Request(
            f"{self._base_url}{path}",
            data=data,
            method="POST",
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "ISP-Radius-Enterprise/2",
                **(headers or {}),
            },
        )
        try:
            response: HTTPResponse = self._opener.open(request, timeout=self.timeout_seconds)
            with response:
                if response.status < 200 or response.status >= 300:
                    raise BkashUnavailable("bKash returned an unsuccessful HTTP status")
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            raise BkashUnavailable("bKash returned an unsuccessful HTTP status") from exc
        except (URLError, TimeoutError, ssl.SSLError, OSError) as exc:
            raise BkashUnavailable("bKash service is unavailable") from exc
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise BkashUnavailable("bKash response exceeded the size limit")
        return _json_object(raw)

    def grant_token(self, *, now: datetime | None = None) -> BkashToken:
        """Obtain a short-lived access token; callers must use encrypted shared caching."""
        current = now or datetime.now(UTC)
        payload = self._request(
            "/checkout/token/grant",
            body={"app_key": self.credentials.app_key, "app_secret": self.credentials.app_secret},
            headers={"username": self.credentials.username, "password": self.credentials.password},
        )
        _require_success(payload, "token grant")
        return self._parse_token(payload, current=current)

    def refresh_token(self, refresh_token: str, *, now: datetime | None = None) -> BkashToken:
        if (
            not isinstance(refresh_token, str)
            or not 16 <= len(refresh_token) <= _MAX_TOKEN_BYTES
            or refresh_token != refresh_token.strip()
            or any(character.isspace() for character in refresh_token)
        ):
            raise BkashError("bKash refresh token is invalid")
        current = now or datetime.now(UTC)
        payload = self._request(
            "/tokenized/checkout/token/refresh",
            body={
                "app_key": self.credentials.app_key,
                "app_secret": self.credentials.app_secret,
                "refresh_token": refresh_token,
            },
            headers={"username": self.credentials.username, "password": self.credentials.password},
        )
        _require_success(payload, "token refresh")
        return self._parse_token(payload, current=current)

    @staticmethod
    def _parse_token(payload: dict[str, object], *, current: datetime) -> BkashToken:
        access = payload.get("id_token")
        refresh = payload.get("refresh_token")
        expires = payload.get("expires_in", 3600)
        try:
            lifetime = int(expires)
        except (TypeError, ValueError):
            raise BkashError("bKash token lifetime is invalid") from None
        if not 60 <= lifetime <= 86_400:
            raise BkashError("bKash token lifetime is outside the supported range")
        if (
            not isinstance(access, str)
            or not isinstance(refresh, (str, int))
            or isinstance(refresh, bool)
        ):
            raise BkashError("bKash token response is incomplete")
        return BkashToken(
            id_token=access,
            refresh_token=str(refresh),
            expires_at=current + timedelta(seconds=lifetime),
            refresh_expires_at=current + timedelta(days=28),
        )

    def create_payment(
        self,
        *,
        token: BkashToken,
        intent: GatewayPaymentIntent,
        callback_url: str,
    ) -> BkashCheckout:
        if intent.provider != "bkash":
            raise BkashError("bKash checkout requires a bKash payment intent")
        if intent.environment != self.credentials.environment:
            raise BkashError("bKash key mode does not match payment intent environment")
        if intent.currency != "BDT":
            raise BkashError("bKash Tokenized Checkout supports BDT only")
        amount = _amount(intent.amount)
        if not _INVOICE_REFERENCE.fullmatch(intent.order_reference):
            raise BkashError("bKash order reference must be 1-32 safe invoice characters")
        parsed = urlsplit(callback_url) if isinstance(callback_url, str) else None
        if (
            parsed is None or parsed.scheme != "https" or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or len(callback_url) > 255
            or any(ord(character) <= 0x20 or ord(character) == 0x7F for character in callback_url)
        ):
            raise BkashError("bKash callback URL must be a platform-owned HTTPS URL")
        create_body = {
            "mode": "0011",
            "payerReference": intent.order_reference,
            "callbackURL": callback_url,
            "amount": format(amount, ".2f"),
            "currency": "BDT",
            "intent": "sale",
            "merchantInvoiceNumber": intent.order_reference,
        }
        if self.credentials.merchant_association_info is not None:
            create_body["merchantAssociationInfo"] = self.credentials.merchant_association_info
        payload = self._request(
            "/tokenized/checkout/create",
            body=create_body,
            headers={"Authorization": token.id_token, "X-App-Key": self.credentials.app_key},
        )
        _require_success(payload, "Create Payment")
        payment_id = payload.get("paymentID")
        checkout_url = payload.get("bkashURL")
        if not isinstance(payment_id, str) or not _PAYMENT_ID.fullmatch(payment_id):
            raise BkashError("bKash payment ID is invalid")
        if payload.get("transactionStatus") != "Initiated" or payload.get("intent") != "sale":
            raise BkashError("bKash Create Payment did not return an initiated sale payment")
        if _provider_amount(payload.get("amount")) != amount or payload.get("currency") != "BDT":
            raise BkashError("bKash Create Payment facts do not match the payment intent")
        invoice = payload.get("merchantInvoiceNumber")
        if invoice != intent.order_reference:
            raise BkashError("bKash Create Payment invoice does not match the payment intent")
        parsed_checkout = urlsplit(checkout_url) if isinstance(checkout_url, str) else None
        try:
            checkout_port = parsed_checkout.port if parsed_checkout is not None else None
        except ValueError:
            raise BkashError("bKash checkout URL contains an invalid port") from None
        allowed_hosts = (
            _SANDBOX_CHECKOUT_HOSTS if self.credentials.environment == "sandbox"
            else _LIVE_CHECKOUT_HOSTS
        )
        if (
            parsed_checkout is None or parsed_checkout.scheme != "https"
            or parsed_checkout.hostname not in allowed_hosts
            or checkout_port not in {None, 443}
            or parsed_checkout.username is not None or parsed_checkout.password is not None
            or parsed_checkout.fragment or len(checkout_url) > 2048
            or any(ord(character) <= 0x20 or ord(character) == 0x7F for character in checkout_url)
        ):
            raise BkashError("bKash checkout URL is not on the approved provider host")
        return BkashCheckout(payment_id, checkout_url, "Initiated")

    def execute_payment(self, *, token: BkashToken, payment_id: str) -> dict[str, object]:
        self._validate_payment_id(payment_id)
        payload = self._request(
            "/tokenized/checkout/execute",
            body={"paymentID": payment_id},
            headers={"Authorization": token.id_token, "X-App-Key": self.credentials.app_key},
        )
        _require_success(payload, "Execute Payment")
        return payload

    def query_payment(self, *, token: BkashToken, payment_id: str) -> dict[str, object]:
        self._validate_payment_id(payment_id)
        payload = self._request(
            "/tokenized/checkout/payment/status",
            body={"paymentID": payment_id},
            headers={"Authorization": token.id_token, "X-App-Key": self.credentials.app_key},
        )
        _require_success(payload, "Query Payment")
        return payload

    @staticmethod
    def _validate_payment_id(payment_id: str) -> None:
        if not isinstance(payment_id, str) or not _PAYMENT_ID.fullmatch(payment_id):
            raise BkashError("bKash payment ID is invalid")

    def reconcile_completed_payment(
        self,
        *,
        payment_id: str,
        provider_status: dict[str, object],
        intent: GatewayPaymentIntent,
    ) -> VerifiedGatewayEvent:
        """Create canonical settlement evidence from an authoritative Query response."""
        self._validate_payment_id(payment_id)
        if intent.provider != "bkash" or intent.currency != "BDT":
            raise BkashError("bKash reconciliation requires a BDT bKash intent")
        if provider_status.get("paymentID") != payment_id:
            raise BkashError("bKash payment ID does not match the stored checkout")
        if provider_status.get("transactionStatus") != "Completed":
            raise BkashError("bKash payment is not completed")
        if provider_status.get("currency") != "BDT":
            raise BkashError("bKash currency does not match the payment intent")
        if _provider_amount(provider_status.get("amount")) != intent.amount:
            raise BkashError("bKash amount does not match the payment intent")
        if provider_status.get("intent") != "sale":
            raise BkashError("bKash payment intent type does not match")
        invoice = provider_status.get("merchantInvoice")
        if invoice is None:
            invoice = provider_status.get("merchantInvoiceNumber")
        if invoice != intent.order_reference:
            raise BkashError("bKash merchant invoice does not match the payment intent")
        transaction_id = provider_status.get("trxID")
        if not isinstance(transaction_id, str) or not _TRANSACTION_ID.fullmatch(transaction_id):
            raise BkashError("bKash transaction ID is invalid")
        if provider_status.get("userVerificationStatus") != "Complete":
            raise BkashError("bKash wallet verification is incomplete")
        occurred = _timestamp(
            provider_status.get("paymentExecuteTime")
            or provider_status.get("completedTime")
        )
        normalized = {
            "payment_id": payment_id,
            "transaction_id": transaction_id,
            "order_reference": intent.order_reference,
            "amount": format(intent.amount, ".2f"),
            "currency": "BDT",
            "occurred_at": occurred.isoformat(),
            "transaction_status": "Completed",
        }
        digest = hashlib.sha256(
            json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return VerifiedGatewayEvent(
            event_id="bkash:" + hashlib.sha256(f"{payment_id}:{transaction_id}".encode()).hexdigest(),
            order_reference=intent.order_reference,
            external_transaction_id=transaction_id,
            status="confirmed",
            amount=intent.amount,
            currency="BDT",
            occurred_at=occurred,
            payload_digest=digest,
        )
