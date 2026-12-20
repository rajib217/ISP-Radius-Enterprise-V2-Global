"""Tenant-scoped bKash Tokenized Checkout and server-side settlement reconciliation."""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from isp_radius.api.payments import _enforce_gateway_webhook_rate_limit
from isp_radius.billing.bkash import (
    BkashCredentials,
    BkashError,
    BkashRejected,
    BkashTokenizedCheckoutClient,
    BkashUnavailable,
)
from isp_radius.billing.payment_gateway_lifecycle import GatewayPaymentIntent
from isp_radius.billing.payments import process_verified_gateway_event
from isp_radius.persistence.bkash_checkout_repository import (
    complete_bkash_checkout,
    fail_bkash_checkout,
    get_bkash_access_token,
    mark_bkash_checkout_completed,
    reserve_bkash_checkout,
)
from isp_radius.persistence.payment_gateway_credentials_repository import (
    resolve_active_payment_gateway_credential,
)
from isp_radius.persistence.subscriber_contacts_repository import (
    get_subscriber_contact_profile_metadata,
)
from isp_radius.security.operator_auth import OperatorPrincipal
from isp_radius.security.payment_gateway_credentials import decrypt_gateway_credentials


def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


async def _read_bounded_body(request: Request, *, limit: int) -> bytes:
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
            detail="Checkout request must be empty; payment facts are loaded server-side",
        )


def create_bkash_router(
    *,
    database_dependency,
    credential_key_provider_factory: Callable | None = None,
    client_factory: Callable | None = None,
    token_resolver: Callable | None = None,
    require_permission: Callable | None = None,
    csrf_guard: Callable | None = None,
    origin_guard: Callable | None = None,
) -> APIRouter:
    """Register operator checkout and untrusted browser-return reconciliation routes."""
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

    def credentials_for(account: dict[str, object]) -> BkashCredentials:
        values = decrypt_gateway_credentials(
            account["encrypted"],
            tenant_id=account["tenant_id"],
            provider=account["provider"],
            account_key=account["account_key"],
            credential_version=account["credential_version"],
            key_provider=key_provider(),
        )
        required_fields = {"app_key", "app_secret", "username", "password", "environment"}
        if frozenset(values) not in {frozenset(required_fields), frozenset(required_fields | {"merchant_association_info"})}:
            raise ValueError("bKash credential fields are invalid")
        credentials = BkashCredentials(
            app_key=values["app_key"],
            app_secret=values["app_secret"],
            username=values["username"],
            password=values["password"],
            environment=values["environment"],
            merchant_association_info=values.get("merchant_association_info"),
        )
        if (
            credentials.environment == "live"
            and os.environ.get("BKASH_LIVE_ENABLED", "false").strip().lower() != "true"
        ):
            raise ValueError("bKash live processing is disabled")
        return credentials

    def provider_client(credentials: BkashCredentials):
        return (
            client_factory(credentials)
            if client_factory is not None
            else BkashTokenizedCheckoutClient(credentials)
        )

    def access_token(connection, account, credentials, client):
        if token_resolver is not None:
            return token_resolver(connection, account, credentials, client, key_provider())
        return get_bkash_access_token(
            connection,
            account=account,
            credentials=credentials,
            client=client,
            key_provider=key_provider(),
        )

    @router.post("/operator/payment-intents/{intent_id}/bkash-checkout")
    async def create_bkash_checkout(
        intent_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_write_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        if origin_guard is None or csrf_guard is None or principal is None:
            raise HTTPException(status_code=503, detail="bKash checkout operator security is unavailable")
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        try:
            normalized_intent_id = str(UUID(intent_id))
        except (ValueError, TypeError):
            raise HTTPException(status_code=404, detail="Payment intent not found") from None
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise HTTPException(status_code=415, detail="bKash checkout request must use application/json")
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
                if intent_row is None or intent_row[0] != "bkash":
                    raise HTTPException(status_code=404, detail="Payment intent not found")
                account_key, subscriber_id = intent_row[1], str(intent_row[2])
                contact_metadata = get_subscriber_contact_profile_metadata(
                    connection, tenant_id=principal.tenant_id, subscriber_id=subscriber_id,
                )
                account = resolve_active_payment_gateway_credential(
                    connection, provider="bkash", account_key=account_key,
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
                raise HTTPException(status_code=409, detail="bKash merchant account is not active")
            credentials = credentials_for(account)
            client = provider_client(credentials)
            callback_base = os.environ.get("BKASH_PUBLIC_BASE_URL", "").strip().rstrip("/")
            parsed = urlsplit(callback_base)
            if (
                parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or len(callback_base) > 255
            ):
                raise HTTPException(status_code=503, detail="bKash public callback URL is not configured")
            callback_url = f"{callback_base}/payments/bkash/callback/{account_key}"
            if len(callback_url) > 255:
                raise HTTPException(status_code=503, detail="bKash callback URL exceeds provider limits")
            contact_digest = hashlib.sha256(
                f"{principal.tenant_id}:{subscriber_id}:{contact_metadata['contact_version']}".encode()
            ).hexdigest()
        except HTTPException:
            raise
        except Exception:  # noqa: BLE001 - never disclose KMS or credential details.
            raise HTTPException(status_code=503, detail="bKash checkout service is unavailable") from None

        try:
            with connection.transaction():
                reservation = reserve_bkash_checkout(
                    connection,
                    tenant_id=principal.tenant_id,
                    intent_id=normalized_intent_id,
                    actor_user_id=principal.user_id,
                    credential_version=account["credential_version"],
                    customer_data_digest=contact_digest,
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
        if reservation["status"] == "completed":
            return JSONResponse(
                status_code=200,
                content={"status": "completed", "payment_intent_id": normalized_intent_id, "duplicate": True},
            )
        if reservation["status"] != "creating" or reservation.get("duplicate"):
            raise HTTPException(
                status_code=409,
                detail="bKash checkout is in progress or has an uncertain outcome; reconcile before retrying",
                headers={"Retry-After": "5"} if reservation["status"] == "creating" else None,
            )

        with connection.transaction():
            state = connection.execute(
                """
                SELECT status
                  FROM bkash_checkout_sessions
                 WHERE tenant_id = %s AND id = %s
                 FOR UPDATE
                """,
                (principal.tenant_id, reservation["session_id"]),
            ).fetchone()
        if state is None or state[0] != "creating":
            raise HTTPException(
                status_code=409,
                detail="Verified subscriber contacts changed; reconcile bKash checkout before retrying",
            )

        intent = GatewayPaymentIntent(
            intent_id=normalized_intent_id,
            tenant_id=str(principal.tenant_id),
            provider="bkash",
            account_key=reservation["account_key"],
            order_reference=reservation["order_reference"],
            amount=reservation["amount"],
            currency=reservation["currency"],
            expires_at=reservation["expires_at"],
            environment=credentials.environment,
        )
        try:
            token = access_token(connection, account, credentials, client)
        except Exception:  # noqa: BLE001 - no Create Payment call has been made yet.
            with connection.transaction():
                fail_bkash_checkout(
                    connection, tenant_id=principal.tenant_id,
                    session_id=reservation["session_id"], uncertain=False,
                )
            raise HTTPException(
                status_code=503,
                detail="bKash authorization is temporarily unavailable; create a new payment intent before retrying",
            ) from None

        try:
            checkout = client.create_payment(
                token=token, intent=intent, callback_url=callback_url,
            )
        except BkashRejected:
            with connection.transaction():
                fail_bkash_checkout(
                    connection, tenant_id=principal.tenant_id,
                    session_id=reservation["session_id"], uncertain=False,
                )
            raise HTTPException(
                status_code=409,
                detail="bKash rejected payment creation; review merchant configuration before retrying",
            ) from None
        except Exception:  # noqa: BLE001 - provider may have created a payment before failure.
            with connection.transaction():
                fail_bkash_checkout(
                    connection, tenant_id=principal.tenant_id,
                    session_id=reservation["session_id"], uncertain=True,
                )
            raise HTTPException(
                status_code=503,
                detail="bKash checkout outcome is uncertain; reconcile before retrying",
            ) from None

        try:
            with connection.transaction():
                complete_bkash_checkout(
                    connection,
                    tenant_id=principal.tenant_id,
                    session_id=reservation["session_id"],
                    provider_payment_id=checkout.payment_id,
                    checkout_url=checkout.checkout_url,
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        target_type, target_id, correlation_id, remote_ip, metadata
                    ) VALUES (
                        %s, %s, %s, 'operator',
                        'billing.payment_intent.bkash_checkout_created',
                        'bkash_checkout_session', %s, %s, %s,
                        jsonb_build_object(
                            'payment_intent_id', %s,
                            'provider', 'bkash',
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
        except Exception:  # noqa: BLE001 - provider payment exists; preserve its ID for Query reconciliation.
            try:
                with connection.transaction():
                    fail_bkash_checkout(
                        connection, tenant_id=principal.tenant_id,
                        session_id=reservation["session_id"], uncertain=True,
                        provider_payment_id=checkout.payment_id,
                        checkout_url=checkout.checkout_url,
                    )
            except Exception:  # noqa: BLE001 - expired creation lease remains a reconciliation stop.
                pass
            raise HTTPException(
                status_code=503,
                detail="bKash payment was created but could not be safely recorded; reconcile before retrying",
            ) from None
        return JSONResponse(
            status_code=201,
            content={
                "status": "created",
                "payment_intent_id": normalized_intent_id,
                "checkout_url": checkout.checkout_url,
                "duplicate": False,
            },
        )

    @router.get("/payments/bkash/callback/{account_key}")
    async def receive_bkash_callback(
        account_key: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
    ):
        _enforce_gateway_webhook_rate_limit(
            connection, request=request, provider="bkash", account_key=account_key,
        )
        if len(request.url.query) > 4096 or len(request.query_params) > 32:
            raise HTTPException(status_code=400, detail="bKash callback query is invalid")
        for key in ("paymentID", "paymentId", "status"):
            if len(request.query_params.getlist(key)) > 1:
                raise HTTPException(status_code=400, detail="bKash callback contains duplicate fields")
        payment_id_values = request.query_params.getlist("paymentID")
        payment_id_alias_values = request.query_params.getlist("paymentId")
        if payment_id_values and payment_id_alias_values:
            raise HTTPException(status_code=400, detail="bKash callback payment ID is ambiguous")
        payment_values = payment_id_values or payment_id_alias_values
        callback_status = request.query_params.get("status", "")
        if (
            len(payment_values) != 1 or not payment_values[0]
            or len(payment_values[0]) > 128
            or callback_status not in {"success", "failure", "cancel", "cancelled"}
        ):
            raise HTTPException(status_code=400, detail="bKash callback is incomplete")
        provider_payment_id = payment_values[0]

        with connection.transaction():
            account = resolve_active_payment_gateway_credential(
                connection, provider="bkash", account_key=account_key,
            )
            if account is None:
                raise HTTPException(status_code=404, detail="bKash merchant account is not configured")
            row = connection.execute(
                """
                SELECT intent.id, intent.provider, intent.gateway_account_key,
                       intent.provider_order_reference, intent.amount, intent.currency,
                       intent.expires_at, checkout.id, checkout.status,
                       checkout.provider_payment_id, checkout.credential_version,
                       checkout.subscriber_contact_version
                  FROM payment_intents intent
                  JOIN bkash_checkout_sessions checkout
                    ON checkout.tenant_id = intent.tenant_id
                   AND checkout.payment_intent_id = intent.id
                 WHERE intent.tenant_id = %s
                   AND intent.provider = 'bkash'
                   AND intent.gateway_account_key = %s
                   AND checkout.provider_payment_id = %s
                """,
                (account["tenant_id"], account_key, provider_payment_id),
            ).fetchone()
        try:
            credentials = credentials_for(account)
            client = provider_client(credentials)
        except Exception:  # noqa: BLE001 - never disclose KMS or merchant credential details.
            raise HTTPException(status_code=503, detail="bKash reconciliation service is unavailable") from None
        if row is None:
            raise HTTPException(status_code=404, detail="bKash payment session not found")
        (
            intent_id, provider, bound_account, order_reference, amount, currency,
            expires_at, checkout_session_id, checkout_status, stored_payment_id,
            checkout_credential_version, _contact_version,
        ) = row
        if (
            checkout_status not in {"created", "unknown", "completed"}
            or stored_payment_id != provider_payment_id
            or bound_account != account_key
            or checkout_credential_version != account["credential_version"]
        ):
            raise HTTPException(status_code=409, detail="bKash payment session binding mismatch")

        intent = GatewayPaymentIntent(
            intent_id=str(intent_id),
            tenant_id=str(account["tenant_id"]),
            provider=provider,
            account_key=bound_account,
            order_reference=order_reference,
            amount=amount,
            currency=currency,
            expires_at=expires_at,
            environment=credentials.environment,
        )
        try:
            token = access_token(connection, account, credentials, client)
            if callback_status == "success":
                try:
                    client.execute_payment(token=token, payment_id=provider_payment_id)
                except (BkashError, BkashUnavailable):
                    # Execute may have succeeded remotely despite a timeout or lost response.
                    pass
            provider_status = client.query_payment(token=token, payment_id=provider_payment_id)
        except BkashUnavailable:
            raise HTTPException(
                status_code=503,
                detail="bKash payment status is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        except BkashError:
            raise HTTPException(status_code=409, detail="bKash payment could not be reconciled") from None
        except Exception:  # noqa: BLE001 - do not disclose KMS or credential errors.
            raise HTTPException(status_code=503, detail="bKash reconciliation service is unavailable") from None

        if provider_status.get("transactionStatus") != "Completed":
            return JSONResponse(
                status_code=202,
                content={"outcome": "pending", "payment_intent_id": str(intent_id)},
            )
        try:
            verified_event = client.reconcile_completed_payment(
                payment_id=provider_payment_id,
                provider_status=provider_status,
                intent=intent,
            )
            with connection.transaction():
                result = process_verified_gateway_event(
                    connection,
                    tenant_id=str(account["tenant_id"]),
                    provider="bkash",
                    gateway_account_key=account_key,
                    event=verified_event,
                )
                mark_bkash_checkout_completed(
                    connection, tenant_id=str(account["tenant_id"]),
                    session_id=str(checkout_session_id),
                )
        except LookupError:
            raise HTTPException(status_code=404, detail="bKash payment intent not found") from None
        except (BkashError, ValueError, psycopg.IntegrityError):
            raise HTTPException(
                status_code=409,
                detail="bKash settlement evidence conflicts with the stored payment intent",
            ) from None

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

    return router
