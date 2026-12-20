"""Dedicated SSLCommerz form-IPN intake with mandatory server-side validation."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from decimal import Decimal
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from isp_radius.api.payments import _enforce_gateway_webhook_rate_limit
from isp_radius.billing.gateways import VerifiedGatewayEvent
from isp_radius.billing.payments import (
    process_verified_gateway_event,
    record_gateway_risk_review,
)
from isp_radius.billing.sslcommerz import (
    SSLCommerzCredentials,
    SSLCommerzError,
    SSLCommerzUnavailable,
    SSLCommerzV4Client,
    parse_ipn_form,
    parse_transaction_timestamp,
    validation_payload_digest,
)
from isp_radius.persistence.payment_gateway_checkout_repository import (
    complete_sslcommerz_checkout,
    fail_sslcommerz_checkout,
    reserve_sslcommerz_checkout,
)
from isp_radius.persistence.payment_gateway_credentials_repository import (
    resolve_active_payment_gateway_credential,
)
from isp_radius.persistence.subscriber_contacts_repository import (
    get_subscriber_contact_profile_metadata,
)
from isp_radius.security.operator_auth import OperatorPrincipal
from isp_radius.security.payment_gateway_credentials import decrypt_gateway_credentials
from isp_radius.security.subscriber_contacts import decrypt_subscriber_contact_profile


async def _read_bounded_request_body(request: Request, *, max_bytes: int) -> bytes:
    """Read a request body incrementally and stop before unbounded buffering."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid request content length") from None
        if declared_length < 0:
            raise HTTPException(status_code=400, detail="Invalid request content length")
        if declared_length > max_bytes:
            raise HTTPException(status_code=413, detail="Request body is too large")

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="Request body is too large")
        chunks.append(chunk)
    return b"".join(chunks)


def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def create_sslcommerz_webhook_router(
    *,
    database_dependency,
    credential_key_provider_factory: Callable | None = None,
    subscriber_contact_key_provider_factory: Callable | None = None,
    client_factory: Callable | None = None,
    require_permission: Callable | None = None,
    csrf_guard: Callable | None = None,
    origin_guard: Callable | None = None,
) -> APIRouter:
    """Register the provider-specific SSLCommerz IPN endpoint."""
    router = APIRouter()
    database_injection = Depends(database_dependency)

    def key_provider():
        if credential_key_provider_factory is not None:
            return credential_key_provider_factory()
        from isp_radius.security.aws_kms import payment_gateway_credential_key_provider

        return payment_gateway_credential_key_provider()

    def contact_key_provider():
        if subscriber_contact_key_provider_factory is not None:
            return subscriber_contact_key_provider_factory()
        from isp_radius.security.aws_kms import subscriber_contact_key_provider

        return subscriber_contact_key_provider()

    @router.post("/webhooks/payments/sslcommerz/{account_key}")
    async def receive_sslcommerz_ipn(
        account_key: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
    ):
        _enforce_gateway_webhook_rate_limit(
            connection,
            request=request,
            provider="sslcommerz",
            account_key=account_key,
        )
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/x-www-form-urlencoded":
            raise HTTPException(
                status_code=415,
                detail="SSLCommerz IPN must use application/x-www-form-urlencoded",
            )
        raw_body = await _read_bounded_request_body(request, max_bytes=32_768)
        try:
            notification = parse_ipn_form(raw_body)
        except SSLCommerzError:
            raise HTTPException(status_code=400, detail="Invalid SSLCommerz IPN form") from None
        if notification.get("status") != "VALID" or not notification.get("tran_id"):
            raise HTTPException(status_code=422, detail="SSLCommerz IPN is not a valid transaction")

        account = resolve_active_payment_gateway_credential(
            connection, provider="sslcommerz", account_key=account_key,
        )
        if account is None:
            raise HTTPException(status_code=404, detail="SSLCommerz merchant account is not configured")

        try:
            credentials = decrypt_gateway_credentials(
                account["encrypted"],
                tenant_id=account["tenant_id"],
                provider=account["provider"],
                account_key=account["account_key"],
                credential_version=account["credential_version"],
                key_provider=key_provider(),
            )
            if set(credentials) != {"store_id", "store_passwd", "environment"}:
                raise ValueError("SSLCommerz credential fields are invalid")
            ssl_credentials = SSLCommerzCredentials(
                store_id=credentials["store_id"],
                store_passwd=credentials["store_passwd"],
                environment=credentials["environment"],
            )
            if (
                ssl_credentials.environment == "live"
                and os.environ.get("SSLCOMMERZ_LIVE_ENABLED", "false").strip().lower()
                != "true"
            ):
                raise ValueError("SSLCommerz live processing is disabled")
            client = (
                client_factory(ssl_credentials)
                if client_factory is not None
                else SSLCommerzV4Client(ssl_credentials)
            )
        except Exception:  # noqa: BLE001 - never expose KMS or merchant credential details.
            raise HTTPException(
                status_code=503, detail="SSLCommerz validation service is unavailable",
            ) from None

        try:
            validation = client.validate_notification(notification=notification)
            occurred_at = parse_transaction_timestamp(validation.transaction_at)
            digest = validation_payload_digest(validation, occurred_at=occurred_at)
        except SSLCommerzUnavailable:
            raise HTTPException(
                status_code=503, detail="SSLCommerz validation service is unavailable",
            ) from None
        except SSLCommerzError:
            raise HTTPException(
                status_code=422, detail="SSLCommerz transaction validation failed",
            ) from None

        try:
            with connection.transaction():
                if validation.risk_level == 1:
                    result = record_gateway_risk_review(
                        connection,
                        tenant_id=account["tenant_id"],
                        provider="sslcommerz",
                        gateway_account_key=account_key,
                        provider_order_reference=validation.transaction_id,
                        provider_validation_id=validation.validation_id,
                        external_transaction_id=validation.bank_transaction_id,
                        amount=validation.amount,
                        currency=validation.currency,
                        occurred_at=occurred_at,
                        payload_digest=digest,
                    )
                    if result["status"] == "released":
                        response = {
                            "outcome": "confirmed",
                            "payment_id": result["payment_id"],
                            "duplicate": True,
                        }
                        status_code = 200
                    else:
                        response = {
                            "outcome": "risk_review_required",
                            "risk_review_id": result["risk_review_id"],
                            "status": result["status"],
                            "duplicate": result["duplicate"],
                        }
                        status_code = 202
                else:
                    event = VerifiedGatewayEvent(
                        event_id=validation.validation_id,
                        order_reference=validation.transaction_id,
                        external_transaction_id=validation.bank_transaction_id,
                        status="confirmed",
                        amount=Decimal(validation.amount),
                        currency=validation.currency,
                        occurred_at=occurred_at,
                        payload_digest=digest,
                    )
                    result = process_verified_gateway_event(
                        connection,
                        tenant_id=account["tenant_id"],
                        provider="sslcommerz",
                        gateway_account_key=account_key,
                        event=event,
                    )
                    if result["outcome"] != "confirmed":
                        response = {
                            "outcome": result["outcome"],
                            "payment_intent_id": result.get("payment_intent_id"),
                            "duplicate": result.get("duplicate", False),
                        }
                        status_code = 409
                    else:
                        payment = result.get("payment") or {}
                        response = {
                            "outcome": "confirmed",
                            "payment_id": str(payment.get("id")) if payment.get("id") else None,
                            "duplicate": bool(result.get("duplicate")),
                        }
                        status_code = 200
        except LookupError:
            raise HTTPException(status_code=404, detail="Payment intent not found") from None
        except psycopg.IntegrityError:
            raise HTTPException(
                status_code=409, detail="SSLCommerz transaction conflicts with existing payment evidence",
            ) from None
        except ValueError:
            raise HTTPException(
                status_code=409, detail="SSLCommerz transaction does not match its payment intent",
            ) from None
        return JSONResponse(content=response, status_code=status_code)


    # Hosted checkout creation is operator-authenticated. Subscriber contact details
    # are supplied explicitly because the subscriber schema has no email/phone fields.
    if require_permission is not None and csrf_guard is not None and origin_guard is not None:
        billing_write_injection = Depends(require_permission("billing:write"))

        def callback_urls(*, account_key: str, intent_id: str) -> tuple[str, str, str, str]:
            base = os.environ.get("SSLCOMMERZ_PUBLIC_BASE_URL", "").strip().rstrip("/")
            parsed = urlsplit(base)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
                or len(base) > 255
            ):
                raise HTTPException(
                    status_code=503,
                    detail="SSLCommerz public callback URL is not configured",
                )
            root = base
            query = urlencode({"intent_id": intent_id})
            return (
                f"{root}/payments/sslcommerz/return/success?{query}",
                f"{root}/payments/sslcommerz/return/fail?{query}",
                f"{root}/payments/sslcommerz/return/cancel?{query}",
                f"{root}/webhooks/payments/sslcommerz/{account_key}",
            )

        def validate_checkout_request(raw_body: bytes) -> None:
            if len(raw_body) > 1024:
                raise HTTPException(status_code=413, detail="Checkout request is too large")
            if raw_body.strip() in {b"", b"{}"}:
                return
            try:
                payload = json.loads(raw_body, object_pairs_hook=_reject_duplicate_pairs)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                raise HTTPException(status_code=400, detail="Invalid checkout request") from None
            if not isinstance(payload, dict) or payload:
                raise HTTPException(
                    status_code=400,
                    detail="Checkout request must be empty; verified subscriber contacts are loaded from the profile",
                )

        @router.post("/operator/payment-intents/{intent_id}/sslcommerz-checkout")
        async def create_sslcommerz_checkout(
            intent_id: str,
            request: Request,
            connection: psycopg.Connection = database_injection,
            principal: OperatorPrincipal = billing_write_injection,
            csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
        ):
            origin_guard(request)
            csrf_guard(request, principal, csrf_token)
            try:
                from uuid import UUID

                normalized_intent_id = str(UUID(intent_id))
            except (ValueError, TypeError):
                raise HTTPException(status_code=404, detail="Payment intent not found") from None
            content_type = (
                request.headers.get("content-type", "")
                .split(";", 1)[0]
                .strip()
                .lower()
            )
            if content_type != "application/json":
                raise HTTPException(
                    status_code=415,
                    detail="SSLCommerz checkout request must use application/json",
                )
            validate_checkout_request(
                await _read_bounded_request_body(request, max_bytes=1024)
            )

            # Resolve the intent and require both verified subscriber channels before
            # any merchant credential is decrypted or a provider session is reserved.
            try:
                with connection.transaction():
                    intent_row = connection.execute(
                        """
                        SELECT provider, gateway_account_key, subscriber_id
                          FROM payment_intents
                         WHERE tenant_id = %s AND id = %s
                        """,
                        (principal.tenant_id, normalized_intent_id),
                    ).fetchone()
                    if intent_row is None or intent_row[0] != "sslcommerz":
                        raise HTTPException(status_code=404, detail="Payment intent not found")
                    account_key = intent_row[1]
                    subscriber_id = str(intent_row[2])
                    contact_metadata = get_subscriber_contact_profile_metadata(
                        connection, tenant_id=principal.tenant_id, subscriber_id=subscriber_id,
                    )
                    account = resolve_active_payment_gateway_credential(
                        connection, provider="sslcommerz", account_key=account_key,
                    )
                if (
                    contact_metadata is None
                    or contact_metadata["email_verified_at"] is None
                    or contact_metadata["phone_verified_at"] is None
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="Subscriber email and phone must both be verified before checkout",
                    )
                if account is None or account["tenant_id"] != principal.tenant_id:
                    raise HTTPException(
                        status_code=409,
                        detail="SSLCommerz merchant account is not active",
                    )
                subscriber_contacts = decrypt_subscriber_contact_profile(
                    contact_metadata["encrypted"],
                    tenant_id=principal.tenant_id,
                    subscriber_id=subscriber_id,
                    contact_version=contact_metadata["contact_version"],
                    key_provider=contact_key_provider(),
                )
                customer_email = subscriber_contacts["email"]
                customer_phone = subscriber_contacts["phone"]
                customer_digest = hashlib.sha256(
                    json.dumps(
                        {"email": customer_email, "phone": customer_phone},
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest()
                credentials = decrypt_gateway_credentials(
                    account["encrypted"],
                    tenant_id=account["tenant_id"],
                    provider=account["provider"],
                    account_key=account["account_key"],
                    credential_version=account["credential_version"],
                    key_provider=key_provider(),
                )
                if set(credentials) != {"store_id", "store_passwd", "environment"}:
                    raise ValueError("SSLCommerz credential fields are invalid")
                ssl_credentials = SSLCommerzCredentials(
                    store_id=credentials["store_id"],
                    store_passwd=credentials["store_passwd"],
                    environment=credentials["environment"],
                )
                if (
                    ssl_credentials.environment == "live"
                    and os.environ.get("SSLCOMMERZ_LIVE_ENABLED", "false").strip().lower()
                    != "true"
                ):
                    raise ValueError("SSLCommerz live processing is disabled")
                client = (
                    client_factory(ssl_credentials)
                    if client_factory is not None
                    else SSLCommerzV4Client(ssl_credentials)
                )
            except HTTPException:
                raise
            except Exception:  # noqa: BLE001 - do not disclose KMS or credential details.
                raise HTTPException(
                    status_code=503,
                    detail="SSLCommerz checkout service is unavailable",
                ) from None

            success_url, fail_url, cancel_url, ipn_url = callback_urls(
                account_key=account_key,
                intent_id=normalized_intent_id,
            )
            try:
                with connection.transaction():
                    reservation = reserve_sslcommerz_checkout(
                        connection,
                        tenant_id=principal.tenant_id,
                        intent_id=normalized_intent_id,
                        actor_user_id=principal.user_id,
                        credential_version=account["credential_version"],
                        customer_data_digest=customer_digest,
                        subscriber_contact_version=contact_metadata["contact_version"],
                    )
            except LookupError:
                raise HTTPException(status_code=404, detail="Payment intent not found") from None
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from None

            if reservation["status"] == "created":
                return JSONResponse(
                    status_code=200,
                    content={
                        "status": "created",
                        "payment_intent_id": normalized_intent_id,
                        "checkout_url": reservation["checkout_url"],
                        "duplicate": True,
                    },
                )
            if reservation["status"] == "creating" and reservation.get("duplicate"):
                raise HTTPException(
                    status_code=409,
                    detail="Checkout creation is already in progress",
                    headers={"Retry-After": "5"},
                )
            if reservation["status"] != "creating":
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Checkout creation is already in progress"
                        if reservation["status"] == "creating"
                        else (
                            "Checkout outcome is uncertain or terminal; create a new "
                            "payment intent after reconciliation"
                        )
                    ),
                    headers={"Retry-After": "5"} if reservation["status"] == "creating" else None,
                )

            # A contact edit can invalidate a creating reservation after it commits.
            # Re-check before the provider call; the database trigger also marks any
            # in-flight reservation unknown if the contact changes during the call.
            with connection.transaction():
                checkout_state = connection.execute(
                    """
                    SELECT status
                      FROM payment_gateway_checkout_sessions
                     WHERE tenant_id = %s AND id = %s
                     FOR UPDATE
                    """,
                    (principal.tenant_id, reservation["session_id"]),
                ).fetchone()
            if checkout_state is None or checkout_state[0] != "creating":
                raise HTTPException(
                    status_code=409,
                    detail="Verified subscriber contacts changed; reconcile checkout before retrying",
                )

            try:
                checkout = client.create_checkout(
                    transaction_id=reservation["order_reference"],
                    amount=Decimal(reservation["amount"]),
                    currency=reservation["currency"],
                    success_url=success_url,
                    fail_url=fail_url,
                    cancel_url=cancel_url,
                    ipn_url=ipn_url,
                    customer_name=reservation["customer_name"],
                    customer_email=customer_email,
                    customer_phone=customer_phone,
                )
            except SSLCommerzUnavailable:
                with connection.transaction():
                    fail_sslcommerz_checkout(
                        connection,
                        tenant_id=principal.tenant_id,
                        session_id=reservation["session_id"],
                        uncertain=True,
                    )
                raise HTTPException(
                    status_code=503,
                    detail="SSLCommerz checkout outcome is uncertain; reconcile before retrying",
                ) from None
            except SSLCommerzError:
                with connection.transaction():
                    fail_sslcommerz_checkout(
                        connection,
                        tenant_id=principal.tenant_id,
                        session_id=reservation["session_id"],
                        uncertain=True,
                    )
                raise HTTPException(
                    status_code=502,
                    detail=(
                        "SSLCommerz checkout response could not be safely confirmed; "
                        "reconcile before retrying"
                    ),
                ) from None
            except Exception:  # noqa: BLE001 - provider may have created a session.
                with connection.transaction():
                    fail_sslcommerz_checkout(
                        connection,
                        tenant_id=principal.tenant_id,
                        session_id=reservation["session_id"],
                        uncertain=True,
                    )
                raise HTTPException(
                    status_code=503,
                    detail="SSLCommerz checkout outcome is uncertain; reconcile before retrying",
                ) from None

            try:
                with connection.transaction():
                    complete_sslcommerz_checkout(
                        connection,
                        tenant_id=principal.tenant_id,
                        session_id=reservation["session_id"],
                        provider_session_key=checkout.session_key,
                        checkout_url=checkout.gateway_page_url,
                    )
                    connection.execute(
                        """
                        INSERT INTO operator_audit_events (
                            id, tenant_id, actor_user_id, actor_kind, action,
                            target_type, target_id, correlation_id, remote_ip, metadata
                        ) VALUES (
                            %s, %s, %s, 'operator',
                            'billing.payment_intent.sslcommerz_checkout_created',
                            'payment_gateway_checkout_session', %s, %s, %s,
                            jsonb_build_object(
                                'payment_intent_id', %s,
                                'provider', 'sslcommerz',
                                'gateway_account_key', %s,
                                'credential_version', %s,
                                'subscriber_contact_version', %s
                            )
                        )
                        """,
                        (
                            str(uuid4()),
                            principal.tenant_id,
                            principal.user_id,
                            reservation["session_id"],
                            request.headers.get("X-Request-ID", "")[:128] or None,
                            request.client.host if request.client else None,
                            normalized_intent_id,
                            account_key,
                            account["credential_version"],
                            contact_metadata["contact_version"],
                        ),
                    )
            except Exception:  # noqa: BLE001 - leave the lease to expire as unknown.
                raise HTTPException(
                    status_code=503,
                    detail=(
                        "Checkout was created but could not be safely recorded; "
                        "reconcile before retrying"
                    ),
                ) from None

            return JSONResponse(
                status_code=201,
                content={
                    "status": "created",
                    "payment_intent_id": normalized_intent_id,
                    "checkout_url": checkout.gateway_page_url,
                    "duplicate": False,
                },
            )

        @router.get("/payments/sslcommerz/return/{outcome}")
        def sslcommerz_browser_return(outcome: str):
            if outcome not in {"success", "fail", "cancel"}:
                raise HTTPException(status_code=404, detail="Return route not found")
            return {
                "status": "received",
                "outcome": outcome,
                "message": (
                    "Return received. Payment status is determined only by the server-side "
                    "SSLCommerz validation notification."
                ),
            }

    return router
