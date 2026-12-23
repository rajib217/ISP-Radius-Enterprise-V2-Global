"""Tenant- and subscriber-bound persistence for the subscriber web portal."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

import psycopg

from isp_radius.security.subscriber_portal_auth import (
    SubscriberPortalTokens,
    subscriber_portal_idle_cutoff,
    verify_subscriber_portal_code,
)


def enroll_subscriber_portal_identity(
    connection: psycopg.Connection, *, tenant_id: str, subscriber_id: str,
    channel: str, contact_version: int,
) -> dict[str, object]:
    tenant, subscriber = str(UUID(tenant_id)), str(UUID(subscriber_id))
    if channel not in {"email", "phone"}:
        raise ValueError("unsupported subscriber portal channel")
    if not 1 <= contact_version <= 2_147_483_647:
        raise ValueError("subscriber contact version is invalid")
    verified_column = "email_verified_at" if channel == "email" else "phone_verified_at"
    profile = connection.execute(
        f"""
        SELECT contact_version, {verified_column}
          FROM subscriber_contact_profiles
         WHERE tenant_id = %s AND subscriber_id = %s
         FOR UPDATE
        """,
        (tenant, subscriber),
    ).fetchone()
    if profile is None:
        raise LookupError("verified subscriber contact profile not found")
    if int(profile[0]) != contact_version or profile[1] is None:
        raise ValueError("selected subscriber contact is not verified at the current version")
    identity_id = str(uuid4())
    row = connection.execute(
        """
        INSERT INTO subscriber_portal_identities (
            id, tenant_id, subscriber_id, auth_channel, contact_version
        ) VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (tenant_id, subscriber_id) DO NOTHING
        RETURNING id, status, auth_channel, contact_version, enrolled_at
        """,
        (identity_id, tenant, subscriber, channel, contact_version),
    ).fetchone()
    if row is None:
        raise ValueError("subscriber portal identity already exists")
    return {
        "id": str(row[0]), "status": str(row[1]), "channel": str(row[2]),
        "contact_version": int(row[3]), "enrolled_at": row[4],
    }



def refresh_subscriber_portal_identity_contact(
    connection: psycopg.Connection, *, tenant_id: str, subscriber_id: str,
    channel: str, contact_version: int,
) -> bool:
    """Rebind an existing identity only after the new contact version is verified."""
    tenant, subscriber = str(UUID(tenant_id)), str(UUID(subscriber_id))
    if channel not in {"email", "phone"}:
        raise ValueError("unsupported subscriber portal channel")
    if not 1 <= contact_version <= 2_147_483_647:
        raise ValueError("subscriber contact version is invalid")
    verified_column = "email_verified_at" if channel == "email" else "phone_verified_at"
    profile = connection.execute(
        f"""
        SELECT contact_version, {verified_column}
          FROM subscriber_contact_profiles
         WHERE tenant_id = %s AND subscriber_id = %s
         FOR UPDATE
        """,
        (tenant, subscriber),
    ).fetchone()
    if profile is None:
        raise LookupError("verified subscriber contact profile not found")
    if int(profile[0]) != contact_version or profile[1] is None:
        raise ValueError("selected subscriber contact is not verified at the current version")
    result = connection.execute(
        """
        UPDATE subscriber_portal_identities
           SET auth_channel = %s, contact_version = %s, updated_at = now()
         WHERE tenant_id = %s AND subscriber_id = %s
           AND status = 'active' AND contact_version < %s
        """,
        (channel, contact_version, tenant, subscriber, contact_version),
    )
    return result.rowcount == 1


def find_active_subscriber_portal_identity(
    connection: psycopg.Connection, *, tenant_id: str, subscriber_id: str,
) -> dict[str, object] | None:
    tenant, subscriber = str(UUID(tenant_id)), str(UUID(subscriber_id))
    row = connection.execute(
        """
        SELECT i.id, i.tenant_id, i.subscriber_id, i.auth_channel,
               i.contact_version, p.email_verified_at, p.phone_verified_at
          FROM subscriber_portal_identities AS i
          JOIN subscriber_contact_profiles AS p
            ON p.tenant_id = i.tenant_id AND p.subscriber_id = i.subscriber_id
           AND p.contact_version = i.contact_version
         WHERE i.tenant_id = %s AND i.subscriber_id = %s
           AND i.status = 'active'
           AND CASE i.auth_channel
               WHEN 'email' THEN p.email_verified_at IS NOT NULL
               WHEN 'phone' THEN p.phone_verified_at IS NOT NULL
           END
         LIMIT 1
        """,
        (tenant, subscriber),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": str(row[0]), "tenant_id": str(row[1]),
        "subscriber_id": str(row[2]), "channel": str(row[3]),
        "contact_version": int(row[4]),
    }


def create_subscriber_portal_login_challenge(
    connection: psycopg.Connection, *, challenge_id: str, identity: dict[str, object],
    code_digest: str, expires_at: datetime,
) -> None:
    challenge, tenant = str(UUID(challenge_id)), str(UUID(str(identity["tenant_id"])))
    subscriber, identity_id = (
        str(UUID(str(identity["subscriber_id"]))), str(UUID(str(identity["id"])))
    )
    connection.execute(
        """
        UPDATE subscriber_portal_login_challenges
           SET status = 'cancelled'
         WHERE identity_id = %s AND status = 'pending'
        """,
        (identity_id,),
    )
    recent = connection.execute(
        """
        SELECT count(*) FROM subscriber_portal_login_challenges
         WHERE identity_id = %s AND created_at >= now() - interval '1 hour'
        """,
        (identity_id,),
    ).fetchone()
    if int(recent[0]) >= 5:
        raise ValueError("subscriber portal challenge rate limit exceeded")
    connection.execute(
        """
        INSERT INTO subscriber_portal_login_challenges (
            id, tenant_id, subscriber_id, identity_id, channel,
            contact_version, code_digest, expires_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            challenge, tenant, subscriber, identity_id, identity["channel"],
            identity["contact_version"], code_digest, expires_at,
        ),
    )


def consume_subscriber_portal_login_challenge(
    connection: psycopg.Connection, *, challenge_id: str, code: str, pepper: bytes,
    tokens: SubscriberPortalTokens, remote_ip: str | None, user_agent: str | None,
) -> dict[str, object]:
    challenge = str(UUID(challenge_id))
    row = connection.execute(
        """
        SELECT c.tenant_id, c.subscriber_id, c.identity_id, c.channel,
               c.contact_version, c.code_digest, c.status, c.attempts,
               c.expires_at, i.status, i.auth_channel, i.contact_version,
               p.email_verified_at, p.phone_verified_at
          FROM subscriber_portal_login_challenges AS c
          JOIN subscriber_portal_identities AS i
            ON i.id = c.identity_id AND i.tenant_id = c.tenant_id
           AND i.subscriber_id = c.subscriber_id
          JOIN subscriber_contact_profiles AS p
            ON p.tenant_id = c.tenant_id AND p.subscriber_id = c.subscriber_id
         WHERE c.id = %s
         FOR UPDATE OF c, i, p
        """,
        (challenge,),
    ).fetchone()
    if row is None:
        raise LookupError("subscriber portal challenge not found")
    (tenant, subscriber, identity_id, channel, contact_version, digest,
     status, attempts, expires_at, identity_status, identity_channel,
     identity_version, email_verified_at, phone_verified_at) = row
    if status != "pending":
        return {"status": str(status)}
    if expires_at <= datetime.now(expires_at.tzinfo):
        connection.execute(
            "UPDATE subscriber_portal_login_challenges SET status = 'expired' WHERE id = %s",
            (challenge,),
        )
        return {"status": "expired"}
    verified_at = email_verified_at if channel == "email" else phone_verified_at
    if (
        identity_status != "active" or identity_channel != channel
        or int(identity_version) != int(contact_version)
        or int(contact_version) != int(row[4]) or verified_at is None
    ):
        connection.execute(
            "UPDATE subscriber_portal_login_challenges SET status = 'cancelled' WHERE id = %s",
            (challenge,),
        )
        return {"status": "cancelled"}
    if not verify_subscriber_portal_code(
        code, expected_digest=str(digest), pepper=pepper,
        tenant_id=str(tenant), subscriber_id=str(subscriber),
        identity_id=str(identity_id), challenge_id=challenge,
        contact_version=int(contact_version),
    ):
        next_attempts = int(attempts) + 1
        next_status = "locked" if next_attempts >= 5 else "pending"
        connection.execute(
            """
            UPDATE subscriber_portal_login_challenges
               SET attempts = %s, status = %s
             WHERE id = %s AND status = 'pending'
            """,
            (next_attempts, next_status, challenge),
        )
        return {"status": "locked" if next_status == "locked" else "invalid_code"}
    connection.execute(
        """
        UPDATE subscriber_portal_login_challenges
           SET status = 'consumed', consumed_at = now()
         WHERE id = %s AND status = 'pending'
        """,
        (challenge,),
    )
    session_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO subscriber_portal_sessions (
            id, tenant_id, subscriber_id, identity_id, token_hash,
            csrf_token_hash, expires_at, remote_ip, user_agent
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            session_id, tenant, subscriber, identity_id, tokens.session_hash,
            tokens.csrf_hash, tokens.expires_at, remote_ip,
            user_agent[:512] if user_agent else None,
        ),
    )
    connection.execute(
        """
        UPDATE subscriber_portal_identities
           SET last_authenticated_at = now(), updated_at = now()
         WHERE id = %s
        """,
        (identity_id,),
    )
    connection.execute(
        """
        INSERT INTO subscriber_portal_audit_events (
            id, tenant_id, subscriber_id, identity_id, action, remote_ip, user_agent
        ) VALUES (%s, %s, %s, %s, 'subscriber_portal.login.succeeded', %s, %s)
        """,
        (str(uuid4()), tenant, subscriber, identity_id, remote_ip,
         user_agent[:512] if user_agent else None),
    )
    return {
        "status": "authenticated", "session_id": session_id,
        "tenant_id": str(tenant), "subscriber_id": str(subscriber),
        "identity_id": str(identity_id),
    }


def resolve_subscriber_portal_session(
    connection: psycopg.Connection, *, token_hash: str,
) -> dict[str, object] | None:
    if len(token_hash) != 64 or any(c not in "0123456789abcdef" for c in token_hash):
        raise ValueError("subscriber portal token hash is invalid")
    row = connection.execute(
        """
        SELECT s.id, s.tenant_id, s.subscriber_id, s.identity_id,
               s.csrf_token_hash
          FROM subscriber_portal_sessions AS s
          JOIN subscriber_portal_identities AS i
            ON i.id = s.identity_id AND i.tenant_id = s.tenant_id
           AND i.subscriber_id = s.subscriber_id
          JOIN subscribers AS sub
            ON sub.tenant_id = s.tenant_id AND sub.id = s.subscriber_id
          JOIN subscriber_contact_profiles AS p
            ON p.tenant_id = s.tenant_id AND p.subscriber_id = s.subscriber_id
           AND p.contact_version = i.contact_version
         WHERE s.token_hash = %s
           AND CASE i.auth_channel
               WHEN 'email' THEN p.email_verified_at IS NOT NULL
               WHEN 'phone' THEN p.phone_verified_at IS NOT NULL
           END AND s.revoked_at IS NULL
           AND s.expires_at > now() AND s.last_seen_at > %s
           AND i.status = 'active'
         LIMIT 1
         FOR UPDATE OF s
        """,
        (token_hash, subscriber_portal_idle_cutoff()),
    ).fetchone()
    if row is None:
        return None
    connection.execute(
        "UPDATE subscriber_portal_sessions SET last_seen_at = now() WHERE id = %s",
        (row[0],),
    )
    return {
        "session_id": str(row[0]), "tenant_id": str(row[1]),
        "subscriber_id": str(row[2]), "identity_id": str(row[3]),
        "csrf_token_hash": str(row[4]),
    }


def revoke_subscriber_portal_session(
    connection: psycopg.Connection, *, token_hash: str,
) -> bool:
    if len(token_hash) != 64 or any(c not in "0123456789abcdef" for c in token_hash):
        raise ValueError("subscriber portal token hash is invalid")
    row = connection.execute(
        """
        UPDATE subscriber_portal_sessions SET revoked_at = now()
         WHERE token_hash = %s AND revoked_at IS NULL
         RETURNING id, tenant_id, subscriber_id, identity_id
        """,
        (token_hash,),
    ).fetchone()
    if row is None:
        return False
    connection.execute(
        """
        INSERT INTO subscriber_portal_audit_events (
            id, tenant_id, subscriber_id, identity_id, action
        ) VALUES (%s, %s, %s, %s, 'subscriber_portal.logout')
        """,
        (str(uuid4()), row[1], row[2], row[3]),
    )
    return True
