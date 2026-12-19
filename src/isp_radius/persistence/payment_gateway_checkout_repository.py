"""Durable one-time SSLCommerz hosted checkout session lifecycle."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg

_CHECKOUT_LEASE = timedelta(seconds=30)


def reserve_sslcommerz_checkout(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    intent_id: str,
    actor_user_id: str,
    credential_version: int,
    customer_data_digest: str,
    subscriber_contact_version: int,
) -> dict[str, object]:
    """Reserve exactly one provider session for a pending tenant-owned intent."""
    tenant, intent, actor = str(UUID(tenant_id)), str(UUID(intent_id)), str(UUID(actor_user_id))
    if len(customer_data_digest) != 64 or any(
        char not in "0123456789abcdef" for char in customer_data_digest
    ):
        raise ValueError("customer data digest is invalid")

    row = connection.execute(
        """
        SELECT intent.id, intent.subscriber_id, intent.provider,
               intent.gateway_account_key, intent.provider_order_reference,
               intent.amount, intent.currency, intent.status, intent.expires_at,
               subscriber.full_name, account.active_credential_version
          FROM payment_intents intent
          JOIN subscribers subscriber
            ON subscriber.tenant_id = intent.tenant_id
           AND subscriber.id = intent.subscriber_id
          JOIN payment_gateway_accounts account
            ON account.tenant_id = intent.tenant_id
           AND account.provider = intent.provider
           AND account.account_key = intent.gateway_account_key
           AND account.status = 'active'
         WHERE intent.tenant_id = %s AND intent.id = %s
         FOR UPDATE OF intent, account
        """,
        (tenant, intent),
    ).fetchone()
    if row is None:
        raise LookupError("payment intent not found")
    (
        _intent_id, subscriber_id, provider, account_key, order_reference,
        amount, currency, intent_status, expires_at, customer_name,
        active_credential_version,
    ) = row
    if provider != "sslcommerz":
        raise ValueError("payment intent is not an SSLCommerz intent")
    if active_credential_version != credential_version:
        raise ValueError("SSLCommerz merchant credentials changed; retry with the active version")
    if intent_status != "pending":
        raise ValueError("payment intent is not pending")
    if (
        not isinstance(customer_name, str)
        or not 1 <= len(customer_name.strip()) <= 100
    ):
        raise ValueError("subscriber name is not valid for SSLCommerz checkout")
    now = datetime.now(UTC)
    if expires_at <= now:
        raise ValueError("payment intent has expired")

    contact = connection.execute(
        """
        SELECT contact_version, email_verified_at, phone_verified_at
          FROM subscriber_contact_profiles
         WHERE tenant_id = %s AND subscriber_id = %s
         FOR UPDATE
        """,
        (tenant, subscriber_id),
    ).fetchone()
    if (
        contact is None
        or contact[1] is None
        or contact[2] is None
        or int(contact[0]) != subscriber_contact_version
    ):
        raise ValueError("subscriber contact details are missing, unverified or have changed")

    existing = connection.execute(
        """
        SELECT id, status, customer_data_digest, provider_session_key,
               checkout_url, lease_expires_at, subscriber_contact_version
          FROM payment_gateway_checkout_sessions
         WHERE tenant_id = %s AND payment_intent_id = %s
         FOR UPDATE
        """,
        (tenant, intent),
    ).fetchone()
    if existing is not None:
        (
            session_id, status, digest, session_key, checkout_url,
            lease_expires_at, existing_contact_version,
        ) = existing
        if existing_contact_version != subscriber_contact_version:
            raise ValueError("checkout session belongs to a different subscriber contact version")
        if digest != customer_data_digest:
            raise ValueError(
                "checkout intent was already used with different customer contact data"
            )
        if status == "created":
            return {
                "status": status,
                "session_id": str(session_id),
                "session_key": session_key,
                "checkout_url": checkout_url,
                "intent_id": intent,
                "subscriber_id": str(subscriber_id),
                "subscriber_contact_version": subscriber_contact_version,
                "customer_name": customer_name,
                "amount": amount,
                "currency": currency,
                "account_key": account_key,
                "order_reference": order_reference,
                "duplicate": True,
            }
        if status == "creating" and lease_expires_at <= now:
            connection.execute(
                """
                UPDATE payment_gateway_checkout_sessions
                   SET status = 'unknown', lease_expires_at = NULL,
                       completed_at = now()
                 WHERE tenant_id = %s AND id = %s AND status = 'creating'
                """,
                (tenant, session_id),
            )
            status = "unknown"
        return {
            "status": status,
            "session_id": str(session_id),
            "intent_id": intent,
            "duplicate": True,
        }

    session_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO payment_gateway_checkout_sessions (
            id, tenant_id, payment_intent_id, provider, gateway_account_key,
            credential_version, status, customer_data_digest,
            subscriber_contact_version, lease_expires_at, created_by
        ) VALUES (%s, %s, %s, 'sslcommerz', %s, %s, 'creating', %s, %s, %s, %s)
        """,
        (
            session_id, tenant, intent, account_key, credential_version,
            customer_data_digest, subscriber_contact_version, now + _CHECKOUT_LEASE, actor,
        ),
    )
    return {
        "status": "creating",
        "session_id": session_id,
        "intent_id": intent,
        "subscriber_id": str(subscriber_id),
        "subscriber_contact_version": subscriber_contact_version,
        "customer_name": customer_name,
        "amount": amount,
        "currency": currency,
        "account_key": account_key,
        "order_reference": order_reference,
        "duplicate": False,
    }


def complete_sslcommerz_checkout(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    session_id: str,
    provider_session_key: str,
    checkout_url: str,
) -> None:
    tenant, session = str(UUID(tenant_id)), str(UUID(session_id))
    cursor = connection.execute(
        """
        UPDATE payment_gateway_checkout_sessions
           SET status = 'created', provider_session_key = %s,
               checkout_url = %s, lease_expires_at = NULL, completed_at = now()
         WHERE tenant_id = %s AND id = %s AND status = 'creating'
        """,
        (provider_session_key, checkout_url, tenant, session),
    )
    if cursor.rowcount != 1:
        raise ValueError("checkout reservation is no longer active")


def fail_sslcommerz_checkout(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    session_id: str,
    uncertain: bool,
) -> None:
    tenant, session = str(UUID(tenant_id)), str(UUID(session_id))
    status = "unknown" if uncertain else "failed"
    connection.execute(
        """
        UPDATE payment_gateway_checkout_sessions
           SET status = %s, lease_expires_at = NULL, completed_at = now()
         WHERE tenant_id = %s AND id = %s AND status = 'creating'
        """,
        (status, tenant, session),
    )
