"""Tenant-scoped persistence for encrypted subscriber contact profiles."""
from __future__ import annotations

from uuid import UUID

import psycopg

from isp_radius.security.subscriber_contacts import EncryptedSubscriberContactProfile


def get_next_subscriber_contact_version(
    connection: psycopg.Connection, *, tenant_id: str, subscriber_id: str,
) -> int:
    tenant = str(UUID(tenant_id))
    subscriber = str(UUID(subscriber_id))
    row = connection.execute(
        """
        SELECT contact_version
          FROM subscriber_contact_profiles
         WHERE tenant_id = %s AND subscriber_id = %s
        """,
        (tenant, subscriber),
    ).fetchone()
    version = 1 if row is None else int(row[0]) + 1
    if version > 2_147_483_647:
        raise ValueError("subscriber contact profile version limit reached")
    return version


def save_subscriber_contact_profile(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    subscriber_id: str,
    actor_user_id: str,
    expected_version: int,
    encrypted: EncryptedSubscriberContactProfile,
) -> dict[str, object]:
    tenant = str(UUID(tenant_id))
    subscriber = str(UUID(subscriber_id))
    actor = str(UUID(actor_user_id))
    row = connection.execute(
        """
        SELECT contact_version
          FROM subscriber_contact_profiles
         WHERE tenant_id = %s AND subscriber_id = %s
         FOR UPDATE
        """,
        (tenant, subscriber),
    ).fetchone()
    current = None if row is None else int(row[0])
    expected = 1 if current is None else current + 1
    if expected_version != expected:
        raise ValueError("subscriber contact profile changed during update")
    if current is None:
        exists = connection.execute(
            "SELECT 1 FROM subscribers WHERE tenant_id = %s AND id = %s",
            (tenant, subscriber),
        ).fetchone()
        if exists is None:
            raise LookupError("subscriber not found")
        connection.execute(
            """
            INSERT INTO subscriber_contact_profiles (
                tenant_id, subscriber_id, contact_version, ciphertext, nonce,
                wrapped_data_key, kms_key_version, created_by, updated_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                tenant, subscriber, expected_version, encrypted.ciphertext,
                encrypted.nonce, encrypted.wrapped_data_key, encrypted.key_version,
                actor, actor,
            ),
        )
    else:
        cursor = connection.execute(
            """
            UPDATE subscriber_contact_profiles
               SET contact_version = %s, ciphertext = %s, nonce = %s,
                   wrapped_data_key = %s, kms_key_version = %s,
                   updated_by = %s, updated_at = now()
             WHERE tenant_id = %s AND subscriber_id = %s
               AND contact_version = %s
            """,
            (
                expected_version, encrypted.ciphertext, encrypted.nonce,
                encrypted.wrapped_data_key, encrypted.key_version, actor,
                tenant, subscriber, current,
            ),
        )
        if cursor.rowcount != 1:
            raise ValueError("subscriber contact profile changed during update")
    return {"subscriber_id": subscriber, "contact_version": expected_version}


def get_subscriber_contact_profile_metadata(
    connection: psycopg.Connection, *, tenant_id: str, subscriber_id: str,
) -> dict[str, object] | None:
    tenant = str(UUID(tenant_id))
    subscriber = str(UUID(subscriber_id))
    row = connection.execute(
        """
        SELECT contact_version, ciphertext, nonce, wrapped_data_key,
               kms_key_version, email_verified_at, phone_verified_at, updated_at
          FROM subscriber_contact_profiles
         WHERE tenant_id = %s AND subscriber_id = %s
        """,
        (tenant, subscriber),
    ).fetchone()
    if row is None:
        return None
    return {
        "contact_version": int(row[0]),
        "encrypted": EncryptedSubscriberContactProfile(
            ciphertext=bytes(row[1]), nonce=bytes(row[2]),
            wrapped_data_key=bytes(row[3]), key_version=str(row[4]),
        ),
        "email_verified_at": row[5],
        "phone_verified_at": row[6],
        "updated_at": row[7],
    }
