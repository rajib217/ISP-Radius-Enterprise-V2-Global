"""Dedicated SSLCommerz form-IPN intake with mandatory server-side validation."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request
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
from isp_radius.persistence.payment_gateway_credentials_repository import (
    resolve_active_payment_gateway_credential,
)
from isp_radius.security.payment_gateway_credentials import decrypt_gateway_credentials


def create_sslcommerz_webhook_router(
    *,
    database_dependency,
    credential_key_provider_factory: Callable | None = None,
    client_factory: Callable | None = None,
) -> APIRouter:
    """Register the provider-specific SSLCommerz IPN endpoint."""
    router = APIRouter()
    database_injection = Depends(database_dependency)

    def key_provider():
        if credential_key_provider_factory is not None:
            return credential_key_provider_factory()
        from isp_radius.security.aws_kms import payment_gateway_credential_key_provider

        return payment_gateway_credential_key_provider()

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
        raw_body = await request.body()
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

    return router
