"""Tenant-scoped persistence for encrypted payment gateway credentials."""
from __future__ import annotations

from uuid import UUID

import psycopg

from isp_radius.security.payment_gateway_credentials import EncryptedGatewayCredentials


def _identity(*, tenant_id: str, actor_user_id: str, provider: str, account_key: str):
    return str(UUID(tenant_id)), str(UUID(actor_user_id)), provider, account_key


def prepare_payment_gateway_credential_rotation(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    actor_user_id: str,
    provider: str,
    account_key: str,
) -> int:
    """Lock or create an account row and reserve its next version in caller transaction."""
    tenant, actor, provider, account = _identity(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        provider=provider,
        account_key=account_key,
    )
    row = connection.execute(
        """
        SELECT active_credential_version
          FROM payment_gateway_accounts
         WHERE tenant_id = %s AND provider = %s AND account_key = %s
         FOR UPDATE
        """,
        (tenant, provider, account),
    ).fetchone()
    if row is None:
        connection.execute(
            """
            INSERT INTO payment_gateway_accounts (
                tenant_id, provider, account_key, active_credential_version,
                status, created_by, updated_by
            ) VALUES (%s, %s, %s, NULL, 'disabled', %s, %s)
            """,
            (tenant, provider, account, actor, actor),
        )
        return 1
    next_version = 1 if row[0] is None else int(row[0]) + 1
    if next_version > 2_147_483_647:
        raise ValueError("payment credential version limit reached")
    return next_version


def create_or_rotate_payment_gateway_credentials(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    actor_user_id: str,
    provider: str,
    account_key: str,
    credential_version: int,
    encrypted: EncryptedGatewayCredentials,
) -> dict[str, object]:
    """Append an immutable credential version and atomically make it active."""
    tenant, actor, provider, account = _identity(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        provider=provider,
        account_key=account_key,
    )
    row = connection.execute(
        """
        SELECT active_credential_version
          FROM payment_gateway_accounts
         WHERE tenant_id = %s AND provider = %s AND account_key = %s
         FOR UPDATE
        """,
        (tenant, provider, account),
    ).fetchone()
    if row is None:
        raise LookupError("payment gateway account rotation was not prepared")
    expected_version = 1 if row[0] is None else int(row[0]) + 1
    if credential_version != expected_version:
        raise ValueError("payment credential version changed during rotation")
    connection.execute(
        """
        INSERT INTO payment_gateway_credential_versions (
            tenant_id, provider, account_key, credential_version,
            ciphertext, nonce, wrapped_data_key, kms_key_version, created_by
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            tenant, provider, account, credential_version,
            encrypted.ciphertext, encrypted.nonce, encrypted.wrapped_data_key,
            encrypted.key_version, actor,
        ),
    )
    connection.execute(
        """
        UPDATE payment_gateway_accounts
           SET active_credential_version = %s,
               status = 'active',
               updated_by = %s,
               updated_at = now()
         WHERE tenant_id = %s AND provider = %s AND account_key = %s
        """,
        (credential_version, actor, tenant, provider, account),
    )
    return {
        "provider": provider,
        "account_key": account,
        "credential_version": credential_version,
        "status": "active",
    }


def list_payment_gateway_accounts(
    connection: psycopg.Connection, *, tenant_id: str, limit: int = 100, offset: int = 0
) -> list[dict[str, object]]:
    tenant = str(UUID(tenant_id))
    if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
        raise ValueError("invalid payment gateway account pagination")
    rows = connection.execute(
        """
        SELECT provider, account_key, active_credential_version, status,
               created_at, updated_at
          FROM payment_gateway_accounts
         WHERE tenant_id = %s
         ORDER BY provider, account_key
         LIMIT %s OFFSET %s
        """,
        (tenant, limit, offset),
    ).fetchall()
    return [
        {
            "provider": row[0],
            "account_key": row[1],
            "credential_version": row[2],
            "status": row[3],
            "created_at": row[4],
            "updated_at": row[5],
        }
        for row in rows
    ]


def disable_payment_gateway_account(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    actor_user_id: str,
    provider: str,
    account_key: str,
) -> bool:
    tenant, actor, provider, account = _identity(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        provider=provider,
        account_key=account_key,
    )
    cursor = connection.execute(
        """
        UPDATE payment_gateway_accounts
           SET status = 'disabled', updated_by = %s, updated_at = now()
         WHERE tenant_id = %s AND provider = %s AND account_key = %s
           AND status <> 'disabled'
        """,
        (actor, tenant, provider, account),
    )
    return cursor.rowcount == 1


def resolve_active_payment_gateway_credential(
    connection: psycopg.Connection, *, provider: str, account_key: str
) -> dict[str, object] | None:
    """Resolve only the active server-owned binding; caller decrypts outside SQL."""
    row = connection.execute(
        """
        SELECT account.tenant_id, account.provider, account.account_key,
               credential.credential_version, credential.ciphertext,
               credential.nonce, credential.wrapped_data_key,
               credential.kms_key_version
          FROM payment_gateway_accounts account
          JOIN payment_gateway_credential_versions credential
            ON credential.tenant_id = account.tenant_id
           AND credential.provider = account.provider
           AND credential.account_key = account.account_key
           AND credential.credential_version = account.active_credential_version
         WHERE account.provider = %s AND account.account_key = %s
           AND account.status = 'active'
        """,
        (provider, account_key),
    ).fetchone()
    if row is None:
        return None
    return {
        "tenant_id": str(row[0]),
        "provider": row[1],
        "account_key": row[2],
        "credential_version": row[3],
        "encrypted": EncryptedGatewayCredentials(
            ciphertext=bytes(row[4]),
            nonce=bytes(row[5]),
            wrapped_data_key=bytes(row[6]),
            key_version=str(row[7]),
        ),
    }
