"""Durable tenant-scoped bKash checkout reservations and encrypted token cache."""
from __future__ import annotations

import re
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

import psycopg

from isp_radius.billing.bkash import (
    BkashError,
    BkashToken,
    BkashTokenizedCheckoutClient,
    BkashUnavailable,
)
from isp_radius.persistence.payment_gateway_credentials_repository import (
    resolve_active_payment_gateway_credential,
)
from isp_radius.security.payment_gateway_credentials import (
    EncryptedGatewayCredentials,
    decrypt_gateway_credentials,
    encrypt_gateway_credentials,
)

_CHECKOUT_LEASE = timedelta(seconds=90)
_TOKEN_LEASE = timedelta(seconds=60)
_TOKEN_SKEW = timedelta(seconds=60)
_BKASH_INVOICE_REFERENCE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")


def reserve_bkash_checkout(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    intent_id: str,
    actor_user_id: str,
    credential_version: int,
    customer_data_digest: str,
    subscriber_contact_version: int,
) -> dict[str, object]:
    tenant, intent, actor = str(UUID(tenant_id)), str(UUID(intent_id)), str(UUID(actor_user_id))
    if len(customer_data_digest) != 64 or any(c not in "0123456789abcdef" for c in customer_data_digest):
        raise ValueError("bKash customer-data digest is invalid")
    if not 1 <= credential_version <= 2_147_483_647:
        raise ValueError("bKash credential version is invalid")
    if not 1 <= subscriber_contact_version <= 2_147_483_647:
        raise ValueError("bKash subscriber contact version is invalid")

    row = connection.execute(
        """
        SELECT intent.id, intent.subscriber_id, intent.provider,
               intent.gateway_account_key, intent.provider_order_reference,
               intent.amount, intent.currency, intent.status, intent.expires_at,
               account.active_credential_version
          FROM payment_intents intent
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
        amount, currency, intent_status, expires_at, active_version,
    ) = row
    if provider != "bkash" or currency != "BDT":
        raise ValueError("payment intent is not a BDT bKash intent")
    if not isinstance(order_reference, str) or not _BKASH_INVOICE_REFERENCE.fullmatch(order_reference):
        raise ValueError("bKash order reference must be 1-32 safe invoice characters")
    try:
        normalized_amount = Decimal(amount)
        if (
            not normalized_amount.is_finite() or normalized_amount <= 0
            or normalized_amount.quantize(Decimal("0.01")) != normalized_amount
        ):
            raise ValueError("bKash amount must be positive BDT with at most two decimals")
    except (InvalidOperation, TypeError, ValueError) as exc:
        if isinstance(exc, ValueError) and str(exc).startswith("bKash amount"):
            raise
        raise ValueError("bKash amount must be positive BDT with at most two decimals") from None
    if active_version != credential_version:
        raise ValueError("bKash merchant credentials changed")
    if intent_status != "pending" or expires_at <= datetime.now(UTC):
        raise ValueError("bKash payment intent is not pending or has expired")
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
        contact is None or contact[1] is None or contact[2] is None
        or int(contact[0]) != subscriber_contact_version
    ):
        raise ValueError("bKash checkout requires current verified subscriber contacts")

    existing = connection.execute(
        """
        SELECT id, status, customer_data_digest, provider_payment_id,
               checkout_url, lease_expires_at, subscriber_contact_version
          FROM bkash_checkout_sessions
         WHERE tenant_id = %s AND payment_intent_id = %s
         FOR UPDATE
        """,
        (tenant, intent),
    ).fetchone()
    now = datetime.now(UTC)
    if existing is not None:
        (
            session_id, status, digest, payment_id, checkout_url,
            lease_expires_at, existing_contact_version,
        ) = existing
        if existing_contact_version != subscriber_contact_version or digest != customer_data_digest:
            raise ValueError("bKash checkout is bound to different subscriber contact data")
        if status == "created":
            return {
                "status": status, "session_id": str(session_id),
                "provider_payment_id": payment_id, "checkout_url": checkout_url,
                "intent_id": intent, "subscriber_id": str(subscriber_id),
                "subscriber_contact_version": subscriber_contact_version,
                "amount": amount, "currency": currency, "expires_at": expires_at,
                "account_key": account_key, "order_reference": order_reference,
                "duplicate": True,
            }
        if status == "creating" and lease_expires_at <= now:
            connection.execute(
                """
                UPDATE bkash_checkout_sessions
                   SET status = 'unknown', lease_expires_at = NULL, terminal_at = now()
                 WHERE tenant_id = %s AND id = %s AND status = 'creating'
                """,
                (tenant, session_id),
            )
            status = "unknown"
        return {"status": status, "session_id": str(session_id), "intent_id": intent, "duplicate": True}

    session_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO bkash_checkout_sessions (
            id, tenant_id, payment_intent_id, provider, gateway_account_key,
            credential_version, subscriber_contact_version, customer_data_digest,
            status, lease_expires_at, created_by
        ) VALUES (%s, %s, %s, 'bkash', %s, %s, %s, %s, 'creating', %s, %s)
        """,
        (
            session_id, tenant, intent, account_key, credential_version,
            subscriber_contact_version, customer_data_digest, now + _CHECKOUT_LEASE, actor,
        ),
    )
    return {
        "status": "creating", "session_id": session_id, "intent_id": intent,
        "subscriber_id": str(subscriber_id),
        "subscriber_contact_version": subscriber_contact_version,
        "amount": amount, "currency": currency, "expires_at": expires_at,
        "account_key": account_key, "order_reference": order_reference,
        "duplicate": False,
    }


def complete_bkash_checkout(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    session_id: str,
    provider_payment_id: str,
    checkout_url: str,
) -> None:
    tenant, session = str(UUID(tenant_id)), str(UUID(session_id))
    cursor = connection.execute(
        """
        UPDATE bkash_checkout_sessions
           SET status = 'created', provider_payment_id = %s,
               checkout_url = %s, lease_expires_at = NULL, terminal_at = now()
         WHERE tenant_id = %s AND id = %s AND status = 'creating'
           AND EXISTS (
               SELECT 1
                 FROM payment_gateway_accounts account
                WHERE account.tenant_id = bkash_checkout_sessions.tenant_id
                  AND account.provider = 'bkash'
                  AND account.account_key = bkash_checkout_sessions.gateway_account_key
                  AND account.status = 'active'
                  AND account.active_credential_version = bkash_checkout_sessions.credential_version
           )
        """,
        (provider_payment_id, checkout_url, tenant, session),
    )
    if cursor.rowcount != 1:
        raise ValueError("bKash checkout reservation is no longer active")


def fail_bkash_checkout(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    session_id: str,
    uncertain: bool,
    provider_payment_id: str | None = None,
    checkout_url: str | None = None,
) -> None:
    tenant, session = str(UUID(tenant_id)), str(UUID(session_id))
    if (provider_payment_id is None) != (checkout_url is None):
        raise ValueError("bKash uncertain checkout identity is incomplete")
    cursor = connection.execute(
        """
        UPDATE bkash_checkout_sessions
           SET status = %s, provider_payment_id = %s, checkout_url = %s,
               lease_expires_at = NULL, terminal_at = now()
         WHERE tenant_id = %s AND id = %s AND status = 'creating'
        """,
        (
            "unknown" if uncertain else "failed",
            provider_payment_id if uncertain else None,
            checkout_url if uncertain else None,
            tenant, session,
        ),
    )
    if cursor.rowcount != 1:
        raise ValueError("bKash checkout reservation is no longer active")


def mark_bkash_checkout_completed(
    connection: psycopg.Connection, *, tenant_id: str, session_id: str
) -> None:
    tenant, session = str(UUID(tenant_id)), str(UUID(session_id))
    connection.execute(
        """
        UPDATE bkash_checkout_sessions
           SET status = 'completed'
         WHERE tenant_id = %s AND id = %s
           AND status IN ('created', 'unknown')
           AND provider_payment_id IS NOT NULL
        """,
        (tenant, session),
    )


def _encrypted_from_row(row) -> EncryptedGatewayCredentials | None:
    if row[0] is None:
        return None
    return EncryptedGatewayCredentials(
        ciphertext=bytes(row[0]), nonce=bytes(row[1]),
        wrapped_data_key=bytes(row[2]), key_version=str(row[3]),
    )


def _token_from_encrypted(
    encrypted: EncryptedGatewayCredentials,
    *,
    tenant_id: str,
    account_key: str,
    credential_version: int,
    key_provider,
) -> BkashToken:
    values = decrypt_gateway_credentials(
        encrypted,
        tenant_id=tenant_id,
        provider="bkash",
        account_key=account_key,
        credential_version=credential_version,
        key_provider=key_provider,
    )
    if set(values) != {"access_token", "refresh_token", "access_expires_at", "refresh_expires_at"}:
        raise ValueError("bKash token cache fields are invalid")
    try:
        access_expiry = datetime.fromisoformat(values["access_expires_at"])
        refresh_expiry = datetime.fromisoformat(values["refresh_expires_at"])
    except ValueError:
        raise ValueError("bKash token cache expiry is invalid") from None
    return BkashToken(
        id_token=values["access_token"],
        refresh_token=values["refresh_token"],
        expires_at=access_expiry,
        refresh_expires_at=refresh_expiry,
    )


def get_bkash_access_token(
    connection: psycopg.Connection,
    *,
    account: dict[str, object],
    credentials,
    client: BkashTokenizedCheckoutClient,
    key_provider,
) -> BkashToken:
    """Use an encrypted cache and a session lock to serialize cross-worker refreshes."""
    tenant = str(UUID(str(account["tenant_id"])))
    account_key = str(account["account_key"])
    version = int(account["credential_version"])
    lease_id = str(uuid4())
    lock_key = f"bkash-token:{tenant}:{account_key}:{version}"
    lock_acquired = False
    try:
        # This is a session-level advisory lock, not a transaction-level lock:
        # it remains held while the provider call runs outside DB transactions.
        with connection.transaction():
            connection.execute("SET LOCAL lock_timeout = '60s'")
            connection.execute(
                "SELECT pg_advisory_lock(hashtextextended(%s, 0))",
                (lock_key,),
            )
            lock_acquired = True

        with connection.transaction():
            active = resolve_active_payment_gateway_credential(
                connection, provider="bkash", account_key=account_key,
            )
            if (
                active is None or str(active["tenant_id"]) != tenant
                or int(active["credential_version"]) != version
            ):
                raise ValueError("bKash token cache requires the active merchant credential version")
            row = connection.execute(
                """
                SELECT ciphertext, nonce, wrapped_data_key, kms_key_version,
                       access_expires_at, refresh_expires_at
                  FROM bkash_token_cache
                 WHERE tenant_id = %s AND gateway_account_key = %s
                   AND credential_version = %s
                 FOR UPDATE
                """,
                (tenant, account_key, version),
            ).fetchone()
            now = datetime.now(UTC)
            cached = _encrypted_from_row(row) if row is not None else None
            if (
                cached is not None and row[4] is not None
                and row[4] > now + _TOKEN_SKEW
            ):
                lease_claimed = False
            else:
                if row is None:
                    connection.execute(
                        """
                        INSERT INTO bkash_token_cache (
                            tenant_id, gateway_account_key, credential_version,
                            lease_id, lease_expires_at
                        ) VALUES (%s, %s, %s, %s, %s)
                        """,
                        (tenant, account_key, version, lease_id, now + _TOKEN_LEASE),
                    )
                else:
                    # Any prior lease belongs to a dead/disconnected session: this
                    # worker now owns the account-scoped session advisory lock.
                    connection.execute(
                        """
                        UPDATE bkash_token_cache
                           SET lease_id = %s, lease_expires_at = %s, updated_at = now()
                         WHERE tenant_id = %s AND gateway_account_key = %s
                           AND credential_version = %s
                        """,
                        (lease_id, now + _TOKEN_LEASE, tenant, account_key, version),
                    )
                lease_claimed = True

        if not lease_claimed:
            return _token_from_encrypted(
                cached, tenant_id=tenant, account_key=account_key,
                credential_version=version, key_provider=key_provider,
            )

        try:
            previous = (
                _token_from_encrypted(
                    cached, tenant_id=tenant, account_key=account_key,
                    credential_version=version, key_provider=key_provider,
                )
                if cached is not None else None
            )
            if previous is not None and previous.refresh_expires_at > datetime.now(UTC) + _TOKEN_SKEW:
                try:
                    token = client.refresh_token(previous.refresh_token)
                except BkashError:
                    # A refresh response can be lost after bKash rotates the token.
                    # A fresh grant safely re-establishes the account token state.
                    token = client.grant_token()
            else:
                token = client.grant_token()
            encrypted_token = encrypt_gateway_credentials(
                {
                    "access_token": token.id_token,
                    "refresh_token": token.refresh_token,
                    "access_expires_at": token.expires_at.isoformat(),
                    "refresh_expires_at": token.refresh_expires_at.isoformat(),
                },
                tenant_id=tenant, provider="bkash", account_key=account_key,
                credential_version=version, key_provider=key_provider,
            )
            with connection.transaction():
                active = resolve_active_payment_gateway_credential(
                    connection, provider="bkash", account_key=account_key,
                )
                if (
                    active is None or str(active["tenant_id"]) != tenant
                    or int(active["credential_version"]) != version
                ):
                    raise ValueError("bKash merchant credentials rotated during token refresh")
                cursor = connection.execute(
                    """
                    UPDATE bkash_token_cache
                       SET ciphertext = %s, nonce = %s, wrapped_data_key = %s,
                           kms_key_version = %s, access_expires_at = %s,
                           refresh_expires_at = %s, lease_id = NULL,
                           lease_expires_at = NULL, updated_at = now()
                     WHERE tenant_id = %s AND gateway_account_key = %s
                       AND credential_version = %s AND lease_id = %s
                    """,
                    (
                        encrypted_token.ciphertext, encrypted_token.nonce,
                        encrypted_token.wrapped_data_key, encrypted_token.key_version,
                        token.expires_at, token.refresh_expires_at,
                        tenant, account_key, version, lease_id,
                    ),
                )
                if cursor.rowcount != 1:
                    raise BkashUnavailable("bKash token refresh lease was lost")
            return token
        except Exception:
            with suppress(psycopg.Error):
                with connection.transaction():
                    connection.execute(
                        """
                        UPDATE bkash_token_cache
                           SET lease_id = NULL, lease_expires_at = NULL, updated_at = now()
                         WHERE tenant_id = %s AND gateway_account_key = %s
                           AND credential_version = %s AND lease_id = %s
                        """,
                        (tenant, account_key, version, lease_id),
                    )
            raise
    finally:
        if lock_acquired:
            with suppress(psycopg.Error):
                with connection.transaction():
                    connection.execute(
                        "SELECT pg_advisory_unlock(hashtextextended(%s, 0))",
                        (lock_key,),
                    )
