"""Persistence for durable subscriber contact verification and delivery leases."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

import psycopg

from isp_radius.security.subscriber_contacts import (
    EncryptedContactVerificationCode,
    verify_contact_verification_code,
)


def create_subscriber_contact_verification_challenge(
    connection: psycopg.Connection,
    *,
    challenge_id: str,
    tenant_id: str,
    subscriber_id: str,
    channel: str,
    contact_version: int,
    code_digest: str,
    encrypted_code: EncryptedContactVerificationCode,
    expires_at: datetime,
) -> dict[str, object]:
    challenge = str(UUID(challenge_id))
    tenant = str(UUID(tenant_id))
    subscriber = str(UUID(subscriber_id))
    if channel not in {"email", "phone"}:
        raise ValueError("unsupported subscriber contact channel")
    profile = connection.execute(
        """
        SELECT contact_version
          FROM subscriber_contact_profiles
         WHERE tenant_id = %s AND subscriber_id = %s
         FOR UPDATE
        """,
        (tenant, subscriber),
    ).fetchone()
    if profile is None:
        raise LookupError("subscriber contact profile not found")
    if int(profile[0]) != contact_version:
        raise ValueError("subscriber contact profile changed before challenge creation")
    recent = connection.execute(
        """
        SELECT count(*)
          FROM subscriber_contact_verification_challenges
         WHERE tenant_id = %s AND subscriber_id = %s AND channel = %s
           AND created_at >= now() - interval '1 hour'
        """,
        (tenant, subscriber, channel),
    ).fetchone()
    if int(recent[0]) >= 3:
        raise ValueError("subscriber contact verification challenge rate limit exceeded")
    connection.execute(
        """
        UPDATE subscriber_contact_verification_challenges
           SET status = 'cancelled',
               delivery_status = CASE
                   WHEN delivery_status IN ('pending', 'processing') THEN 'dead_letter'
                   ELSE delivery_status
               END,
               last_error_code = CASE
                   WHEN delivery_status IN ('pending', 'processing') THEN 'superseded'
                   ELSE last_error_code
               END,
               lease_token = NULL,
               lease_expires_at = NULL
         WHERE tenant_id = %s AND subscriber_id = %s
           AND channel = %s AND status = 'pending'
        """,
        (tenant, subscriber, channel),
    )
    connection.execute(
        """
        INSERT INTO subscriber_contact_verification_challenges (
            id, tenant_id, subscriber_id, channel, contact_version,
            code_digest, ciphertext, nonce, wrapped_data_key, kms_key_version,
            expires_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            challenge, tenant, subscriber, channel, contact_version, code_digest,
            encrypted_code.ciphertext, encrypted_code.nonce,
            encrypted_code.wrapped_data_key, encrypted_code.key_version, expires_at,
        ),
    )
    return {
        "id": challenge,
        "channel": channel,
        "contact_version": contact_version,
        "expires_at": expires_at,
        "delivery_status": "pending",
    }


def lease_subscriber_contact_verification_deliveries(
    connection: psycopg.Connection,
    *,
    channels: tuple[str, ...],
    limit: int = 10,
    lease_seconds: int = 60,
    max_attempts: int = 8,
) -> list[dict[str, object]]:
    if not channels:
        return []
    if (
        any(channel not in {"email", "phone"} for channel in channels)
        or not 1 <= limit <= 100
        or not 5 <= lease_seconds <= 300
        or not 1 <= max_attempts <= 8
    ):
        raise ValueError("invalid subscriber contact delivery lease policy")
    connection.execute(
        """
        UPDATE subscriber_contact_verification_challenges
           SET delivery_status = 'dead_letter',
               lease_token = NULL,
               lease_expires_at = NULL,
               last_error_code = 'delivery_attempts_exhausted'
         WHERE status = 'pending'
           AND delivery_attempts >= %s
           AND (
               delivery_status = 'pending'
               OR (delivery_status = 'processing' AND lease_expires_at <= now())
           )
        """,
        (max_attempts,),
    )
    rows = connection.execute(
        """
        WITH candidates AS (
            SELECT id
              FROM subscriber_contact_verification_challenges
             WHERE status = 'pending'
               AND expires_at > now()
               AND channel = ANY(%s)
               AND delivery_attempts < %s
               AND (
                   (delivery_status = 'pending' AND next_attempt_at <= now())
                   OR
                   (delivery_status = 'processing' AND lease_expires_at <= now())
               )
             ORDER BY next_attempt_at, created_at, id
             LIMIT %s
             FOR UPDATE SKIP LOCKED
        )
        UPDATE subscriber_contact_verification_challenges AS challenge
           SET delivery_status = 'processing',
               delivery_attempts = challenge.delivery_attempts + 1,
               lease_token = gen_random_uuid(),
               lease_expires_at = now() + make_interval(secs => %s)
          FROM candidates
         WHERE challenge.id = candidates.id
        RETURNING challenge.id, challenge.tenant_id, challenge.subscriber_id,
                  challenge.channel, challenge.contact_version,
                  challenge.ciphertext, challenge.nonce, challenge.wrapped_data_key,
                  challenge.kms_key_version, challenge.delivery_attempts,
                  challenge.lease_token
        """,
        (list(channels), max_attempts, limit, lease_seconds),
    ).fetchall()
    return [
        {
            "id": str(row[0]),
            "tenant_id": str(row[1]),
            "subscriber_id": str(row[2]),
            "channel": row[3],
            "contact_version": int(row[4]),
            "encrypted_code": EncryptedContactVerificationCode(
                ciphertext=bytes(row[5]), nonce=bytes(row[6]),
                wrapped_data_key=bytes(row[7]), key_version=str(row[8]),
            ),
            "delivery_attempts": int(row[9]),
            "lease_token": str(row[10]),
        }
        for row in rows
    ]


def finish_subscriber_contact_verification_delivery(
    connection: psycopg.Connection,
    *,
    challenge_id: str,
    lease_token: str,
    outcome: str,
    retry_after_seconds: int | None = None,
    error_code: str | None = None,
) -> bool:
    challenge = str(UUID(challenge_id))
    lease = str(UUID(lease_token))
    if outcome not in {"delivered", "retry", "dead_letter"}:
        raise ValueError("invalid subscriber contact delivery outcome")
    if outcome == "retry" and (
        retry_after_seconds is None or not 1 <= retry_after_seconds <= 3600
    ):
        raise ValueError("subscriber contact retry delay is invalid")
    if error_code is not None and (
        not error_code.isascii() or not 1 <= len(error_code) <= 80
    ):
        raise ValueError("subscriber contact delivery error code is invalid")
    if outcome == "delivered":
        query = """
            UPDATE subscriber_contact_verification_challenges
               SET delivery_status = 'delivered', delivered_at = now(),
                   lease_token = NULL, lease_expires_at = NULL,
                   last_error_code = NULL
             WHERE id = %s AND status = 'pending'
               AND delivery_status = 'processing' AND lease_token = %s
        """
        params = (challenge, lease)
    elif outcome == "retry":
        query = """
            UPDATE subscriber_contact_verification_challenges
               SET delivery_status = 'pending',
                   next_attempt_at = now() + make_interval(secs => %s),
                   lease_token = NULL, lease_expires_at = NULL,
                   last_error_code = %s
             WHERE id = %s AND status = 'pending'
               AND delivery_status = 'processing' AND lease_token = %s
        """
        params = (retry_after_seconds, error_code, challenge, lease)
    else:
        query = """
            UPDATE subscriber_contact_verification_challenges
               SET delivery_status = 'dead_letter',
                   lease_token = NULL, lease_expires_at = NULL,
                   last_error_code = %s
             WHERE id = %s AND status = 'pending'
               AND delivery_status = 'processing' AND lease_token = %s
        """
        params = (error_code, challenge, lease)
    return connection.execute(query, params).rowcount == 1


def verify_subscriber_contact_verification_challenge(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    subscriber_id: str,
    challenge_id: str,
    channel: str,
    code: str,
    pepper: bytes,
    actor_user_id: str,
) -> dict[str, object]:
    tenant = str(UUID(tenant_id))
    subscriber = str(UUID(subscriber_id))
    challenge = str(UUID(challenge_id))
    actor = str(UUID(actor_user_id))
    if channel not in {"email", "phone"}:
        raise ValueError("unsupported subscriber contact channel")
    row = connection.execute(
        """
        SELECT contact_version, code_digest, status, attempts, expires_at,
               delivery_status
          FROM subscriber_contact_verification_challenges
         WHERE id = %s AND tenant_id = %s AND subscriber_id = %s AND channel = %s
         FOR UPDATE
        """,
        (challenge, tenant, subscriber, channel),
    ).fetchone()
    if row is None:
        raise LookupError("subscriber contact verification challenge not found")
    contact_version, digest, challenge_status, attempts, expires_at, delivery_status = row
    if challenge_status != "pending":
        return {"status": str(challenge_status), "attempts": int(attempts)}
    if expires_at <= datetime.now(expires_at.tzinfo):
        connection.execute(
            """
            UPDATE subscriber_contact_verification_challenges
               SET status = 'expired',
                   delivery_status = CASE
                       WHEN delivery_status IN ('pending', 'processing') THEN 'dead_letter'
                       ELSE delivery_status
                   END,
                   last_error_code = CASE
                       WHEN delivery_status IN ('pending', 'processing') THEN 'challenge_expired'
                       ELSE last_error_code
                   END,
                   lease_token = NULL,
                   lease_expires_at = NULL
             WHERE id = %s AND status = 'pending'
            """,
            (challenge,),
        )
        return {"status": "expired", "attempts": int(attempts)}
    if delivery_status != "delivered":
        return {"status": "delivery_pending", "attempts": int(attempts)}

    profile = connection.execute(
        """
        SELECT contact_version
          FROM subscriber_contact_profiles
         WHERE tenant_id = %s AND subscriber_id = %s
         FOR UPDATE
        """,
        (tenant, subscriber),
    ).fetchone()
    if profile is None or int(profile[0]) != int(contact_version):
        connection.execute(
            """
            UPDATE subscriber_contact_verification_challenges
               SET status = 'cancelled'
             WHERE id = %s AND status = 'pending'
            """,
            (challenge,),
        )
        return {"status": "cancelled", "attempts": int(attempts)}

    valid = verify_contact_verification_code(
        code,
        expected_digest=str(digest),
        pepper=pepper,
        tenant_id=tenant,
        subscriber_id=subscriber,
        challenge_id=challenge,
        channel=channel,
        contact_version=int(contact_version),
    )
    if not valid:
        new_attempts = int(attempts) + 1
        new_status = "locked" if new_attempts >= 5 else "pending"
        connection.execute(
            """
            UPDATE subscriber_contact_verification_challenges
               SET attempts = %s, status = %s
             WHERE id = %s AND status = 'pending'
            """,
            (new_attempts, new_status, challenge),
        )
        return {
            "status": "locked" if new_status == "locked" else "invalid_code",
            "attempts": new_attempts,
        }

    connection.execute(
        "SELECT set_config('isp_radius.contact_verification', 'verified', true)"
    )
    verified_column = "email_verified_at" if channel == "email" else "phone_verified_at"
    connection.execute(
        f"""
        UPDATE subscriber_contact_profiles
           SET {verified_column} = now(), updated_by = %s, updated_at = now()
         WHERE tenant_id = %s AND subscriber_id = %s AND contact_version = %s
        """,
        (actor, tenant, subscriber, contact_version),
    )
    connection.execute(
        """
        UPDATE subscriber_contact_verification_challenges
           SET status = 'consumed', consumed_at = now()
         WHERE id = %s AND status = 'pending'
        """,
        (challenge,),
    )
    return {
        "status": "verified",
        "channel": channel,
        "contact_version": int(contact_version),
        "attempts": int(attempts),
    }
