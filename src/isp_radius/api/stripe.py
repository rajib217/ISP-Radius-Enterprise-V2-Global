"""Tenant-scoped Stripe Checkout and signed webhook lifecycle."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from isp_radius.api.payments import _enforce_gateway_webhook_rate_limit
from isp_radius.billing.payment_gateway_lifecycle import GatewayPaymentIntent
from isp_radius.billing.payments import process_verified_gateway_event
from isp_radius.billing.stripe import (
    StripeCheckoutClient,
    StripeCredentials,
    StripeError,
    StripeUnavailable,
    verify_webhook_signature,
)
from isp_radius.persistence.payment_gateway_credentials_repository import (
    resolve_active_payment_gateway_credential,
)
from isp_radius.persistence.stripe_checkout_repository import (
    complete_stripe_checkout,
    fail_stripe_checkout,
    reserve_stripe_checkout,
)
from isp_radius.persistence.subscriber_contacts_repository import (
    get_subscriber_contact_profile_metadata,
)
from isp_radius.security.operator_auth import OperatorPrincipal
from isp_radius.security.payment_gateway_credentials import decrypt_gateway_credentials
from isp_radius.security.subscriber_contacts import decrypt_subscriber_contact_profile


def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


async def _read_bounded_body(request: Request, *, limit: int) -> bytes:
    """Read a request body without buffering beyond the endpoint's hard limit."""
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise HTTPException(status_code=413, detail="Request body is too large")
        body.extend(chunk)
    return bytes(body)


def _empty_checkout_request(raw_body: bytes) -> None:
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
            detail="Checkout request must be empty; payment and customer facts are loaded server-side",
        )


def create_stripe_router(
    *,
    database_dependency,
    credential_key_provider_factory: Callable | None = None,
    subscriber_contact_key_provider_factory: Callable | None = None,
    client_factory: Callable | None = None,
    require_permission: Callable | None = None,
    csrf_guard: Callable | None = None,
    origin_guard: Callable | None = None,
) -> APIRouter:
    """Register the operator checkout and public Stripe webhook routes."""
    router = APIRouter()
    database_injection = Depends(database_dependency)
    billing_write_injection = (
        Depends(require_permission("billing:write"))
        if require_permission is not None
        else None
    )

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

    def credentials_for(account: dict[str, object]) -> tuple[StripeCredentials, dict[str, str]]:
        values = decrypt_gateway_credentials(
            account["encrypted"],
            tenant_id=account["tenant_id"],
            provider=account["provider"],
            account_key=account["account_key"],
            credential_version=account["credential_version"],
            key_provider=key_provider(),
        )
        if set(values) != {"secret_key", "webhook_signing_secret", "environment"}:
            raise ValueError("Stripe credential fields are invalid")
        credentials = StripeCredentials(
            secret_key=values["secret_key"],
            webhook_signing_secret=values["webhook_signing_secret"],
            environment=values["environment"],
        )
        if (
            credentials.environment == "live"
            and os.environ.get("STRIPE_LIVE_ENABLED", "false").strip().lower() != "true"
        ):
            raise ValueError("Stripe live processing is disabled")
        return credentials, values

    def stripe_client(credentials: StripeCredentials):
        return (
            client_factory(credentials)
            if client_factory is not None
            else StripeCheckoutClient(credentials)
        )

    @router.post("/operator/payment-intents/{intent_id}/stripe-checkout")
    async def create_stripe_checkout(
        intent_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        if origin_guard is None or csrf_guard is None or principal is None:
            raise HTTPException(status_code=503, detail="Stripe checkout operator security is unavailable")
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        try:
            normalized_intent_id = str(UUID(intent_id))
        except (ValueError, TypeError):
            raise HTTPException(status_code=404, detail="Payment intent not found") from None
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise HTTPException(status_code=415, detail="Stripe checkout request must use application/json")
        _empty_checkout_request(await _read_bounded_body(request, limit=1024))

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
                if intent_row is None or intent_row[0] != "stripe":
                    raise HTTPException(status_code=404, detail="Payment intent not found")
                account_key, subscriber_id = intent_row[1], str(intent_row[2])
                contact_metadata = get_subscriber_contact_profile_metadata(
                    connection, tenant_id=principal.tenant_id, subscriber_id=subscriber_id,
                )
                account = resolve_active_payment_gateway_credential(
                    connection, provider="stripe", account_key=account_key,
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
            if account is None or str(account["tenant_id"]) != str(principal.tenant_id):
                raise HTTPException(status_code=409, detail="Stripe merchant account is not active")
            contacts = decrypt_subscriber_contact_profile(
                contact_metadata["encrypted"],
                tenant_id=principal.tenant_id,
                subscriber_id=subscriber_id,
                contact_version=contact_metadata["contact_version"],
                key_provider=contact_key_provider(),
            )
            customer_email = contacts["email"]
            customer_digest = hashlib.sha256(
                json.dumps(
                    {"email": contacts["email"], "phone": contacts["phone"]},
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            stripe_credentials, _ = credentials_for(account)
            client = stripe_client(stripe_credentials)
        except HTTPException:
            raise
        except Exception:  # noqa: BLE001 - never disclose KMS or credential details.
            raise HTTPException(status_code=503, detail="Stripe checkout service is unavailable") from None

        base = os.environ.get("STRIPE_PUBLIC_BASE_URL", "").strip().rstrip("/")
        parsed = urlsplit(base)
        if (
            parsed.scheme != "https" or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or len(base) > 255
        ):
            raise HTTPException(status_code=503, detail="Stripe public callback URL is not configured")
        query = urlencode({"intent_id": normalized_intent_id})
        success_url = f"{base}/payments/stripe/return/success?{query}&session_id={{CHECKOUT_SESSION_ID}}"
        cancel_url = f"{base}/payments/stripe/return/cancel?{query}"

        try:
            with connection.transaction():
                reservation = reserve_stripe_checkout(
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
        if reservation["status"] != "creating":
            raise HTTPException(
                status_code=409,
                detail=(
                    "Stripe checkout creation is already in progress"
                    if reservation["status"] == "creating"
                    else "Stripe checkout outcome is uncertain or terminal; reconcile before retrying"
                ),
                headers={"Retry-After": "5"} if reservation["status"] == "creating" else None,
            )
        if reservation.get("duplicate"):
            raise HTTPException(
                status_code=409,
                detail="Stripe checkout creation is already in progress",
                headers={"Retry-After": "5"},
            )

        with connection.transaction():
            state = connection.execute(
                """
                SELECT status
                  FROM stripe_checkout_sessions
                 WHERE tenant_id = %s AND id = %s
                 FOR UPDATE
                """,
                (principal.tenant_id, reservation["session_id"]),
            ).fetchone()
        if state is None or state[0] != "creating":
            raise HTTPException(
                status_code=409,
                detail="Verified subscriber contacts changed; reconcile Stripe checkout before retrying",
            )

        intent = GatewayPaymentIntent(
            intent_id=normalized_intent_id,
            tenant_id=principal.tenant_id,
            provider="stripe",
            account_key=reservation["account_key"],
            order_reference=reservation["order_reference"],
            amount=reservation["amount"],
            currency=reservation["currency"],
            expires_at=reservation.get("expires_at") or datetime.now(UTC) + timedelta(minutes=1),
            environment=stripe_credentials.environment,
        )
        try:
            checkout = client.create_checkout(
                intent=intent,
                success_url=success_url,
                cancel_url=cancel_url,
                customer_email=customer_email,
            )
        except Exception:  # noqa: BLE001 - provider may have created a session before failure.
            with connection.transaction():
                fail_stripe_checkout(
                    connection, tenant_id=principal.tenant_id,
                    session_id=reservation["session_id"], uncertain=True,
                )
            raise HTTPException(
                status_code=503,
                detail="Stripe checkout outcome is uncertain; reconcile before retrying",
            ) from None

        try:
            with connection.transaction():
                complete_stripe_checkout(
                    connection,
                    tenant_id=principal.tenant_id,
                    session_id=reservation["session_id"],
                    provider_session_id=checkout.provider_session_id,
                    checkout_url=checkout.redirect_url,
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, remote_ip, metadata
                    ) VALUES (
                        %s, %s, %s, 'operator',
                        'billing.payment_intent.stripe_checkout_created',
                        'stripe_checkout_session', %s, %s, %s,
                        jsonb_build_object(
                            'payment_intent_id', %s,
                            'provider', 'stripe',
                            'gateway_account_key', %s,
                            'credential_version', %s,
                            'subscriber_contact_version', %s
                        )
                    )
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        reservation["session_id"],
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        request.client.host if request.client else None,
                        normalized_intent_id, account_key, account["credential_version"],
                        contact_metadata["contact_version"],
                    ),
                )
        except Exception:  # noqa: BLE001 - leave unresolved state for reconciliation.
            raise HTTPException(
                status_code=503,
                detail="Stripe checkout was created but could not be safely recorded; reconcile before retrying",
            ) from None
        return JSONResponse(
            status_code=201,
            content={
                "status": "created",
                "payment_intent_id": normalized_intent_id,
                "checkout_url": checkout.redirect_url,
                "duplicate": False,
            },
        )

    @router.post("/webhooks/payments/stripe/{account_key}")
    async def receive_stripe_webhook(
        account_key: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        stripe_signature: str | None = Header(default=None, alias="Stripe-Signature"),
    ):
        _enforce_gateway_webhook_rate_limit(
            connection, request=request, provider="stripe", account_key=account_key,
        )
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise HTTPException(status_code=415, detail="Stripe webhook must use application/json")
        raw_body = await _read_bounded_body(request, limit=65_536)
        if not stripe_signature:
            raise HTTPException(status_code=400, detail="Stripe signature is required")

        account = resolve_active_payment_gateway_credential(
            connection, provider="stripe", account_key=account_key,
        )
        if account is None:
            raise HTTPException(status_code=404, detail="Stripe merchant account is not configured")
        try:
            stripe_credentials, values = credentials_for(account)
            event = verify_webhook_signature(
                raw_body=raw_body,
                signature_header=stripe_signature,
                signing_secret=values["webhook_signing_secret"],
            )
        except StripeError:
            raise HTTPException(status_code=400, detail="Invalid Stripe webhook") from None
        except Exception:  # noqa: BLE001 - never disclose KMS or credential details.
            raise HTTPException(status_code=503, detail="Stripe webhook service is unavailable") from None

        if event.get("type") not in {
            "checkout.session.completed", "checkout.session.async_payment_succeeded",
        }:
            return JSONResponse(status_code=200, content={"outcome": "ignored"})

        data = event.get("data")
        provider_object = data.get("object") if isinstance(data, dict) else None
        provider_session_id = provider_object.get("id") if isinstance(provider_object, dict) else None
        metadata = provider_object.get("metadata") if isinstance(provider_object, dict) else None
        intent_id = metadata.get("intent_id") if isinstance(metadata, dict) else None
        tenant_metadata = metadata.get("tenant_id") if isinstance(metadata, dict) else None
        if not isinstance(intent_id, str) or not isinstance(tenant_metadata, str):
            raise HTTPException(status_code=422, detail="Stripe event metadata is incomplete")
        try:
            normalized_intent_id = str(UUID(intent_id))
            normalized_tenant_id = str(UUID(tenant_metadata))
        except (ValueError, TypeError):
            raise HTTPException(status_code=422, detail="Stripe event metadata is invalid") from None
        if normalized_tenant_id != str(account["tenant_id"]):
            raise HTTPException(status_code=409, detail="Stripe event tenant binding mismatch")

        row = connection.execute(
            """
            SELECT intent.id, intent.provider, intent.gateway_account_key,
                   intent.provider_order_reference, intent.amount, intent.currency,
                   intent.expires_at, checkout.status, checkout.provider_session_id,
                   checkout.credential_version
              FROM payment_intents intent
              JOIN stripe_checkout_sessions checkout
                ON checkout.tenant_id = intent.tenant_id
               AND checkout.payment_intent_id = intent.id
             WHERE intent.tenant_id = %s AND intent.id = %s
               AND intent.provider = 'stripe'
               AND intent.gateway_account_key = %s
            """,
            (account["tenant_id"], normalized_intent_id, account_key),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Stripe payment intent not found")
        (
            _intent_id, provider, bound_account, order_reference, amount, currency,
            expires_at, checkout_status, stored_session_id, checkout_credential_version,
        ) = row
        if (
            checkout_status != "created"
            or stored_session_id != provider_session_id
            or bound_account != account_key
            or checkout_credential_version != account["credential_version"]
        ):
            raise HTTPException(status_code=409, detail="Stripe Checkout Session binding mismatch")
        intent = GatewayPaymentIntent(
            intent_id=normalized_intent_id,
            tenant_id=str(account["tenant_id"]),
            provider=provider,
            account_key=bound_account,
            order_reference=order_reference,
            amount=amount,
            currency=currency,
            expires_at=expires_at,
            environment=stripe_credentials.environment,
        )
        try:
            verified_event = stripe_client(stripe_credentials).reconcile_checkout_event(
                event=event, intent=intent, raw_body=raw_body,
            )
        except StripeUnavailable:
            raise HTTPException(
                status_code=503, detail="Stripe settlement reconciliation is unavailable",
                headers={"Retry-After": "5"},
            ) from None
        except StripeError:
            raise HTTPException(status_code=409, detail="Stripe settlement did not match its payment intent") from None
        if verified_event is None:
            return JSONResponse(status_code=202, content={"outcome": "pending_or_unmatched"})

        try:
            with connection.transaction():
                result = process_verified_gateway_event(
                    connection,
                    tenant_id=str(account["tenant_id"]),
                    provider="stripe",
                    gateway_account_key=account_key,
                    event=verified_event,
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="Stripe payment intent not found") from None
        except (ValueError, psycopg.IntegrityError):
            raise HTTPException(status_code=409, detail="Stripe payment evidence conflicts with existing records") from None
        outcome = result.get("outcome")
        payment_intent_id = result.get("payment_intent_id")
        payment_id = (result.get("payment") or {}).get("id")
        return JSONResponse(
            status_code=200 if outcome == "confirmed" else 409,
            content={
                "outcome": outcome,
                "payment_intent_id": str(payment_intent_id) if payment_intent_id else None,
                "payment_id": str(payment_id) if payment_id else None,
                "duplicate": bool(result.get("duplicate", False)),
            },
        )

    @router.get("/payments/stripe/return/{outcome}")
    def stripe_browser_return(outcome: str):
        if outcome not in {"success", "cancel"}:
            raise HTTPException(status_code=404, detail="Return route not found")
        return {
            "status": "received",
            "outcome": outcome,
            "message": (
                "Return received. Payment status is determined only by the signed server-side "
                "Stripe webhook and provider-object reconciliation."
            ),
        }

    return router
