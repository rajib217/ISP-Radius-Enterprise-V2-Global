"""Tenant- and subscriber-bound persistence for the subscriber web portal."""
from __future__ import annotations

import json
from datetime import datetime
from ipaddress import ip_address
from uuid import UUID, uuid4

import psycopg

from isp_radius.security.subscriber_contacts import EncryptedContactVerificationCode
from isp_radius.security.subscriber_portal_auth import (
    SubscriberPortalTokens,
    subscriber_portal_idle_cutoff,
    verify_subscriber_portal_code,
)


def _canonical_subscriber_portal_remote_ip(remote_ip: str | None) -> str | None:
    if remote_ip is None:
        return None
    if not isinstance(remote_ip, str):
        raise TypeError("subscriber portal remote IP must be a string")
    try:
        parsed = ip_address(remote_ip)
        if getattr(parsed, "scope_id", None) is not None:
            raise ValueError
    except ValueError:
        raise ValueError("subscriber portal remote IP is invalid") from None
    return str(parsed)


def _sanitize_subscriber_portal_user_agent(user_agent: str | None) -> str | None:
    if user_agent is None:
        return None
    if not isinstance(user_agent, str):
        raise TypeError("subscriber portal user agent must be a string")
    sanitized = "".join(
        character if " " <= character <= "~" else " "
        for character in user_agent
    ).strip()[:512]
    return sanitized or None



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


def find_active_subscriber_portal_identity_by_username(
    connection: psycopg.Connection, *, tenant_slug: str, username: str,
) -> dict[str, object] | None:
    if (
        not isinstance(tenant_slug, str) or not 1 <= len(tenant_slug) <= 63
        or not isinstance(username, str) or not 1 <= len(username) <= 128
    ):
        raise ValueError("subscriber portal login identifier is invalid")
    row = connection.execute(
        """
        SELECT i.id, i.tenant_id, i.subscriber_id, i.auth_channel, i.contact_version
          FROM tenants AS t
          JOIN subscribers AS sub ON sub.tenant_id = t.id
          JOIN subscriber_portal_identities AS i
            ON i.tenant_id = sub.tenant_id AND i.subscriber_id = sub.id
          JOIN subscriber_contact_profiles AS p
            ON p.tenant_id = i.tenant_id AND p.subscriber_id = i.subscriber_id
           AND p.contact_version = i.contact_version
         WHERE t.slug = %s AND sub.username = %s AND sub.status = 'active'
           AND i.status = 'active'
           AND CASE i.auth_channel
               WHEN 'email' THEN p.email_verified_at IS NOT NULL
               WHEN 'phone' THEN p.phone_verified_at IS NOT NULL
           END
         LIMIT 1
        """,
        (tenant_slug.strip().lower(), username.strip()),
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
    code_digest: str, encrypted_code: EncryptedContactVerificationCode,
    expires_at: datetime,
) -> None:
    if identity.get("channel") not in {"email", "phone"}:
        raise ValueError("unsupported subscriber portal channel")
    challenge, tenant = str(UUID(challenge_id)), str(UUID(str(identity["tenant_id"])))
    subscriber, identity_id = (
        str(UUID(str(identity["subscriber_id"]))), str(UUID(str(identity["id"])))
    )
    verified_column = "email_verified_at" if identity["channel"] == "email" else "phone_verified_at"
    current = connection.execute(
        f"""
        SELECT i.status, i.auth_channel, i.contact_version,
               p.contact_version, p.{verified_column}, sub.status
          FROM subscriber_portal_identities AS i
          JOIN subscriber_contact_profiles AS p
            ON p.tenant_id = i.tenant_id AND p.subscriber_id = i.subscriber_id
          JOIN subscribers AS sub
            ON sub.tenant_id = i.tenant_id AND sub.id = i.subscriber_id
         WHERE i.id = %s AND i.tenant_id = %s AND i.subscriber_id = %s
         FOR UPDATE OF i, p, sub
        """,
        (identity_id, tenant, subscriber),
    ).fetchone()
    if (
        current is None or current[0] != "active" or current[1] != identity["channel"]
        or int(current[2]) != int(identity["contact_version"])
        or int(current[3]) != int(identity["contact_version"])
        or current[4] is None or current[5] != "active"
    ):
        raise LookupError("subscriber portal identity is no longer eligible")
    connection.execute(
        """
        UPDATE subscriber_portal_login_challenges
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
            contact_version, code_digest, ciphertext, nonce, wrapped_data_key,
            kms_key_version, expires_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            challenge, tenant, subscriber, identity_id, identity["channel"],
            identity["contact_version"], code_digest, encrypted_code.ciphertext,
            encrypted_code.nonce, encrypted_code.wrapped_data_key,
            encrypted_code.key_version, expires_at,
        ),
    )


def lease_subscriber_portal_login_deliveries(
    connection: psycopg.Connection, *, channels: tuple[str, ...],
    limit: int = 10, lease_seconds: int = 60, max_attempts: int = 8,
) -> list[dict[str, object]]:
    if not channels:
        return []
    if (
        any(channel not in {"email", "phone"} for channel in channels)
        or not 1 <= limit <= 100
        or not 5 <= lease_seconds <= 300
        or not 1 <= max_attempts <= 8
    ):
        raise ValueError("invalid subscriber portal delivery lease policy")
    connection.execute(
        """
        UPDATE subscriber_portal_login_challenges
           SET delivery_status = 'dead_letter',
               lease_token = NULL, lease_expires_at = NULL,
               last_error_code = 'delivery_attempts_exhausted'
         WHERE status = 'pending' AND delivery_attempts >= %s
           AND (delivery_status = 'pending'
                OR (delivery_status = 'processing' AND lease_expires_at <= now()))
        """,
        (max_attempts,),
    )
    rows = connection.execute(
        """
        WITH candidates AS (
            SELECT id
              FROM subscriber_portal_login_challenges
             WHERE status = 'pending' AND expires_at > now()
               AND channel = ANY(%s) AND delivery_attempts < %s
               AND ((delivery_status = 'pending' AND next_attempt_at <= now())
                    OR (delivery_status = 'processing' AND lease_expires_at <= now()))
             ORDER BY next_attempt_at, created_at, id
             LIMIT %s
             FOR UPDATE SKIP LOCKED
        )
        UPDATE subscriber_portal_login_challenges AS challenge
           SET delivery_status = 'processing',
               delivery_attempts = challenge.delivery_attempts + 1,
               lease_token = gen_random_uuid(),
               lease_expires_at = now() + make_interval(secs => %s)
          FROM candidates
         WHERE challenge.id = candidates.id
        RETURNING challenge.id, challenge.tenant_id, challenge.subscriber_id,
                  challenge.identity_id, challenge.channel, challenge.contact_version,
                  challenge.ciphertext, challenge.nonce, challenge.wrapped_data_key,
                  challenge.kms_key_version, challenge.delivery_attempts,
                  challenge.lease_token
        """,
        (list(channels), max_attempts, limit, lease_seconds),
    ).fetchall()
    return [
        {
            "id": str(row[0]), "tenant_id": str(row[1]),
            "subscriber_id": str(row[2]), "identity_id": str(row[3]),
            "channel": str(row[4]), "contact_version": int(row[5]),
            "encrypted_code": EncryptedContactVerificationCode(
                ciphertext=bytes(row[6]), nonce=bytes(row[7]),
                wrapped_data_key=bytes(row[8]), key_version=str(row[9]),
            ),
            "delivery_attempts": int(row[10]), "lease_token": str(row[11]),
        }
        for row in rows
    ]


def finish_subscriber_portal_login_delivery(
    connection: psycopg.Connection, *, challenge_id: str, lease_token: str,
    outcome: str, retry_after_seconds: int | None = None,
    error_code: str | None = None,
) -> bool:
    challenge, lease = str(UUID(challenge_id)), str(UUID(lease_token))
    if outcome not in {"delivered", "retry", "dead_letter"}:
        raise ValueError("invalid subscriber portal delivery outcome")
    if outcome == "retry" and (
        retry_after_seconds is None or not 1 <= retry_after_seconds <= 3600
    ):
        raise ValueError("subscriber portal retry delay is invalid")
    if error_code is not None and (
        not error_code.isascii() or not 1 <= len(error_code) <= 80
    ):
        raise ValueError("subscriber portal delivery error code is invalid")
    if outcome == "delivered":
        query = """
            UPDATE subscriber_portal_login_challenges
               SET delivery_status = 'delivered', delivered_at = now(),
                   lease_token = NULL, lease_expires_at = NULL, last_error_code = NULL
             WHERE id = %s AND status = 'pending'
               AND delivery_status = 'processing' AND lease_token = %s
        """
        params = (challenge, lease)
    elif outcome == "retry":
        query = """
            UPDATE subscriber_portal_login_challenges
               SET delivery_status = 'pending',
                   next_attempt_at = now() + make_interval(secs => %s),
                   lease_token = NULL, lease_expires_at = NULL, last_error_code = %s
             WHERE id = %s AND status = 'pending'
               AND delivery_status = 'processing' AND lease_token = %s
        """
        params = (retry_after_seconds, error_code, challenge, lease)
    else:
        query = """
            UPDATE subscriber_portal_login_challenges
               SET delivery_status = 'dead_letter',
                   lease_token = NULL, lease_expires_at = NULL, last_error_code = %s
             WHERE id = %s AND status = 'pending'
               AND delivery_status = 'processing' AND lease_token = %s
        """
        params = (error_code, challenge, lease)
    return connection.execute(query, params).rowcount == 1


def consume_subscriber_portal_login_challenge(
    connection: psycopg.Connection, *, challenge_id: str, code: str, pepper: bytes,
    tokens: SubscriberPortalTokens, remote_ip: str | None, user_agent: str | None,
) -> dict[str, object]:
    remote_ip = _canonical_subscriber_portal_remote_ip(remote_ip)
    user_agent = _sanitize_subscriber_portal_user_agent(user_agent)
    challenge = str(UUID(challenge_id))
    row = connection.execute(
        """
        SELECT c.tenant_id, c.subscriber_id, c.identity_id, c.channel,
               c.contact_version, c.code_digest, c.status, c.attempts,
               c.expires_at, i.status, i.auth_channel, i.contact_version,
               p.email_verified_at, p.phone_verified_at, c.delivery_status,
               sub.status
          FROM subscriber_portal_login_challenges AS c
          JOIN subscriber_portal_identities AS i
            ON i.id = c.identity_id AND i.tenant_id = c.tenant_id
           AND i.subscriber_id = c.subscriber_id
          JOIN subscriber_contact_profiles AS p
            ON p.tenant_id = c.tenant_id AND p.subscriber_id = c.subscriber_id
           AND p.contact_version = c.contact_version
          JOIN subscribers AS sub
            ON sub.tenant_id = c.tenant_id AND sub.id = c.subscriber_id
         WHERE c.id = %s
         FOR UPDATE OF c, i, p, sub
        """,
        (challenge,),
    ).fetchone()
    if row is None:
        raise LookupError("subscriber portal challenge not found")
    (tenant, subscriber, identity_id, channel, contact_version, digest,
     status, attempts, expires_at, identity_status, identity_channel,
     identity_version, email_verified_at, phone_verified_at, delivery_status,
     subscriber_status) = row
    if status != "pending":
        return {"status": str(status)}
    if expires_at <= datetime.now(expires_at.tzinfo):
        connection.execute(
            "UPDATE subscriber_portal_login_challenges SET status = 'expired' WHERE id = %s",
            (challenge,),
        )
        return {"status": "expired"}
    if delivery_status != "delivered":
        return {"status": "delivery_pending"}
    verified_at = email_verified_at if channel == "email" else phone_verified_at
    if (
        subscriber_status != "active" or identity_status != "active"
        or identity_channel != channel or int(identity_version) != int(contact_version)
        or verified_at is None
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
            tokens.csrf_hash, tokens.expires_at, remote_ip, user_agent,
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
        (str(uuid4()), tenant, subscriber, identity_id, remote_ip, user_agent),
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
           AND i.status = 'active' AND sub.status = 'active'
         LIMIT 1
         FOR UPDATE OF s, i, sub, p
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



def list_subscriber_portal_invoices(
    connection: psycopg.Connection, *, tenant_id: str, subscriber_id: str,
    limit: int = 25, offset: int = 0,
) -> dict[str, object]:
    tenant, subscriber = str(UUID(tenant_id)), str(UUID(subscriber_id))
    if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
        raise ValueError("subscriber invoice pagination is outside allowed bounds")
    where = "tenant_id = %s AND subscriber_id = %s AND status IN ('issued', 'void')"
    params = (tenant, subscriber)
    total = connection.execute(
        f"SELECT COUNT(*) FROM invoices WHERE {where}", params,
    ).fetchone()[0]
    rows = connection.execute(
        f"""
        SELECT id, invoice_number, status, currency, issue_date, due_date,
               total, created_at, issued_at, voided_at, void_reason
          FROM invoices
         WHERE {where}
         ORDER BY issued_at DESC, id DESC
         LIMIT %s OFFSET %s
        """,
        (*params, limit, offset),
    ).fetchall()
    keys = (
        "id", "invoice_number", "status", "currency", "issue_date", "due_date",
        "total", "created_at", "issued_at", "voided_at", "void_reason",
    )
    return {
        "items": [dict(zip(keys, row, strict=True)) for row in rows],
        "total": total, "limit": limit, "offset": offset,
    }


def get_subscriber_portal_invoice(
    connection: psycopg.Connection, *, tenant_id: str, subscriber_id: str,
    invoice_id: str,
) -> dict[str, object]:
    tenant, subscriber, invoice = (
        str(UUID(tenant_id)), str(UUID(subscriber_id)), str(UUID(invoice_id)),
    )
    row = connection.execute(
        """
        SELECT id, subscriber_id, invoice_number, status, currency,
               customer_name_snapshot, customer_username_snapshot, issue_date,
               due_date, service_period_start, service_period_end, subtotal,
               discount_total, tax_total, total, created_at, issued_at,
               journal_entry_id, voided_at, voided_by, void_reason,
               reversal_journal_entry_id
          FROM invoices
         WHERE tenant_id = %s AND subscriber_id = %s AND id = %s
           AND status IN ('issued', 'void')
        """,
        (tenant, subscriber, invoice),
    ).fetchone()
    if row is None:
        raise LookupError("subscriber invoice not found")
    line_rows = connection.execute(
        """
        SELECT id, line_number, description_snapshot, plan_code_snapshot,
               plan_name_snapshot, quantity, unit_price, discount_amount,
               tax_rate, tax_amount, line_total, currency
          FROM invoice_lines
         WHERE tenant_id = %s AND invoice_id = %s
         ORDER BY line_number
        """,
        (tenant, invoice),
    ).fetchall()
    keys = (
        "id", "subscriber_id", "invoice_number", "status", "currency",
        "customer_name", "customer_username", "issue_date", "due_date",
        "service_period_start", "service_period_end", "subtotal",
        "discount_total", "tax_total", "total", "created_at", "issued_at",
        "journal_entry_id", "voided_at", "voided_by", "void_reason",
        "reversal_journal_entry_id",
    )
    line_keys = (
        "id", "line_number", "description", "plan_code", "plan_name",
        "quantity", "unit_price", "discount_amount", "tax_rate",
        "tax_amount", "line_total", "currency",
    )
    return dict(zip(keys, row, strict=True)) | {
        "lines": [dict(zip(line_keys, line, strict=True)) for line in line_rows],
    }


def list_subscriber_portal_receipts(
    connection: psycopg.Connection, *, tenant_id: str, subscriber_id: str,
    limit: int = 25, offset: int = 0,
) -> dict[str, object]:
    tenant, subscriber = str(UUID(tenant_id)), str(UUID(subscriber_id))
    if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
        raise ValueError("subscriber receipt pagination is outside allowed bounds")
    where = "tenant_id = %s AND subscriber_id = %s"
    params = (tenant, subscriber)
    total = connection.execute(
        f"SELECT COUNT(*) FROM receipts WHERE {where}", params,
    ).fetchone()[0]
    rows = connection.execute(
        f"""
        SELECT id, receipt_number, source_type, amount, currency, channel,
               source_reference, source_occurred_at, issued_at
          FROM receipts
         WHERE {where}
         ORDER BY issued_at DESC, id DESC
         LIMIT %s OFFSET %s
        """,
        (*params, limit, offset),
    ).fetchall()
    keys = (
        "id", "receipt_number", "source_type", "amount", "currency", "channel",
        "source_reference", "source_occurred_at", "issued_at",
    )
    return {
        "items": [dict(zip(keys, row, strict=True)) for row in rows],
        "total": total, "limit": limit, "offset": offset,
    }


def get_subscriber_portal_receipt(
    connection: psycopg.Connection, *, tenant_id: str, subscriber_id: str,
    receipt_id: str,
) -> dict[str, object]:
    tenant, subscriber, receipt = (
        str(UUID(tenant_id)), str(UUID(subscriber_id)), str(UUID(receipt_id)),
    )
    row = connection.execute(
        """
        SELECT id, receipt_number, source_type, payment_id, refund_id,
               subscriber_id, amount, currency, channel, provider,
               external_transaction_id, source_reference, source_reason,
               subscriber_name_snapshot, subscriber_username_snapshot,
               payer_name_snapshot, source_occurred_at, issued_at, issued_by,
               journal_entry_id, created_at
          FROM receipts
         WHERE tenant_id = %s AND subscriber_id = %s AND id = %s
        """,
        (tenant, subscriber, receipt),
    ).fetchone()
    if row is None:
        raise LookupError("subscriber receipt not found")
    keys = (
        "id", "receipt_number", "source_type", "payment_id", "refund_id",
        "subscriber_id", "amount", "currency", "channel", "provider",
        "external_transaction_id", "source_reference", "source_reason",
        "subscriber_name_snapshot", "subscriber_username_snapshot",
        "payer_name_snapshot", "source_occurred_at", "issued_at", "issued_by",
        "journal_entry_id", "created_at",
    )
    return dict(zip(keys, row, strict=True))



def record_subscriber_portal_document_access(
    connection: psycopg.Connection, *, session: dict[str, object],
    action: str, remote_ip: str | None, user_agent: str | None,
    correlation_id: str | None = None,
    metadata: dict[str, object] | None = None,
) -> None:
    list_actions = {
        "subscriber_portal.invoice.list",
        "subscriber_portal.receipt.list",
    }
    document_actions = {
        "subscriber_portal.invoice.read",
        "subscriber_portal.invoice.pdf",
        "subscriber_portal.receipt.read",
        "subscriber_portal.receipt.pdf",
    }
    if action not in list_actions | document_actions:
        raise ValueError("unsupported subscriber portal audit action")
    if correlation_id is not None and (
        not isinstance(correlation_id, str)
        or not 1 <= len(correlation_id) <= 128
        or not correlation_id.isascii()
        or any(not (character.isalnum() or character in "._:-") for character in correlation_id)
    ):
        raise ValueError("subscriber portal audit correlation ID is invalid")
    if remote_ip is not None:
        if not isinstance(remote_ip, str):
            raise ValueError("subscriber portal audit remote IP is invalid")
        try:
            parsed_remote_ip = ip_address(remote_ip)
            if getattr(parsed_remote_ip, "scope_id", None) is not None:
                raise ValueError
            remote_ip = str(parsed_remote_ip)
        except ValueError:
            raise ValueError("subscriber portal audit remote IP is invalid") from None
    if user_agent is not None:
        if not isinstance(user_agent, str):
            raise ValueError("subscriber portal audit user agent is invalid")
        # User-Agent is untrusted header data. Keep printable ASCII only so
        # control characters cannot forge or split audit-log entries.
        user_agent = "".join(
            character if " " <= character <= "~" else " "
            for character in user_agent
        ).strip()[:512] or None
    audit_metadata = {} if metadata is None else metadata
    if not isinstance(audit_metadata, dict):
        raise TypeError("subscriber portal audit metadata must be an object")
    expected_keys = {"outcome", "result_count"} if action in list_actions else {"outcome"}
    if set(audit_metadata) != expected_keys:
        raise ValueError("subscriber portal audit metadata has an invalid shape")
    outcome = audit_metadata.get("outcome")
    allowed_outcomes = {"returned"} if action in list_actions else {"returned", "not_found"}
    if not isinstance(outcome, str) or outcome not in allowed_outcomes:
        raise ValueError("subscriber portal audit outcome is invalid")
    if action in list_actions:
        result_count = audit_metadata.get("result_count")
        if isinstance(result_count, bool) or not isinstance(result_count, int) or result_count < 0:
            raise ValueError("subscriber portal audit result count is invalid")
    connection.execute(
        """
        INSERT INTO subscriber_portal_audit_events (
            id, tenant_id, subscriber_id, identity_id, action,
            remote_ip, user_agent, correlation_id, metadata
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
        """,
        (
            str(uuid4()), session["tenant_id"], session["subscriber_id"],
            session["identity_id"], action, remote_ip,
            user_agent[:512] if user_agent else None,
            correlation_id[:128] if correlation_id else None,
            json.dumps(audit_metadata, separators=(",", ":"), sort_keys=True),
        ),
    )
