"""Server-owned SSLCommerz transaction-query reconciliation adapter.

The adapter queries the merchant transaction ID from the locked payment intent,
then performs the provider's Order Validation API call before any confirmed event
can reach the canonical payment processor. It never trusts browser return data.
"""
from __future__ import annotations

import os
from collections.abc import Callable

import psycopg
from psycopg_pool import ConnectionPool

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
    parse_transaction_timestamp,
    validation_payload_digest,
)
from isp_radius.security.payment_gateway_credentials import (
    EncryptedGatewayCredentials,
    decrypt_gateway_credentials,
)


def create_sslcommerz_reconciler(
    *,
    pool: ConnectionPool,
    credential_key_provider_factory: Callable | None = None,
    client_factory: Callable | None = None,
) -> Callable[[dict[str, object]], dict[str, str]]:
    """Build an injectable reconciler using only server-owned merchant credentials."""

    def reconcile(job: dict[str, object]) -> dict[str, str]:
        if job.get("provider") != "sslcommerz":
            return {"outcome": "unsupported", "error_code": "provider_not_supported"}

        tenant_id = str(job["tenant_id"])
        intent_id = str(job["intent_id"])
        account_key = str(job["account_key"])

        with pool.connection() as connection:
            intent = connection.execute(
                """
                SELECT provider, gateway_account_key, provider_order_reference,
                       amount, currency
                  FROM payment_intents
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, intent_id),
            ).fetchone()
            credential_row = connection.execute(
                """
                SELECT account.tenant_id, credential.credential_version,
                       credential.ciphertext, credential.nonce,
                       credential.wrapped_data_key, credential.kms_key_version
                  FROM payment_gateway_accounts account
                  JOIN payment_gateway_credential_versions credential
                    ON credential.tenant_id = account.tenant_id
                   AND credential.provider = account.provider
                   AND credential.account_key = account.account_key
                   AND credential.credential_version = account.active_credential_version
                 WHERE account.tenant_id = %s AND account.provider = 'sslcommerz'
                   AND account.account_key = %s AND account.status = 'active'
                """,
                (tenant_id, account_key),
            ).fetchone()
            account = None if credential_row is None else {
                "tenant_id": str(credential_row[0]),
                "credential_version": int(credential_row[1]),
                "encrypted": EncryptedGatewayCredentials(
                    ciphertext=bytes(credential_row[2]),
                    nonce=bytes(credential_row[3]),
                    wrapped_data_key=bytes(credential_row[4]),
                    key_version=str(credential_row[5]),
                ),
            }

        if intent is None:
            return {"outcome": "review_required", "error_code": "intent_not_found"}
        if (
            intent[0] != "sslcommerz"
            or intent[1] != account_key
            or not isinstance(intent[2], str)
            or not 1 <= len(intent[2]) <= 30
        ):
            return {"outcome": "review_required", "error_code": "intent_binding_mismatch"}
        if account is None or account["tenant_id"] != tenant_id:
            return {"outcome": "review_required", "error_code": "merchant_account_unavailable"}

        if credential_key_provider_factory is None:
            from isp_radius.security.aws_kms import payment_gateway_credential_key_provider

            key_provider = payment_gateway_credential_key_provider()
        else:
            key_provider = credential_key_provider_factory()

        try:
            credentials = decrypt_gateway_credentials(
                account["encrypted"],
                tenant_id=tenant_id,
                provider="sslcommerz",
                account_key=account_key,
                credential_version=account["credential_version"],
                key_provider=key_provider,
            )
            if set(credentials) != {"store_id", "store_passwd", "environment"}:
                return {"outcome": "review_required", "error_code": "merchant_credentials_invalid"}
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
                return {"outcome": "unsupported", "error_code": "live_processing_disabled"}
            client = (
                client_factory(ssl_credentials)
                if client_factory is not None
                else SSLCommerzV4Client(ssl_credentials)
            )
            query_records = client.query_transaction(transaction_id=intent[2])
        except SSLCommerzUnavailable:
            return {"outcome": "provider_unavailable", "error_code": "provider_unavailable"}
        except (SSLCommerzError, ValueError):
            return {"outcome": "review_required", "error_code": "provider_response_invalid"}

        if not query_records:
            return {
                "outcome": "unknown",
                "error_code": "provider_transaction_not_found",
                "provider_status": "NOT_FOUND",
            }
        if len(query_records) != 1:
            return {
                "outcome": "review_required",
                "error_code": "provider_transaction_ambiguous",
                "provider_status": "MULTIPLE",
            }

        query_record = query_records[0]
        if query_record.transaction_id != intent[2]:
            return {"outcome": "review_required", "error_code": "provider_order_mismatch"}
        if query_record.status == "PENDING":
            return {"outcome": "pending", "provider_status": "PENDING"}
        if query_record.status == "FAILED":
            return {"outcome": "failed", "provider_status": "FAILED"}
        if query_record.status not in {"VALID", "VALIDATED"} or not query_record.validation_id:
            return {"outcome": "review_required", "error_code": "provider_status_unsupported"}

        try:
            validation = client.validate_notification(
                notification={
                    "status": "VALID",
                    "tran_id": intent[2],
                    "val_id": query_record.validation_id,
                }
            )
            if (
                validation.transaction_id != intent[2]
                or validation.validation_id != query_record.validation_id
                or validation.status not in {"VALID", "VALIDATED"}
            ):
                return {"outcome": "review_required", "error_code": "validation_identity_mismatch"}
            occurred_at = parse_transaction_timestamp(validation.transaction_at)
            digest = validation_payload_digest(validation, occurred_at=occurred_at)

            if validation.risk_level == 1:
                with pool.connection() as connection, connection.transaction():
                    record_gateway_risk_review(
                        connection,
                        tenant_id=tenant_id,
                        provider="sslcommerz",
                        gateway_account_key=account_key,
                        provider_order_reference=intent[2],
                        provider_validation_id=validation.validation_id,
                        external_transaction_id=validation.bank_transaction_id,
                        amount=validation.amount,
                        currency=validation.currency,
                        occurred_at=occurred_at,
                        payload_digest=digest,
                    )
                return {
                    "outcome": "review_required",
                    "error_code": "provider_risk_review_required",
                    "provider_status": query_record.status,
                    "correlation_id": validation.validation_id,
                }
            if validation.risk_level != 0:
                return {
                    "outcome": "review_required",
                    "error_code": "provider_risk_level_unsupported",
                    "provider_status": validation.status,
                }

            event = VerifiedGatewayEvent(
                event_id=validation.validation_id,
                order_reference=validation.transaction_id,
                external_transaction_id=validation.bank_transaction_id,
                status="confirmed",
                amount=validation.amount,
                currency=validation.currency,
                occurred_at=occurred_at,
                payload_digest=digest,
            )
            with pool.connection() as connection, connection.transaction():
                result = process_verified_gateway_event(
                    connection,
                    tenant_id=tenant_id,
                    provider="sslcommerz",
                    gateway_account_key=account_key,
                    event=event,
                )
        except SSLCommerzUnavailable:
            return {"outcome": "provider_unavailable", "error_code": "provider_unavailable"}
        except (SSLCommerzError, ValueError, LookupError, psycopg.IntegrityError):
            return {
                "outcome": "review_required",
                "error_code": "provider_evidence_mismatch",
                "provider_status": validation.status,
            }

        if result.get("outcome") == "confirmed":
            return {
                "outcome": "confirmed",
                "provider_status": validation.status,
                "correlation_id": validation.validation_id,
            }
        if result.get("outcome") == "pending":
            return {"outcome": "pending", "provider_status": validation.status}
        return {
            "outcome": "review_required",
            "error_code": "canonical_payment_rejected",
            "provider_status": validation.status,
        }

    return reconcile
