"""Strict server-side HTTP client for the SSLCommerz v4 hosted checkout API.

This module deliberately does not mark payments as settled. A caller must reconcile
the validation response against a server-owned payment intent before ledger posting.
"""
from __future__ import annotations

import hashlib
import json
import re
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from http.client import HTTPResponse
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    Request,
    build_opener,
)
from zoneinfo import ZoneInfo

_SANDBOX = "https://sandbox.sslcommerz.com"
_LIVE = "https://securepay.sslcommerz.com"
_MAX_RESPONSE_BYTES = 131_072
_MAX_AMOUNT = Decimal("500000.00")
_MIN_AMOUNT = Decimal("10.00")


class SSLCommerzError(ValueError):
    """A provider request or response failed closed validation."""


class SSLCommerzUnavailable(SSLCommerzError):
    """The provider could not be reached or returned an unusable response."""


@dataclass(frozen=True, slots=True)
class SSLCommerzCredentials:
    store_id: str
    store_passwd: str
    environment: str

    def __post_init__(self) -> None:
        if not isinstance(self.store_id, str) or not 1 <= len(self.store_id) <= 30:
            raise ValueError("SSLCommerz store ID is invalid")
        if (
            not isinstance(self.store_passwd, str)
            or not 1 <= len(self.store_passwd) <= 30
        ):
            raise ValueError("SSLCommerz store password is invalid")
        if self.environment not in {"sandbox", "live"}:
            raise ValueError("SSLCommerz environment must be sandbox or live")


@dataclass(frozen=True, slots=True)
class SSLCommerzCheckout:
    session_key: str
    gateway_page_url: str


@dataclass(frozen=True, slots=True)
class SSLCommerzTransactionQuery:
    transaction_id: str
    status: str
    validation_id: str | None


@dataclass(frozen=True, slots=True)
class SSLCommerzValidation:
    validation_id: str
    transaction_id: str
    bank_transaction_id: str
    status: str
    amount: Decimal
    currency: str
    risk_level: int
    transaction_at: str


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None



def parse_ipn_form(raw_body: bytes) -> dict[str, str]:
    """Parse a bounded SSLCommerz form IPN, rejecting ambiguous fields."""
    if not isinstance(raw_body, bytes):
        raise SSLCommerzError("SSLCommerz IPN body is malformed")
    if len(raw_body) > 32_768:
        raise SSLCommerzError("SSLCommerz IPN body is too large")
    try:
        decoded = raw_body.decode("utf-8", errors="strict")
        pairs = parse_qsl(
            decoded,
            keep_blank_values=True,
            strict_parsing=True,
            encoding="utf-8",
            errors="strict",
            max_num_fields=64,
            separator="&",
        )
    except (UnicodeDecodeError, ValueError):
        raise SSLCommerzError("SSLCommerz IPN body is malformed") from None
    result: dict[str, str] = {}
    for key, value in pairs:
        if not key or key in result:
            raise SSLCommerzError("SSLCommerz IPN contains a duplicate or empty field")
        if len(key) > 64 or len(value) > 4096:
            raise SSLCommerzError("SSLCommerz IPN field exceeds its size limit")
        result[key] = value
    if not result:
        raise SSLCommerzError("SSLCommerz IPN body is malformed")
    return result



def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON response key")
        result[key] = value
    return result


def _safe_https_url(value: object, field: str) -> str:
    if not isinstance(value, str) or len(value) > 255:
        raise SSLCommerzError(f"{field} is invalid")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise SSLCommerzError(f"{field} must be an absolute HTTPS URL")
    return value


def _decimal(value: object, field: str) -> Decimal:
    if not isinstance(value, (str, int)):
        raise SSLCommerzError(f"SSLCommerz {field} is invalid")
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise SSLCommerzError(f"SSLCommerz {field} is invalid") from None
    if not result.is_finite():
        raise SSLCommerzError(f"SSLCommerz {field} is invalid")
    return result


def parse_transaction_timestamp(value: str) -> datetime:
    """Normalize SSLCommerz tran_date to UTC; naive provider dates mean Asia/Dhaka."""
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise SSLCommerzError("SSLCommerz transaction date is invalid")
    candidate = value.strip()
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        parsed = None
    if parsed is not None and parsed.tzinfo is not None and parsed.utcoffset() is not None:
        return parsed.astimezone(UTC)
    try:
        local = datetime.strptime(candidate, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise SSLCommerzError("SSLCommerz transaction date has an unsupported format") from None
    return local.replace(tzinfo=ZoneInfo("Asia/Dhaka")).astimezone(UTC)


def validation_payload_digest(
    validation: SSLCommerzValidation, *, occurred_at: datetime
) -> str:
    """Digest normalized provider validation facts without storing raw IPN data."""
    payload = {
        "validation_id": validation.validation_id,
        "transaction_id": validation.transaction_id,
        "bank_transaction_id": validation.bank_transaction_id,
        "status": validation.status,
        "amount": format(validation.amount, "f"),
        "currency": validation.currency,
        "risk_level": validation.risk_level,
        "transaction_at": validation.transaction_at,
        "occurred_at": occurred_at.astimezone(UTC).isoformat(),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class SSLCommerzV4Client:
    """Fixed-host SSLCommerz client with bounded responses and no redirects."""

    def __init__(
        self,
        credentials: SSLCommerzCredentials,
        *,
        timeout_seconds: float = 8.0,
        opener_factory: Callable | None = None,
    ) -> None:
        if not 1 <= timeout_seconds <= 30:
            raise ValueError("SSLCommerz timeout must be between 1 and 30 seconds")
        self.credentials = credentials
        self.timeout_seconds = timeout_seconds
        self._base_url = _SANDBOX if credentials.environment == "sandbox" else _LIVE
        self._opener = (
            opener_factory()
            if opener_factory is not None
            else build_opener(_NoRedirect())
        )

    def _request(self, url: str, *, method: str, data: bytes | None = None) -> bytes:
        request = Request(
            url,
            data=data,
            method=method,
            headers={
                "Accept": "application/json",
                "User-Agent": "ISP-Radius-Enterprise/2",
                **({"Content-Type": "application/x-www-form-urlencoded"} if data else {}),
            },
        )
        try:
            response: HTTPResponse = self._opener.open(
                request, timeout=self.timeout_seconds
            )
            with response:
                if response.status < 200 or response.status >= 300:
                    raise SSLCommerzUnavailable("SSLCommerz returned an unsuccessful HTTP status")
                body = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            raise SSLCommerzUnavailable("SSLCommerz returned an unsuccessful HTTP status") from exc
        except (URLError, TimeoutError, ssl.SSLError, OSError) as exc:
            raise SSLCommerzUnavailable("SSLCommerz service is unavailable") from exc
        if len(body) > _MAX_RESPONSE_BYTES:
            raise SSLCommerzUnavailable("SSLCommerz response exceeded the size limit")
        return body

    def _json(self, body: bytes) -> dict[str, object]:
        try:
            value = json.loads(body, object_pairs_hook=_reject_duplicate_pairs)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            raise SSLCommerzUnavailable("SSLCommerz returned an invalid JSON response") from None
        if not isinstance(value, dict):
            raise SSLCommerzUnavailable("SSLCommerz returned an invalid JSON response")
        return value

    def create_checkout(
        self,
        *,
        transaction_id: str,
        amount: Decimal,
        currency: str,
        success_url: str,
        fail_url: str,
        cancel_url: str,
        ipn_url: str,
        customer_name: str,
        customer_email: str,
        customer_phone: str,
    ) -> SSLCommerzCheckout:
        if not isinstance(transaction_id, str) or not 1 <= len(transaction_id) <= 30:
            raise SSLCommerzError("SSLCommerz transaction ID must be 1 to 30 characters")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", transaction_id):
            raise SSLCommerzError("SSLCommerz transaction ID contains invalid characters")
        if not isinstance(amount, Decimal) or not amount.is_finite():
            raise SSLCommerzError("SSLCommerz amount must be a finite Decimal")
        if amount < _MIN_AMOUNT or amount > _MAX_AMOUNT or amount != amount.quantize(Decimal("0.01")):
            raise SSLCommerzError("SSLCommerz amount is outside its v4 BDT limits")
        if currency != "BDT":
            raise SSLCommerzError("SSLCommerz v1 integration currently supports BDT only")
        for name, value, maximum in (
            ("customer name", customer_name, 100),
            ("customer email", customer_email, 100),
            ("customer phone", customer_phone, 20),
        ):
            if not isinstance(value, str) or not value.strip() or len(value) > maximum:
                raise SSLCommerzError(f"SSLCommerz {name} is required and bounded")
        fields = {
            "store_id": self.credentials.store_id,
            "store_passwd": self.credentials.store_passwd,
            "total_amount": format(amount, ".2f"),
            "currency": currency,
            "tran_id": transaction_id,
            "product_category": "internet_service",
            "success_url": _safe_https_url(success_url, "success URL"),
            "fail_url": _safe_https_url(fail_url, "failure URL"),
            "cancel_url": _safe_https_url(cancel_url, "cancel URL"),
            "ipn_url": _safe_https_url(ipn_url, "IPN URL"),
            "cus_name": customer_name.strip(),
            "cus_email": customer_email.strip(),
            "cus_phone": customer_phone.strip(),
            "cus_add1": "Bangladesh",
            "cus_city": "Bangladesh",
            "cus_country": "Bangladesh",
            "shipping_method": "NO",
            "num_of_item": "1",
            "product_name": "Internet service payment",
            "product_profile": "non-physical-goods",
        }
        response = self._json(
            self._request(
                f"{self._base_url}/gwprocess/v4/api.php",
                method="POST",
                data=urlencode(fields).encode("utf-8"),
            )
        )
        session_key = response.get("sessionkey")
        gateway_url = response.get("GatewayPageURL")
        if (
            response.get("status") != "SUCCESS"
            or not isinstance(session_key, str)
            or not session_key
            or len(session_key) > 128
        ):
            raise SSLCommerzError("SSLCommerz did not create a checkout session")
        gateway_url = _safe_https_url(gateway_url, "checkout URL")
        parsed = urlsplit(gateway_url)
        try:
            checkout_port = parsed.port
        except ValueError:
            raise SSLCommerzError("SSLCommerz checkout URL port is invalid") from None
        expected_host = (
            "sandbox.sslcommerz.com"
            if self.credentials.environment == "sandbox"
            else "securepay.sslcommerz.com"
        )
        if parsed.hostname != expected_host or checkout_port not in {None, 443}:
            raise SSLCommerzError(
                "SSLCommerz checkout URL does not match the configured merchant environment"
            )
        return SSLCommerzCheckout(session_key, gateway_url)

    def query_transaction(self, *, transaction_id: str) -> list[SSLCommerzTransactionQuery]:
        """Query authoritative transaction state by the server-owned merchant tran_id."""
        if (
            not isinstance(transaction_id, str)
            or not 1 <= len(transaction_id) <= 30
            or not re.fullmatch(r"[A-Za-z0-9_-]+", transaction_id)
        ):
            raise SSLCommerzError("SSLCommerz transaction ID is invalid")
        query = urlencode({
            "tran_id": transaction_id,
            "store_id": self.credentials.store_id,
            "store_passwd": self.credentials.store_passwd,
            "v": "1",
            "format": "json",
        })
        response = self._json(
            self._request(
                f"{self._base_url}/validator/api/merchantTransIDvalidationAPI.php?{query}",
                method="GET",
            )
        )
        if response.get("APIConnect") != "DONE":
            raise SSLCommerzUnavailable("SSLCommerz transaction query was not authenticated")
        count = response.get("no_of_trans_found")
        if isinstance(count, bool) or not isinstance(count, (str, int)):
            raise SSLCommerzUnavailable("SSLCommerz transaction query count is invalid")
        try:
            count_value = int(count)
        except (TypeError, ValueError):
            raise SSLCommerzUnavailable("SSLCommerz transaction query count is invalid") from None
        if not 0 <= count_value <= 10:
            raise SSLCommerzUnavailable("SSLCommerz transaction query returned an invalid count")
        elements = response.get("element", [])
        if count_value == 0 and elements in (None, []):
            return []
        if not isinstance(elements, list) or len(elements) != count_value:
            raise SSLCommerzUnavailable("SSLCommerz transaction query records are inconsistent")
        records: list[SSLCommerzTransactionQuery] = []
        for item in elements:
            if not isinstance(item, dict):
                raise SSLCommerzUnavailable("SSLCommerz transaction query record is invalid")
            returned_id = item.get("tran_id")
            status = item.get("status")
            validation_id = item.get("val_id")
            if returned_id != transaction_id or status not in {
                "VALID", "VALIDATED", "PENDING", "FAILED"
            }:
                raise SSLCommerzError("SSLCommerz transaction query identity or status is invalid")
            if status in {"VALID", "VALIDATED"}:
                if (
                    not isinstance(validation_id, str)
                    or not 1 <= len(validation_id) <= 50
                    or validation_id != validation_id.strip()
                ):
                    raise SSLCommerzUnavailable("SSLCommerz query omitted its validation ID")
            else:
                validation_id = None
            records.append(
                SSLCommerzTransactionQuery(
                    transaction_id=returned_id,
                    status=status,
                    validation_id=validation_id,
                )
            )
        return records

    def validate_notification(self, *, notification: dict[str, str]) -> SSLCommerzValidation:
        validation_id = notification.get("val_id")
        if not isinstance(validation_id, str) or not 1 <= len(validation_id) <= 50:
            raise SSLCommerzError("SSLCommerz validation ID is required")
        query = urlencode({
            "val_id": validation_id,
            "store_id": self.credentials.store_id,
            "store_passwd": self.credentials.store_passwd,
            "v": "1",
            "format": "json",
        })
        response = self._json(
            self._request(
                f"{self._base_url}/validator/api/validationserverAPI.php?{query}",
                method="GET",
            )
        )
        if response.get("status") not in {"VALID", "VALIDATED"}:
            raise SSLCommerzError("SSLCommerz transaction is not valid")
        transaction_id = response.get("tran_id")
        provider_validation_id = response.get("val_id")
        bank_transaction_id = response.get("bank_tran_id")
        if (
            not isinstance(transaction_id, str)
            or not 1 <= len(transaction_id) <= 30
            or not isinstance(provider_validation_id, str)
            or provider_validation_id != validation_id
            or not isinstance(bank_transaction_id, str)
            or not 1 <= len(bank_transaction_id) <= 160
        ):
            raise SSLCommerzError("SSLCommerz validation identity does not match IPN")
        if notification.get("tran_id") not in {None, transaction_id}:
            raise SSLCommerzError("SSLCommerz IPN transaction ID mismatch")
        if notification.get("val_id") != provider_validation_id:
            raise SSLCommerzError("SSLCommerz IPN validation ID mismatch")
        amount = _decimal(response.get("amount"), "amount")
        if amount <= 0 or amount.as_tuple().exponent < -2:
            raise SSLCommerzError("SSLCommerz validated amount is invalid")
        currency = response.get("currency")
        if currency != "BDT":
            raise SSLCommerzError("SSLCommerz validation currency is not BDT")
        risk_level = response.get("risk_level")
        if risk_level not in (0, 1, "0", "1"):
            raise SSLCommerzError("SSLCommerz risk level is invalid")
        transaction_at = response.get("tran_date")
        if not isinstance(transaction_at, str) or not 1 <= len(transaction_at) <= 64:
            raise SSLCommerzError("SSLCommerz transaction date is invalid")
        return SSLCommerzValidation(
            validation_id=provider_validation_id,
            transaction_id=transaction_id,
            bank_transaction_id=bank_transaction_id,
            status="VALID",
            amount=amount,
            currency=currency,
            risk_level=int(risk_level),
            transaction_at=transaction_at,
        )
