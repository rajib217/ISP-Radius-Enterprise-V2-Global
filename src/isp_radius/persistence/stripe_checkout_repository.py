"""Durable one-time Stripe hosted checkout session lifecycle."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg

_CHECKOUT_LEASE = timedelta(seconds=30)
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_SESSION_ID = re.compile(r"^cs_(test|live)_[A-Za-z0-9]+$")
_CHECKOUT_URL = re.compile(r"^https://checkout\.stripe\.com/[^\s]{1,2000}$")


def reserve_stripe_checkout(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    intent_id: str,
    actor_user_id: str,
    credential_version: int,
    customer_data_digest: str,
    subscriber_contact_version: int,
) -> dict[str, object]:
    """Reserve one Stripe session for a pending tenant-owned intent."""
    tenant, intent, actor = str(UUID(tenant_id)), str(UUID(intent_id)), str(UUID(actor_user_id))
    if not _DIGEST.fullmatch(customer_data_digest):
        raise ValueError("customer data digest is invalid")
    if not 1 <= credential_version <= 2_147_483_647:
        raise ValueError("Stripe credential version is invalid")
    if not 1 <= subscriber_contact_version <= 2_147_483_647:
        raise ValueError("subscriber contact version is invalid")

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
    if provider != "stripe":
        raise ValueError("payment intent is not a Stripe intent")
    if active_credential_version != credential_version:
        raise ValueError("Stripe merchant credentials changed; retry with the active version")
    if intent_status != "pending":
        raise ValueError("payment intent is not pending")
    if not isinstance(customer_name, str) or not 1 <= len(customer_name.strip()) <= 100:
        raise ValueError("subscriber name is not valid for Stripe checkout")
    now = datetime.now(UTC)
    if expires_at <= now:
        raise ValueError("payment intent has expired")
    remaining = expires_at - now
    if remaining < timedelta(minutes=31) or remaining > timedelta(hours=24):
        raise ValueError(
            "Stripe Checkout requires payment intent expiry between 31 minutes and 24 hours"
        )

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
        raise ValueError("subscriber contacts are missing, unverified or have changed")

    existing = connection.execute(
        """
        SELECT id, status, customer_data_digest, provider_session_id,
               checkout_url, lease_expires_at, subscriber_contact_version
          FROM stripe_checkout_sessions
         WHERE tenant_id = %s AND payment_intent_id = %s
         FOR UPDATE
        """,
        (tenant, intent),
    ).fetchone()
    if existing is not None:
        (
            session_id, status, digest, provider_session_id, checkout_url,
            lease_expires_at, existing_contact_version,
        ) = existing
        if existing_contact_version != subscriber_contact_version:
            raise ValueError("Stripe checkout belongs to a different subscriber contact version")
        if digest != customer_data_digest:
            raise ValueError("Stripe checkout intent was already used with different contact data")
        if status == "created":
            return {
                "status": status,
                "session_id": str(session_id),
                "provider_session_id": provider_session_id,
                "checkout_url": checkout_url,
                "intent_id": intent,
                "subscriber_id": str(subscriber_id),
                "subscriber_contact_version": subscriber_contact_version,
                "customer_name": customer_name,
                "amount": amount,
                "currency": currency,
                "expires_at": expires_at,
                "account_key": account_key,
                "order_reference": order_reference,
                "duplicate": True,
            }
        if status == "creating" and lease_expires_at <= now:
            connection.execute(
                """
                UPDATE stripe_checkout_sessions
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
        INSERT INTO stripe_checkout_sessions (
            id, tenant_id, payment_intent_id, gateway_account_key,
            credential_version, subscriber_contact_version,
            customer_data_digest, status, lease_expires_at, created_by
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'creating', %s, %s)
        """,
        (
            session_id, tenant, intent, account_key, credential_version,
            subscriber_contact_version, customer_data_digest,
            now + _CHECKOUT_LEASE, actor,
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
        "expires_at": expires_at,
        "account_key": account_key,
        "order_reference": order_reference,
        "duplicate": False,
    }


def complete_stripe_checkout(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    session_id: str,
    provider_session_id: str,
    checkout_url: str,
) -> None:
    if not isinstance(provider_session_id, str) or not _SESSION_ID.fullmatch(provider_session_id):
        raise ValueError("Stripe Checkout Session ID is invalid")
    if not isinstance(checkout_url, str) or not _CHECKOUT_URL.fullmatch(checkout_url):
        raise ValueError("Stripe Checkout URL is invalid")
    tenant, session = str(UUID(tenant_id)), str(UUID(session_id))
    cursor = connection.execute(
        """
        UPDATE stripe_checkout_sessions
           SET status = 'created', provider_session_id = %s,
               checkout_url = %s, lease_expires_at = NULL, completed_at = now()
         WHERE tenant_id = %s AND id = %s AND status = 'creating'
        """,
        (provider_session_id, checkout_url, tenant, session),
    )
    if cursor.rowcount != 1:
        raise ValueError("Stripe checkout reservation is no longer active")


def fail_stripe_checkout(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    session_id: str,
    uncertain: bool,
) -> None:
    tenant, session = str(UUID(tenant_id)), str(UUID(session_id))
    status = "unknown" if uncertain else "failed"
    cursor = connection.execute(
        """
        UPDATE stripe_checkout_sessions
           SET status = %s, lease_expires_at = NULL, completed_at = now()
         WHERE tenant_id = %s AND id = %s AND status = 'creating'
        """,
        (status, tenant, session),
    )
    if cursor.rowcount != 1:
        raise ValueError("Stripe checkout reservation is no longer active")
