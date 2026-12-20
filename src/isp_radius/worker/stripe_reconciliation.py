"""Server-owned Stripe Checkout reconciliation adapter.

The adapter retrieves the durable Checkout Session, PaymentIntent and Charge
from Stripe and only hands exact settlement evidence to the canonical processor.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from decimal import Decimal

import psycopg
from psycopg_pool import ConnectionPool

from isp_radius.billing.payment_gateway_lifecycle import GatewayPaymentIntent
from isp_radius.billing.payments import process_verified_gateway_event
from isp_radius.billing.stripe import (
    StripeCredentials,
    StripeError,
    StripeUnavailable,
    StripeCheckoutClient,
)
from isp_radius.security.payment_gateway_credentials import (
    EncryptedGatewayCredentials,
    decrypt_gateway_credentials,
)


def create_stripe_reconciler(
    *,
    pool: ConnectionPool,
    credential_key_provider_factory: Callable | None = None,
    client_factory: Callable | None = None,
) -> Callable[[dict[str, object]], dict[str, str]]:
    """Build a Stripe reconciler using only the exact active tenant merchant account."""

    def reconcile(job: dict[str, object]) -> dict[str, str]:
        if job.get("provider") != "stripe":
            return {"outcome": "unsupported", "error_code": "provider_not_supported"}

        tenant_id = str(job["tenant_id"])
        intent_id = str(job["intent_id"])
        account_key = str(job["account_key"])

        with pool.connection() as connection:
            row = connection.execute(
                """
                SELECT intent.provider, intent.gateway_account_key,
                       intent.provider_order_reference, intent.amount, intent.currency,
                       intent.expires_at, intent.status, checkout.status,
                       checkout.provider_session_id, checkout.gateway_account_key,
                       checkout.credential_version, account.active_credential_version,
                       credential.credential_version,
                       credential.ciphertext, credential.nonce,
                       credential.wrapped_data_key, credential.kms_key_version
                  FROM payment_intents intent
                  JOIN payment_gateway_accounts account
                    ON account.tenant_id = intent.tenant_id
                   AND account.provider = intent.provider
                   AND account.account_key = intent.gateway_account_key
                   AND account.status = 'active'
                  JOIN payment_gateway_credential_versions credential
                    ON credential.tenant_id = account.tenant_id
                   AND credential.provider = account.provider
                   AND credential.account_key = account.account_key
                   AND credential.credential_version = account.active_credential_version
                  LEFT JOIN stripe_checkout_sessions checkout
                    ON checkout.tenant_id = intent.tenant_id
                   AND checkout.payment_intent_id = intent.id
                 WHERE intent.tenant_id = %s AND intent.id = %s
                   AND account.provider = 'stripe'
                   AND account.account_key = %s
                """,
                (tenant_id, intent_id, account_key),
            ).fetchone()

        if row is None:
            return {"outcome": "review_required", "error_code": "intent_or_merchant_not_found"}
        (
            provider, intent_account_key, order_reference, amount, currency,
            expires_at, intent_status, checkout_status, provider_session_id,
            checkout_account_key, checkout_credential_version,
            active_version, credential_version, ciphertext, nonce,
            wrapped_data_key, kms_key_version,
        ) = row
        if (
            provider != "stripe"
            or intent_account_key != account_key
            or intent_status not in {"pending", "confirmed"}
            or active_version != credential_version
        ):
            return {"outcome": "review_required", "error_code": "intent_binding_mismatch"}
        if checkout_status is None:
            return {
                "outcome": "unknown",
                "error_code": "stripe_checkout_session_missing",
                "provider_status": "MISSING",
            }
        if checkout_status == "failed":
            return {"outcome": "failed", "provider_status": "CHECKOUT_FAILED"}
        if (
            checkout_account_key != account_key
            or checkout_credential_version != active_version
        ):
            return {"outcome": "review_required", "error_code": "checkout_binding_mismatch"}
        if checkout_status != "created" or not isinstance(provider_session_id, str):
            return {
                "outcome": "unknown",
                "error_code": "stripe_checkout_session_not_ready",
                "provider_status": str(checkout_status),
            }

        if credential_key_provider_factory is None:
            from isp_radius.security.aws_kms import payment_gateway_credential_key_provider

            key_provider = payment_gateway_credential_key_provider()
        else:
            key_provider = credential_key_provider_factory()

        try:
            values = decrypt_gateway_credentials(
                EncryptedGatewayCredentials(
                    ciphertext=bytes(ciphertext),
                    nonce=bytes(nonce),
                    wrapped_data_key=bytes(wrapped_data_key),
                    key_version=str(kms_key_version),
                ),
                tenant_id=tenant_id,
                provider="stripe",
                account_key=account_key,
                credential_version=int(credential_version),
                key_provider=key_provider,
            )
            if set(values) != {"secret_key", "webhook_signing_secret", "environment"}:
                return {"outcome": "review_required", "error_code": "merchant_credentials_invalid"}
            credentials = StripeCredentials(
                secret_key=values["secret_key"],
                webhook_signing_secret=values["webhook_signing_secret"],
                environment=values["environment"],
            )
            if (
                credentials.environment == "live"
                and os.environ.get("STRIPE_LIVE_ENABLED", "false").strip().lower() != "true"
            ):
                return {"outcome": "unsupported", "error_code": "live_processing_disabled"}
            intent = GatewayPaymentIntent(
                intent_id=intent_id,
                tenant_id=tenant_id,
                provider="stripe",
                account_key=account_key,
                order_reference=str(order_reference),
                amount=amount if isinstance(amount, Decimal) else Decimal(str(amount)),
                currency=str(currency),
                expires_at=expires_at,
                environment=credentials.environment,
            )
            client = (
                client_factory(credentials)
                if client_factory is not None
                else StripeCheckoutClient(credentials)
            )
            event = client.reconcile_checkout_session(
                session_id=provider_session_id,
                intent=intent,
            )
        except StripeUnavailable:
            return {"outcome": "provider_unavailable", "error_code": "provider_unavailable"}
        except (StripeError, ValueError):
            return {"outcome": "review_required", "error_code": "provider_evidence_invalid"}

        if event is None:
            return {
                "outcome": "pending",
                "provider_status": "CHECKOUT_NOT_PAID_OR_NOT_SETTLED",
            }

        try:
            with pool.connection() as connection, connection.transaction():
                result = process_verified_gateway_event(
                    connection,
                    tenant_id=tenant_id,
                    provider="stripe",
                    gateway_account_key=account_key,
                    event=event,
                )
        except (ValueError, LookupError, psycopg.IntegrityError):
            return {
                "outcome": "review_required",
                "error_code": "canonical_payment_rejected",
            }

        if result.get("outcome") == "confirmed":
            return {
                "outcome": "confirmed",
                "provider_status": "paid",
                "correlation_id": event.event_id,
            }
        if result.get("outcome") == "pending":
            return {"outcome": "pending", "provider_status": "pending"}
        return {
            "outcome": "review_required",
            "error_code": "canonical_payment_rejected",
            "provider_status": "paid",
        }

    return reconcile
