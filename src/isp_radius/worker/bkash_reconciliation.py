"""Server-owned bKash Tokenized Checkout reconciliation adapter.

Only the authoritative bKash Query Payment API can produce settlement evidence.
Browser redirects and callback parameters are never treated as payment confirmation.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from decimal import Decimal

import psycopg
from psycopg_pool import ConnectionPool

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
    get_bkash_access_token,
    mark_bkash_checkout_completed,
)
from isp_radius.security.payment_gateway_credentials import (
    EncryptedGatewayCredentials,
    decrypt_gateway_credentials,
)


def create_bkash_reconciler(
    *,
    pool: ConnectionPool,
    credential_key_provider_factory: Callable | None = None,
    client_factory: Callable | None = None,
) -> Callable[[dict[str, object]], dict[str, str]]:
    """Build a reconciler scoped to one tenant, intent and active merchant account."""

    def reconcile(job: dict[str, object]) -> dict[str, str]:
        if job.get("provider") != "bkash":
            return {"outcome": "unsupported", "error_code": "provider_not_supported"}

        tenant_id = str(job["tenant_id"])
        intent_id = str(job["intent_id"])
        account_key = str(job["account_key"])

        with pool.connection() as connection:
            row = connection.execute(
                """
                SELECT intent.provider, intent.gateway_account_key,
                       intent.provider_order_reference, intent.amount, intent.currency,
                       intent.expires_at, intent.status, checkout.id, checkout.status,
                       checkout.provider_payment_id, checkout.gateway_account_key,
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
                  LEFT JOIN bkash_checkout_sessions checkout
                    ON checkout.tenant_id = intent.tenant_id
                   AND checkout.payment_intent_id = intent.id
                 WHERE intent.tenant_id = %s AND intent.id = %s
                   AND account.provider = 'bkash'
                   AND account.account_key = %s
                """,
                (tenant_id, intent_id, account_key),
            ).fetchone()

        if row is None:
            return {"outcome": "review_required", "error_code": "intent_or_merchant_not_found"}
        (
            provider, intent_account_key, order_reference, amount, currency,
            expires_at, intent_status, checkout_session_id, checkout_status,
            provider_payment_id, checkout_account_key, checkout_credential_version,
            active_version, credential_version, ciphertext, nonce,
            wrapped_data_key, kms_key_version,
        ) = row
        if (
            provider != "bkash"
            or intent_account_key != account_key
            or intent_status not in {"pending", "confirmed"}
            or active_version != credential_version
        ):
            return {"outcome": "review_required", "error_code": "intent_binding_mismatch"}
        if checkout_status is None:
            return {
                "outcome": "unknown",
                "error_code": "bkash_checkout_session_missing",
                "provider_status": "MISSING",
            }
        if checkout_status == "failed":
            return {"outcome": "failed", "provider_status": "CHECKOUT_FAILED"}
        if (
            checkout_account_key != account_key
            or checkout_credential_version != active_version
        ):
            return {"outcome": "review_required", "error_code": "checkout_binding_mismatch"}
        if checkout_status == "creating":
            return {"outcome": "unknown", "provider_status": "CHECKOUT_CREATING"}
        if not isinstance(provider_payment_id, str) or not provider_payment_id:
            return {
                "outcome": "unknown",
                "error_code": "bkash_provider_payment_id_missing",
                "provider_status": "PAYMENT_ID_UNAVAILABLE",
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
                provider="bkash",
                account_key=account_key,
                credential_version=int(credential_version),
                key_provider=key_provider,
            )
            required = {"app_key", "app_secret", "username", "password", "environment"}
            if not required.issubset(values) or set(values) - required - {"merchant_association_info"}:
                return {"outcome": "review_required", "error_code": "merchant_credentials_invalid"}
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
                return {"outcome": "unsupported", "error_code": "live_processing_disabled"}
            intent = GatewayPaymentIntent(
                intent_id=intent_id,
                tenant_id=tenant_id,
                provider="bkash",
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
                else BkashTokenizedCheckoutClient(credentials)
            )
            with pool.connection() as token_connection:
                token = get_bkash_access_token(
                    token_connection,
                    account={
                        "tenant_id": tenant_id,
                        "account_key": account_key,
                        "credential_version": int(credential_version),
                    },
                    credentials=credentials,
                    client=client,
                    key_provider=key_provider,
                )
            provider_status = client.query_payment(
                token=token,
                payment_id=provider_payment_id,
            )
            transaction_status = provider_status.get("transactionStatus")
            if transaction_status in {"Initiated", "InProgress"}:
                return {
                    "outcome": "pending",
                    "provider_status": str(transaction_status),
                }
            if transaction_status in {"Failed", "Cancelled"}:
                return {
                    "outcome": "failed",
                    "provider_status": str(transaction_status),
                }
            if transaction_status != "Completed":
                return {
                    "outcome": "review_required",
                    "error_code": "bkash_transaction_status_unknown",
                }
            event = client.reconcile_completed_payment(
                payment_id=provider_payment_id,
                provider_status=provider_status,
                intent=intent,
            )
        except BkashUnavailable:
            return {"outcome": "provider_unavailable", "error_code": "provider_unavailable"}
        except BkashRejected:
            return {"outcome": "review_required", "error_code": "provider_query_rejected"}
        except (BkashError, ValueError):
            return {"outcome": "review_required", "error_code": "provider_evidence_invalid"}

        try:
            with pool.connection() as connection, connection.transaction():
                result = process_verified_gateway_event(
                    connection,
                    tenant_id=tenant_id,
                    provider="bkash",
                    gateway_account_key=account_key,
                    event=event,
                )
                if result.get("outcome") == "confirmed":
                    mark_bkash_checkout_completed(
                        connection,
                        tenant_id=tenant_id,
                        session_id=str(checkout_session_id),
                    )
        except (ValueError, LookupError, psycopg.IntegrityError):
            return {
                "outcome": "review_required",
                "error_code": "canonical_payment_rejected",
            }

        if result.get("outcome") == "confirmed":
            return {
                "outcome": "confirmed",
                "provider_status": "Completed",
                "correlation_id": event.event_id,
            }
        if result.get("outcome") == "pending":
            return {"outcome": "pending", "provider_status": "pending"}
        return {
            "outcome": "review_required",
            "error_code": "canonical_payment_rejected",
            "provider_status": "Completed",
        }

    return reconcile
