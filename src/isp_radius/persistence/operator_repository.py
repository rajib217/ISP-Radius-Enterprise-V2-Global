"""Persistence operations for operator identities, sessions and audit events."""
from __future__ import annotations

from typing import Any
from uuid import uuid4


def _cursor(connection: Any) -> Any:
    return connection.cursor()


def find_operator_memberships(connection: Any, *, email: str) -> list[tuple[Any, ...]]:
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT u.id, u.email, u.password_hash, u.status,
                   m.tenant_id, m.role, m.status
              FROM operator_users AS u
              LEFT JOIN operator_tenant_memberships AS m ON m.user_id = u.id
             WHERE lower(u.email) = %s
             ORDER BY m.tenant_id
            """,
            (email,),
        )
        return cursor.fetchall()
    finally:
        cursor.close()


def create_operator_session(
    connection: Any,
    *,
    user_id: str,
    tenant_id: str,
    token_hash: str,
    csrf_token_hash: str,
    expires_at: Any,
    remote_ip: str | None,
    user_agent: str | None,
    mfa_verified_at: Any | None = None,
) -> str:
    """Create a session and record whether a real MFA factor was verified."""
    session_id = str(uuid4())
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            INSERT INTO operator_sessions (
                id, tenant_id, user_id, token_hash, csrf_token_hash,
                expires_at, remote_ip, user_agent, mfa_verified_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (session_id, tenant_id, user_id, token_hash, csrf_token_hash,
             expires_at, remote_ip, user_agent[:512] if user_agent else None,
             mfa_verified_at),
        )
    finally:
        cursor.close()
    return session_id


def resolve_operator_session(connection: Any, *, token_hash: str) -> tuple[Any, ...] | None:
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT s.id, u.id, u.email, s.tenant_id, m.role, s.csrf_token_hash,
                   s.mfa_verified_at
              FROM operator_sessions AS s
              JOIN operator_users AS u ON u.id = s.user_id
              JOIN operator_tenant_memberships AS m
                ON m.tenant_id = s.tenant_id AND m.user_id = s.user_id
             WHERE s.token_hash = %s
               AND s.revoked_at IS NULL AND s.expires_at > now()\n               AND s.last_seen_at > now() - interval '30 minutes'
               AND u.status = 'active' AND m.status = 'active'
             LIMIT 1
            """,
            (token_hash,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        cursor.execute(
            "UPDATE operator_sessions SET last_seen_at = now() WHERE id = %s",
            (row[0],),
        )
        return row
    finally:
        cursor.close()


def operator_session_recently_mfa_verified(
    connection: Any, *, session_id: str, max_age_seconds: int = 600,
) -> bool:
    """Require a successful MFA ceremony within a bounded recent-authentication window."""
    if not 1 <= max_age_seconds <= 3600:
        raise ValueError("MFA recency window must be between 1 and 3600 seconds")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT 1 FROM operator_sessions
             WHERE id = %s AND revoked_at IS NULL AND expires_at > now()
               AND mfa_verified_at > now() - (%s * interval '1 second')
             LIMIT 1
            """,
            (session_id, max_age_seconds),
        )
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def revoke_operator_session(connection: Any, *, token_hash: str) -> tuple[Any, ...] | None:
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_sessions
               SET revoked_at = now()
             WHERE token_hash = %s AND revoked_at IS NULL
            RETURNING id, tenant_id, user_id
            """,
            (token_hash,),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def insert_operator_audit_event(
    connection: Any,
    *,
    tenant_id: str | None,
    actor_user_id: str | None,
    actor_kind: str,
    action: str,
    remote_ip: str | None = None,
    correlation_id: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> str:
    import json

    event_id = str(uuid4())
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            INSERT INTO operator_audit_events (
                id, tenant_id, actor_user_id, actor_kind, action,
                target_type, target_id, correlation_id, remote_ip, metadata
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            """,
            (event_id, tenant_id, actor_user_id, actor_kind, action,
             target_type, target_id, correlation_id, remote_ip,
             json.dumps(metadata or {}, separators=(",", ":"))),
        )
    finally:
        cursor.close()
    return event_id



def consume_api_rate_limit(
    connection: Any, *, key_hash: str, limit: int, window_seconds: int
) -> tuple[bool, int, int]:
    """Atomically consume a shared fixed-window request slot.

    Only a SHA-256 key digest is persisted. The counter and expiry are updated in
    one PostgreSQL statement, so all API workers observe the same limit.
    """
    if (
        len(key_hash) != 64
        or any(character not in "0123456789abcdef" for character in key_hash)
    ):
        raise ValueError("key_hash must be a lowercase SHA-256 digest")
    if not 1 <= limit <= 1_000_000:
        raise ValueError("limit must be between 1 and 1000000")
    if not 1 <= window_seconds <= 86400:
        raise ValueError("window_seconds must be between 1 and 86400")

    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            INSERT INTO api_rate_limits (
                key_hash, window_started_at, request_count, expires_at, updated_at
            ) VALUES (%s, now(), 1, now() + (%s * interval '1 second'), now())
            ON CONFLICT (key_hash) DO UPDATE SET
                request_count = CASE
                    WHEN api_rate_limits.expires_at <= now() THEN 1
                    ELSE LEAST(api_rate_limits.request_count + 1, %s) END,
                window_started_at = CASE
                    WHEN api_rate_limits.expires_at <= now() THEN now()
                    ELSE api_rate_limits.window_started_at END,
                expires_at = CASE
                    WHEN api_rate_limits.expires_at <= now()
                    THEN now() + (%s * interval '1 second')
                    ELSE api_rate_limits.expires_at END,
                updated_at = now()
            RETURNING request_count,
                GREATEST(1, CEIL(EXTRACT(EPOCH FROM expires_at - now()))::integer)
            """,
            (key_hash, window_seconds, limit + 1, window_seconds),
        )
        row = cursor.fetchone()
        if row is None:
            raise RuntimeError("rate-limit counter did not return a result")
        request_count, retry_after = int(row[0]), int(row[1])
        return request_count <= limit, max(0, limit - request_count), retry_after
    finally:
        cursor.close()


def prune_expired_api_rate_limits(connection: Any, *, batch_size: int = 1000) -> int:
    """Delete a bounded batch of expired rate-limit keys for scheduled maintenance."""
    if not 1 <= batch_size <= 10000:
        raise ValueError("batch_size must be between 1 and 10000")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            WITH expired AS (
                SELECT key_hash FROM api_rate_limits
                 WHERE expires_at < now() - interval '1 hour'
                 ORDER BY expires_at
                 LIMIT %s
                 FOR UPDATE SKIP LOCKED
            )
            DELETE FROM api_rate_limits AS limits
             USING expired
             WHERE limits.key_hash = expired.key_hash
            """,
            (batch_size,),
        )
        return cursor.rowcount
    finally:
        cursor.close()


def operator_login_rate_limited(
    connection: Any, *, email_hash: str, ip_hash: str
) -> bool:
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT 1 FROM operator_login_attempts
             WHERE locked_until > now()
               AND ((scope = 'email' AND identifier_hash = %s)
                 OR (scope = 'ip' AND identifier_hash = %s))
             LIMIT 1
            """,
            (email_hash, ip_hash),
        )
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def record_operator_login_failure(
    connection: Any, *, email_hash: str, ip_hash: str
) -> None:
    cursor = _cursor(connection)
    try:
        for scope, identifier_hash in (("email", email_hash), ("ip", ip_hash)):
            cursor.execute(
                """
                INSERT INTO operator_login_attempts (
                    scope, identifier_hash, failed_attempts,
                    window_started_at, updated_at
                ) VALUES (%s, %s, 1, now(), now())
                ON CONFLICT (scope, identifier_hash) DO UPDATE SET
                    failed_attempts = CASE
                        WHEN operator_login_attempts.window_started_at < now() - interval '15 minutes'
                        THEN 1 ELSE operator_login_attempts.failed_attempts + 1 END,
                    window_started_at = CASE
                        WHEN operator_login_attempts.window_started_at < now() - interval '15 minutes'
                        THEN now() ELSE operator_login_attempts.window_started_at END,
                    locked_until = CASE
                        WHEN (CASE
                            WHEN operator_login_attempts.window_started_at < now() - interval '15 minutes'
                            THEN 1 ELSE operator_login_attempts.failed_attempts + 1 END) >= 5
                        THEN now() + interval '15 minutes' ELSE NULL END,
                    updated_at = now()
                """,
                (scope, identifier_hash),
            )
    finally:
        cursor.close()


def clear_operator_login_failures(
    connection: Any, *, email_hash: str, ip_hash: str
) -> None:
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            DELETE FROM operator_login_attempts
             WHERE (scope = 'email' AND identifier_hash = %s)
                OR (scope = 'ip' AND identifier_hash = %s)
            """,
            (email_hash, ip_hash),
        )
    finally:
        cursor.close()



def create_operator_login_mfa_challenge(
    connection: Any, *, user_id: str, tenant_id: str, challenge_hash: str,
    origin: str, rp_id: str, expires_at: Any, method: str = "webauthn",
) -> str:
    """Persist a login challenge bound to both operator and selected tenant."""
    challenge_id = str(uuid4())
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            INSERT INTO operator_mfa_challenges
                (id, user_id, tenant_id, challenge_hash, method, origin, rp_id, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (challenge_id, user_id, tenant_id, challenge_hash, method, origin, rp_id, expires_at),
        )
    finally:
        cursor.close()
    return challenge_id


def find_pending_operator_login_mfa_challenge(
    connection: Any, *, challenge_hash: str, origin: str, rp_id: str,
    method: str = "webauthn",
) -> tuple[Any, ...] | None:
    """Fetch an unconsumed login challenge and its server-bound tenant."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT id, user_id, tenant_id
              FROM operator_mfa_challenges
             WHERE challenge_hash = %s AND method = %s
               AND tenant_id IS NOT NULL AND origin = %s AND rp_id = %s
               AND consumed_at IS NULL AND expires_at > now() AND failed_attempts < 5
             LIMIT 1 FOR UPDATE
            """,
            (challenge_hash, method, origin, rp_id),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def consume_operator_login_mfa_challenge(
    connection: Any, *, challenge_hash: str, origin: str, rp_id: str,
    method: str = "webauthn",
) -> tuple[Any, ...] | None:
    """Atomically consume a login challenge and return its bound identity/tenant."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_mfa_challenges
               SET consumed_at = now()
             WHERE challenge_hash = %s AND method = %s AND tenant_id IS NOT NULL
               AND origin = %s AND rp_id = %s AND consumed_at IS NULL
               AND expires_at > now() AND failed_attempts < 5
            RETURNING id, user_id, tenant_id
            """,
            (challenge_hash, method, origin, rp_id),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def find_operator_tenant_membership(
    connection: Any, *, user_id: str, tenant_id: str,
) -> tuple[Any, ...] | None:
    """Resolve an active user and tenant membership after MFA succeeds."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT u.email, m.role
              FROM operator_users AS u
              JOIN operator_tenant_memberships AS m ON m.user_id = u.id
             WHERE u.id = %s AND m.tenant_id = %s
               AND u.status = 'active' AND m.status = 'active'
             LIMIT 1
            """,
            (user_id, tenant_id),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def create_operator_mfa_challenge(
    connection: Any, *, user_id: str, challenge_hash: str, method: str,
    origin: str, rp_id: str, expires_at: Any,
) -> str:
    """Persist only a challenge digest; database limits its lifetime to five minutes."""
    challenge_id = str(uuid4())
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            INSERT INTO operator_mfa_challenges
                (id, user_id, challenge_hash, method, origin, rp_id, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (challenge_id, user_id, challenge_hash, method, origin, rp_id, expires_at),
        )
    finally:
        cursor.close()
    return challenge_id


def consume_operator_mfa_challenge(
    connection: Any, *, challenge_hash: str, method: str, origin: str, rp_id: str,
) -> tuple[Any, ...] | None:
    """Atomically consume a valid challenge once, bound to method and browser origin."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_mfa_challenges
               SET consumed_at = now()
             WHERE challenge_hash = %s AND method = %s AND origin = %s AND rp_id = %s
               AND consumed_at IS NULL AND expires_at > now() AND failed_attempts < 5
            RETURNING id, user_id
            """,
            (challenge_hash, method, origin, rp_id),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def record_operator_mfa_challenge_failure(connection: Any, *, challenge_hash: str) -> bool:
    """Increment bounded challenge failures without extending challenge lifetime."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_mfa_challenges
               SET failed_attempts = failed_attempts + 1
             WHERE challenge_hash = %s AND consumed_at IS NULL
               AND expires_at > now() AND failed_attempts < 5
            RETURNING id
            """,
            (challenge_hash,),
        )
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def create_operator_totp_factor(
    connection: Any, *, factor_id: str, user_id: str, ciphertext: bytes, nonce: bytes,
    wrapped_data_key: bytes, key_version: str, pending_expires_at: Any,
) -> str:
    """Persist only encrypted TOTP material as a pending factor."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_totp_factors
               SET status = 'revoked', revoked_at = now()
             WHERE user_id = %s AND status = 'pending'
            """,
            (user_id,),
        )
        cursor.execute(
            """
            INSERT INTO operator_totp_factors (
                id, user_id, secret_ciphertext, nonce, wrapped_data_key,
                key_version, status, pending_expires_at
            ) VALUES (%s, %s, %s, %s, %s, %s, 'pending', %s)
            """,
            (factor_id, user_id, ciphertext, nonce, wrapped_data_key, key_version, pending_expires_at),
        )
    finally:
        cursor.close()
    return factor_id


def find_pending_operator_totp_factor(
    connection: Any, *, factor_id: str, user_id: str,
) -> tuple[Any, ...] | None:
    """Fetch an unexpired pending factor owned by the operator."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT id, user_id, secret_ciphertext, nonce, wrapped_data_key, key_version
              FROM operator_totp_factors
             WHERE id = %s AND user_id = %s AND status = 'pending'
               AND pending_expires_at > now()
             LIMIT 1
            """,
            (factor_id, user_id),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def find_active_operator_totp_factor(
    connection: Any, *, user_id: str,
) -> tuple[Any, ...] | None:
    """Fetch the single active encrypted TOTP factor for an operator."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT id, user_id, secret_ciphertext, nonce, wrapped_data_key, key_version
              FROM operator_totp_factors
             WHERE user_id = %s AND status = 'active'
             LIMIT 1
            """,
            (user_id,),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def record_operator_totp_enrollment_failure(
    connection: Any, *, factor_id: str, user_id: str,
) -> int | None:
    """Bound pending-factor verification attempts and revoke after five failures."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_totp_factors
               SET enrollment_failed_attempts = enrollment_failed_attempts + 1,
                   status = CASE WHEN enrollment_failed_attempts + 1 >= 5
                                 THEN 'revoked' ELSE 'pending' END,
                   revoked_at = CASE WHEN enrollment_failed_attempts + 1 >= 5
                                     THEN now() ELSE NULL END
             WHERE id = %s AND user_id = %s AND status = 'pending'
               AND pending_expires_at > now() AND enrollment_failed_attempts < 5
            RETURNING enrollment_failed_attempts
            """,
            (factor_id, user_id),
        )
        row = cursor.fetchone()
        return int(row[0]) if row is not None else None
    finally:
        cursor.close()


def activate_operator_totp_factor(
    connection: Any, *, factor_id: str, user_id: str, accepted_step: int,
) -> bool:
    """Activate a verified pending factor and consume its enrollment time step."""
    if accepted_step < 0:
        raise ValueError("TOTP time step must be non-negative")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_totp_factors
               SET status = 'active', pending_expires_at = NULL,
                   activated_at = now(), last_accepted_step = %s
             WHERE id = %s AND user_id = %s AND status = 'pending'
               AND pending_expires_at > now()
            RETURNING id
            """,
            (accepted_step, factor_id, user_id),
        )
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def accept_operator_totp_step(
    connection: Any, *, factor_id: str, user_id: str, time_step: int,
) -> bool:
    """Atomically accept a TOTP time step once; reject replayed or older steps."""
    if time_step < 0:
        raise ValueError("TOTP time step must be non-negative")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_totp_factors
               SET last_accepted_step = %s, last_used_at = now()
             WHERE id = %s AND user_id = %s AND status = 'active'
               AND last_accepted_step < %s
            RETURNING id
            """,
            (time_step, factor_id, user_id, time_step),
        )
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def consume_operator_recovery_code(
    connection: Any, *, user_id: str, code_hash: str,
) -> str | None:
    """Consume one recovery digest atomically and return its batch identifier."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_mfa_recovery_codes
               SET consumed_at = now()
             WHERE user_id = %s AND code_hash = %s AND consumed_at IS NULL
            RETURNING batch_id
            """,
            (user_id, code_hash),
        )
        row = cursor.fetchone()
        return str(row[0]) if row is not None else None
    finally:
        cursor.close()


def revoke_operator_mfa_challenges(connection: Any, *, user_id: str) -> int:
    """Invalidate outstanding MFA challenges after a factor reset."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_mfa_challenges SET consumed_at = now()
             WHERE user_id = %s AND consumed_at IS NULL
            """,
            (user_id,),
        )
        return cursor.rowcount
    finally:
        cursor.close()


def revoke_operator_sessions_for_user(connection: Any, *, user_id: str) -> int:
    """Revoke every active browser session after MFA recovery or factor reset."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_sessions SET revoked_at = now()
             WHERE user_id = %s AND revoked_at IS NULL
            """,
            (user_id,),
        )
        return cursor.rowcount
    finally:
        cursor.close()



def create_operator_webauthn_credential(
    connection: Any, *, user_id: str, credential_id: bytes, public_key: bytes,
    sign_count: int, transports: list[str], backup_eligible: bool, backup_state: bool,
) -> str:
    """Persist a verified credential; authenticator private keys are never stored."""
    if not credential_id or len(credential_id) > 1024:
        raise ValueError("WebAuthn credential ID length is invalid")
    if not public_key or len(public_key) > 8192:
        raise ValueError("WebAuthn public key length is invalid")
    if sign_count < 0 or (backup_state and not backup_eligible):
        raise ValueError("WebAuthn authenticator metadata is invalid")
    credential_row_id = str(uuid4())
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            INSERT INTO operator_webauthn_credentials (
                id, user_id, credential_id, public_key, sign_count, transports,
                backup_eligible, backup_state
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (credential_row_id, user_id, credential_id, public_key, sign_count,
             transports, backup_eligible, backup_state),
        )
    finally:
        cursor.close()
    return credential_row_id


def find_active_operator_webauthn_credential(
    connection: Any, *, credential_id: bytes,
) -> tuple[Any, ...] | None:
    """Fetch public verification material for an active credential ID."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT id, user_id, public_key, sign_count, backup_eligible, backup_state
              FROM operator_webauthn_credentials
             WHERE credential_id = %s AND status = 'active'
             LIMIT 1
             FOR UPDATE
            """,
            (credential_id,),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def update_operator_webauthn_credential_after_assertion(
    connection: Any, *, credential_row_id: str, user_id: str, new_sign_count: int,
    backup_eligible: bool, backup_state: bool,
) -> bool:
    """Update metadata only after successful assertion verification."""
    if new_sign_count < 0 or (backup_state and not backup_eligible):
        raise ValueError("WebAuthn authenticator metadata is invalid")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_webauthn_credentials
               SET sign_count = GREATEST(sign_count, %s),
                   backup_eligible = %s, backup_state = %s, last_used_at = now()
             WHERE id = %s AND user_id = %s AND status = 'active'
            RETURNING id
            """,
            (new_sign_count, backup_eligible, backup_state, credential_row_id, user_id),
        )
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def revoke_operator_webauthn_credential(
    connection: Any, *, user_id: str, credential_row_id: str,
) -> bool:
    """Revoke one credential owned by the specified operator."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            UPDATE operator_webauthn_credentials
               SET status = 'revoked', revoked_at = now()
             WHERE id = %s AND user_id = %s AND status = 'active'
            RETURNING id
            """,
            (credential_row_id, user_id),
        )
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def find_pending_operator_mfa_challenge(
    connection: Any, *, challenge_hash: str, method: str, origin: str, rp_id: str,
) -> tuple[Any, ...] | None:
    """Find an unconsumed, unexpired challenge without consuming it."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT id, user_id
              FROM operator_mfa_challenges
             WHERE challenge_hash = %s AND method = %s AND origin = %s AND rp_id = %s
               AND consumed_at IS NULL AND expires_at > now() AND failed_attempts < 5
             LIMIT 1
            """,
            (challenge_hash, method, origin, rp_id),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def list_active_operator_webauthn_credential_ids(
    connection: Any, *, user_id: str,
) -> tuple[bytes, ...]:
    """Return active credential IDs for exclusion during passkey enrollment."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT credential_id
              FROM operator_webauthn_credentials
             WHERE user_id = %s AND status = 'active'
             ORDER BY created_at, id
            """,
            (user_id,),
        )
        return tuple(row[0] for row in cursor.fetchall())
    finally:
        cursor.close()


def find_operator_password_hash(connection: Any, *, user_id: str) -> tuple[str, str] | None:
    """Fetch active operator password material for a fresh-authentication check."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """
            SELECT password_hash, status
              FROM operator_users
             WHERE id = %s
             LIMIT 1
            """,
            (user_id,),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def replace_operator_recovery_codes(connection: Any, *, user_id: str, batch_id: str, code_hashes: list[str]) -> None:
    """Replace the current batch and persist only one-way digests."""
    if len(code_hashes) != 10 or any(
        len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value)
        for value in code_hashes
    ):
        raise ValueError("exactly ten SHA-256 recovery digests are required")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            "UPDATE operator_mfa_recovery_codes SET consumed_at = now() WHERE user_id = %s AND consumed_at IS NULL",
            (user_id,),
        )
        for digest in code_hashes:
            cursor.execute(
                """INSERT INTO operator_mfa_recovery_codes (id, user_id, batch_id, code_hash)
                   VALUES (%s, %s, %s, %s)""",
                (str(uuid4()), user_id, batch_id, digest),
            )
    finally:
        cursor.close()


def has_available_operator_recovery_codes(connection: Any, *, user_id: str) -> bool:
    cursor = _cursor(connection)
    try:
        cursor.execute(
            "SELECT 1 FROM operator_mfa_recovery_codes WHERE user_id = %s AND consumed_at IS NULL LIMIT 1",
            (user_id,),
        )
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def create_operator_factor_reset_request(
    connection: Any, *, request_id: str, tenant_id: str, target_user_id: str,
    requester_user_id: str, reason: str, expires_at: Any,
) -> bool:
    """Create a request for another active member of the same tenant."""
    if requester_user_id == target_user_id or not reason.strip() or len(reason) > 500:
        return False
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """INSERT INTO operator_mfa_reset_requests
                   (id, tenant_id, target_user_id, requester_user_id, reason, expires_at)
               SELECT %s, %s, %s, %s, %s, %s
                WHERE EXISTS (SELECT 1 FROM operator_tenant_memberships
                    WHERE tenant_id = %s AND user_id = %s AND status = 'active')
                  AND (SELECT count(*) FROM operator_tenant_memberships
                    WHERE user_id = %s AND status = 'active') = 1
               ON CONFLICT DO NOTHING""",
            (request_id, tenant_id, target_user_id, requester_user_id,
             reason.strip(), expires_at, tenant_id, target_user_id, target_user_id),
        )
        return cursor.rowcount == 1
    finally:
        cursor.close()


def approve_operator_factor_reset(
    connection: Any, *, request_id: str, tenant_id: str, approver_user_id: str,
) -> str | None:
    """Execute a dual-control reset atomically in the caller's transaction."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """UPDATE operator_mfa_reset_requests AS r
                  SET status = 'approved', approver_user_id = %s, approved_at = now()
                WHERE r.id = %s AND r.tenant_id = %s AND r.status = 'pending'
                  AND r.expires_at > now() AND r.requester_user_id <> %s
                  AND r.target_user_id <> %s
                  AND EXISTS (SELECT 1 FROM operator_tenant_memberships AS m
                    WHERE m.tenant_id = r.tenant_id AND m.user_id = %s
                      AND m.status = 'active' AND m.role IN ('owner', 'admin'))
                  AND EXISTS (SELECT 1 FROM operator_tenant_memberships AS requester
                    WHERE requester.tenant_id = r.tenant_id
                      AND requester.user_id = r.requester_user_id
                      AND requester.status = 'active'
                      AND requester.role IN ('owner', 'admin'))
                RETURNING r.target_user_id""",
            (approver_user_id, request_id, tenant_id, approver_user_id,
             approver_user_id, approver_user_id),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        target = str(row[0])
        cursor.execute(
            """UPDATE operator_totp_factors SET status = 'revoked',
                      revoked_at = now(), pending_expires_at = NULL
                WHERE user_id = %s AND status IN ('active', 'pending')""", (target,),
        )
        cursor.execute(
            """UPDATE operator_webauthn_credentials SET status = 'revoked', revoked_at = now()
                WHERE user_id = %s AND status = 'active'""", (target,),
        )
        cursor.execute(
            "UPDATE operator_mfa_recovery_codes SET consumed_at = now() WHERE user_id = %s AND consumed_at IS NULL",
            (target,),
        )
        cursor.execute(
            "UPDATE operator_mfa_challenges SET consumed_at = now() WHERE user_id = %s AND consumed_at IS NULL",
            (target,),
        )
        cursor.execute(
            "UPDATE operator_sessions SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL",
            (target,),
        )
        cursor.execute(
            "UPDATE operator_mfa_reset_requests SET status = 'completed', completed_at = now() WHERE id = %s AND status = 'approved'",
            (request_id,),
        )
        return target
    finally:
        cursor.close()


def issue_operator_provisioning_invitation(
    connection: Any, *, invitation_id: str, tenant_id: str, target_user_id: str,
    issuer_user_id: str, token_hash: str, expires_at: Any,
) -> bool:
    """Issue an invitation only from an active admin to an eligible staff member."""
    if target_user_id == issuer_user_id or len(token_hash) != 64:
        return False
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """INSERT INTO operator_mfa_provisioning_invitations
                   (id, tenant_id, target_user_id, issuer_user_id, token_hash, expires_at, approval_required)
               SELECT %s, %s, %s, %s, %s, %s,
                      EXISTS (
                        SELECT 1 FROM operator_tenant_memberships AS privileged_target
                         WHERE privileged_target.tenant_id = %s
                           AND privileged_target.user_id = %s
                           AND privileged_target.status = 'active'
                           AND privileged_target.role IN ('owner', 'admin')
                      )
                WHERE EXISTS (
                    SELECT 1 FROM operator_tenant_memberships AS issuer
                     WHERE issuer.tenant_id = %s AND issuer.user_id = %s
                       AND issuer.status = 'active' AND issuer.role IN ('owner', 'admin')
                )
                  AND EXISTS (
                    SELECT 1 FROM operator_tenant_memberships AS target
                     JOIN operator_users AS u ON u.id = target.user_id
                     WHERE target.tenant_id = %s AND target.user_id = %s
                       AND target.status = 'active' AND u.status = 'active'
                )
                  AND NOT EXISTS (
                    SELECT 1 FROM operator_totp_factors
                     WHERE user_id = %s AND status = 'active'
                  )
                  AND NOT EXISTS (
                    SELECT 1 FROM operator_webauthn_credentials
                     WHERE user_id = %s AND status = 'active'
                  )
               ON CONFLICT DO NOTHING""",
            (invitation_id, tenant_id, target_user_id, issuer_user_id, token_hash,
             expires_at, tenant_id, target_user_id, tenant_id, issuer_user_id,
             tenant_id, target_user_id, target_user_id, target_user_id),
        )
        return cursor.rowcount == 1
    finally:
        cursor.close()


def consume_operator_provisioning_invitation(
    connection: Any, *, token_hash: str,
) -> tuple[Any, ...] | None:
    """Atomically redeem an invitation and return the target's restricted identity."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """UPDATE operator_mfa_provisioning_invitations AS invitation
                  SET consumed_at = now()
                 FROM operator_users AS u, operator_tenant_memberships AS membership
                WHERE invitation.token_hash = %s
                  AND invitation.target_user_id = u.id
                  AND membership.tenant_id = invitation.tenant_id
                  AND membership.user_id = invitation.target_user_id
                  AND u.status = 'active' AND membership.status = 'active'
                  AND invitation.expires_at > now()
                  AND invitation.consumed_at IS NULL
                  AND invitation.revoked_at IS NULL
                  AND (invitation.approval_required = false OR invitation.approved_at IS NOT NULL)
                  AND EXISTS (
                    SELECT 1 FROM operator_tenant_memberships AS issuer
                     WHERE issuer.tenant_id = invitation.tenant_id
                       AND issuer.user_id = invitation.issuer_user_id
                       AND issuer.status = 'active'
                       AND issuer.role IN ('owner', 'admin')
                  )
                  AND NOT EXISTS (
                    SELECT 1 FROM operator_totp_factors
                     WHERE user_id = invitation.target_user_id AND status = 'active'
                  )
                  AND NOT EXISTS (
                    SELECT 1 FROM operator_webauthn_credentials
                     WHERE user_id = invitation.target_user_id AND status = 'active'
                  )
                RETURNING invitation.id, invitation.tenant_id,
                          invitation.target_user_id, u.email, membership.role""",
            (token_hash,),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def create_operator_provisioning_session(
    connection: Any, *, session_id: str, invitation_id: str, tenant_id: str,
    user_id: str, token_hash: str, expires_at: Any,
) -> bool:
    """Create a ten-minute restricted enrollment context; never a normal session."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """INSERT INTO operator_mfa_provisioning_sessions
                   (id, invitation_id, tenant_id, user_id, token_hash, expires_at)
               SELECT %s, %s, %s, %s, %s, %s
                WHERE EXISTS (
                    SELECT 1 FROM operator_mfa_provisioning_invitations
                     WHERE id = %s AND tenant_id = %s AND target_user_id = %s
                       AND consumed_at IS NOT NULL AND revoked_at IS NULL
                       AND (approval_required = false OR approved_at IS NOT NULL)
                )
               ON CONFLICT DO NOTHING""",
            (session_id, invitation_id, tenant_id, user_id, token_hash, expires_at,
             invitation_id, tenant_id, user_id),
        )
        return cursor.rowcount == 1
    finally:
        cursor.close()


def resolve_operator_provisioning_session(
    connection: Any, *, token_hash: str,
) -> tuple[Any, ...] | None:
    """Resolve only an unexpired, incomplete enrollment-only context."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """SELECT s.id, s.invitation_id, s.tenant_id, s.user_id, u.email,
                      membership.role
                 FROM operator_mfa_provisioning_sessions AS s
                 JOIN operator_users AS u ON u.id = s.user_id
                 JOIN operator_tenant_memberships AS membership
                   ON membership.tenant_id = s.tenant_id AND membership.user_id = s.user_id
                WHERE s.token_hash = %s AND s.expires_at > now()
                  AND s.completed_at IS NULL AND s.revoked_at IS NULL
                  AND u.status = 'active' AND membership.status = 'active'""",
            (token_hash,),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def complete_operator_provisioning_session(
    connection: Any, *, session_id: str, user_id: str,
) -> bool:
    """Consume a restricted context exactly once after factor activation."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """UPDATE operator_mfa_provisioning_sessions
                  SET completed_at = now()
                WHERE id = %s AND user_id = %s AND expires_at > now()
                  AND completed_at IS NULL AND revoked_at IS NULL""",
            (session_id, user_id),
        )
        return cursor.rowcount == 1
    finally:
        cursor.close()
    

def approve_operator_provisioning_invitation(
    connection: Any, *, invitation_id: str, tenant_id: str, approver_user_id: str,
) -> str | None:
    """Approve privileged first-factor provisioning under strict two-person control."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """UPDATE operator_mfa_provisioning_invitations AS invitation
                  SET approved_by_user_id = %s, approved_at = now()
                WHERE invitation.id = %s AND invitation.tenant_id = %s
                  AND invitation.approval_required = true
                  AND invitation.approved_at IS NULL
                  AND invitation.consumed_at IS NULL AND invitation.revoked_at IS NULL
                  AND invitation.expires_at > now()
                  AND invitation.issuer_user_id <> %s
                  AND invitation.target_user_id <> %s
                  AND EXISTS (
                    SELECT 1 FROM operator_tenant_memberships AS approver
                     WHERE approver.tenant_id = invitation.tenant_id
                       AND approver.user_id = %s AND approver.status = 'active'
                       AND approver.role IN ('owner', 'admin')
                  )
                  AND EXISTS (
                    SELECT 1 FROM operator_tenant_memberships AS issuer
                     WHERE issuer.tenant_id = invitation.tenant_id
                       AND issuer.user_id = invitation.issuer_user_id
                       AND issuer.status = 'active' AND issuer.role IN ('owner', 'admin')
                  )
                  AND EXISTS (
                    SELECT 1 FROM operator_tenant_memberships AS target
                     WHERE target.tenant_id = invitation.tenant_id
                       AND target.user_id = invitation.target_user_id
                       AND target.status = 'active' AND target.role IN ('owner', 'admin')
                  )
                RETURNING invitation.target_user_id""",
            (approver_user_id, invitation_id, tenant_id, approver_user_id,
             approver_user_id, approver_user_id),
        )
        row = cursor.fetchone()
        return str(row[0]) if row is not None else None
    finally:
        cursor.close()


def list_operator_mfa_reset_requests(
    connection: Any, *, tenant_id: str, limit: int = 50,
) -> list[tuple[Any, ...]]:
    """List pending reset requests in one tenant for authorized administrators."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """SELECT r.id, r.target_user_id, target.email,
                      r.requester_user_id, requester.email, r.reason,
                      r.requested_at, r.expires_at
                 FROM operator_mfa_reset_requests AS r
                 JOIN operator_users AS target ON target.id = r.target_user_id
                 JOIN operator_users AS requester ON requester.id = r.requester_user_id
                WHERE r.tenant_id = %s AND r.status = 'pending'
                  AND r.expires_at > now()
                ORDER BY r.requested_at, r.id LIMIT %s""",
            (tenant_id, limit),
        )
        return cursor.fetchall()
    finally:
        cursor.close()


def list_operator_provisioning_approvals(
    connection: Any, *, tenant_id: str, limit: int = 50,
) -> list[tuple[Any, ...]]:
    """List privileged first-factor invitations awaiting a second administrator."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """SELECT invitation.id, invitation.target_user_id, target.email,
                      invitation.issuer_user_id, issuer.email,
                      invitation.created_at, invitation.expires_at
                 FROM operator_mfa_provisioning_invitations AS invitation
                 JOIN operator_users AS target ON target.id = invitation.target_user_id
                 JOIN operator_users AS issuer ON issuer.id = invitation.issuer_user_id
                WHERE invitation.tenant_id = %s
                  AND invitation.approval_required = true
                  AND invitation.approved_at IS NULL
                  AND invitation.consumed_at IS NULL
                  AND invitation.revoked_at IS NULL
                  AND invitation.expires_at > now()
                ORDER BY invitation.created_at, invitation.id LIMIT %s""",
            (tenant_id, limit),
        )
        return cursor.fetchall()
    finally:
        cursor.close()


def count_available_operator_recovery_codes(
    connection: Any, *, user_id: str,
) -> int:
    """Return only the caller's remaining recovery-code count, never code material."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """SELECT count(*) FROM operator_mfa_recovery_codes
                WHERE user_id = %s AND consumed_at IS NULL""",
            (user_id,),
        )
        row = cursor.fetchone()
        return int(row[0]) if row is not None else 0
    finally:
        cursor.close()


def enqueue_operator_security_notification(
    connection: Any, *, notification_id: str, tenant_id: str,
    recipient_user_id: str, event_type: str, dedupe_key: str,
    payload: dict[str, Any] | None = None,
) -> bool:
    """Persist a non-secret alert for a separate notification delivery worker."""
    import json

    allowed_events = {
        "mfa.recovery_code.redeemed",
        "mfa.factor_reset.requested",
        "mfa.factor_reset.completed",
        "mfa.privileged_provisioning.pending_approval",
        "mfa.privileged_provisioning.approved",
        "mfa.provisioning_invitation.revoked",
        "billing.risk_review.requested",
        "billing.risk_review.cleared",
        "billing.risk_review.rejected",
    }
    if event_type not in allowed_events or not dedupe_key or len(dedupe_key) > 160:
        return False
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """INSERT INTO operator_security_notification_outbox
                   (id, tenant_id, recipient_user_id, event_type, dedupe_key, payload)
               VALUES (%s, %s, %s, %s, %s, %s::jsonb)
               ON CONFLICT (dedupe_key) DO NOTHING""",
            (notification_id, tenant_id, recipient_user_id, event_type, dedupe_key,
             json.dumps(payload or {}, separators=(",", ":"))),
        )
        return cursor.rowcount == 1
    finally:
        cursor.close()


def find_operator_provisioning_invitation_approval_required(
    connection: Any, *, invitation_id: str, tenant_id: str,
) -> bool | None:
    """Return approval requirement only to the issuing tenant context."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """SELECT approval_required, approved_at IS NOT NULL
                 FROM operator_mfa_provisioning_invitations
                WHERE id = %s AND tenant_id = %s""",
            (invitation_id, tenant_id),
        )
        row = cursor.fetchone()
        return None if row is None else bool(row[0] and not row[1])
    finally:
        cursor.close()


def revoke_operator_provisioning_invitation(
    connection: Any, *, invitation_id: str, tenant_id: str,
) -> str | None:
    """Revoke an unclaimed invitation and every restricted session tied to it."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """WITH revoked AS (
                   UPDATE operator_mfa_provisioning_invitations
                      SET revoked_at = now()
                    WHERE id = %s AND tenant_id = %s
                      AND consumed_at IS NULL AND revoked_at IS NULL
                    RETURNING id, target_user_id
               ),
               sessions_revoked AS (
                   UPDATE operator_mfa_provisioning_sessions AS session
                      SET revoked_at = now()
                     FROM revoked
                    WHERE session.invitation_id = revoked.id
                    RETURNING session.id
               )
               SELECT revoked.target_user_id
                 FROM revoked LEFT JOIN sessions_revoked ON true
                LIMIT 1""",
            (invitation_id, tenant_id),
        )
        row = cursor.fetchone()
        return str(row[0]) if row is not None else None
    finally:
        cursor.close()


def lease_operator_security_notifications(
    connection: Any, *, limit: int = 10, lease_seconds: int = 60,
    max_attempts: int = 8,
) -> list[tuple[Any, ...]]:
    """Claim due notifications atomically; concurrent workers skip locked rows."""
    if not 1 <= limit <= 100 or not 5 <= lease_seconds <= 300:
        raise ValueError("notification lease bounds are invalid")
    if not 1 <= max_attempts <= 20:
        raise ValueError("max_attempts must be between 1 and 20")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """UPDATE operator_security_notification_outbox
                  SET status = 'dead_letter', lease_token = NULL,
                      lease_expires_at = NULL, last_error_code = 'max_attempts_exhausted'
                WHERE status = 'processing' AND lease_expires_at <= now()
                  AND attempts >= %s""",
            (max_attempts,),
        )
        cursor.execute(
            """WITH candidates AS (
                   SELECT id FROM operator_security_notification_outbox
                    WHERE attempts < %s AND (
                        (status = 'pending' AND next_attempt_at <= now())
                        OR (status = 'processing' AND lease_expires_at <= now())
                    )
                    ORDER BY next_attempt_at, created_at, id
                    LIMIT %s FOR UPDATE SKIP LOCKED
               )
               UPDATE operator_security_notification_outbox AS notification
                  SET status = 'processing', attempts = notification.attempts + 1,
                      lease_token = gen_random_uuid(),
                      lease_expires_at = now() + (%s * interval '1 second')
                 FROM candidates
                WHERE notification.id = candidates.id
               RETURNING notification.id, notification.tenant_id,
                         notification.recipient_user_id, notification.event_type,
                         notification.payload, notification.attempts,
                         notification.lease_token""",
            (max_attempts, limit, lease_seconds),
        )
        return cursor.fetchall()
    finally:
        cursor.close()


def finish_operator_security_notification(
    connection: Any, *, notification_id: str, lease_token: str,
    outcome: str, retry_after_seconds: int | None = None,
    error_code: str | None = None,
) -> bool:
    """Finish only the row held by this lease; stale workers cannot overwrite newer work."""
    if outcome not in {"delivered", "retry", "dead_letter"}:
        raise ValueError("invalid notification outcome")
    if outcome == "retry" and (
        retry_after_seconds is None or not 1 <= retry_after_seconds <= 86400
    ):
        raise ValueError("retry delay must be between 1 and 86400 seconds")
    status = "pending" if outcome == "retry" else outcome
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """UPDATE operator_security_notification_outbox
                  SET status = %s,
                      delivered_at = CASE WHEN %s = 'delivered' THEN now() ELSE NULL END,
                      next_attempt_at = CASE WHEN %s = 'retry'
                          THEN now() + (%s * interval '1 second') ELSE next_attempt_at END,
                      last_error_code = %s,
                      lease_token = NULL, lease_expires_at = NULL
                WHERE id = %s AND status = 'processing' AND lease_token = %s
                  AND lease_expires_at > now()
            RETURNING id""",
            (status, outcome, outcome, retry_after_seconds or 0,
             error_code, notification_id, lease_token),
        )
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def create_operator_provisioning_webauthn_challenge(
    connection: Any, *, challenge_id: str, session_id: str, tenant_id: str,
    user_id: str, challenge_hash: str, origin: str, rp_id: str, expires_at: Any,
) -> None:
    """Persist a passkey ceremony bound to one restricted provisioning session."""
    if len(challenge_hash) != 64 or any(ch not in "0123456789abcdef" for ch in challenge_hash):
        raise ValueError("WebAuthn challenge hash must be a SHA-256 digest")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """INSERT INTO operator_mfa_provisioning_webauthn_challenges (
                   id, session_id, tenant_id, user_id, challenge_hash, origin, rp_id, expires_at
               )
               SELECT %s, session.id, %s, %s, %s, %s, %s, %s
                 FROM operator_mfa_provisioning_sessions AS session
                WHERE session.id = %s AND session.tenant_id = %s AND session.user_id = %s
                  AND session.expires_at > now()
                  AND session.completed_at IS NULL AND session.revoked_at IS NULL""",
            (challenge_id, tenant_id, user_id, challenge_hash, origin, rp_id, expires_at,
             session_id, tenant_id, user_id),
        )
        if cursor.rowcount != 1:
            raise ValueError("Restricted provisioning session is no longer active")
    finally:
        cursor.close()


def find_pending_operator_provisioning_webauthn_challenge(
    connection: Any, *, challenge_hash: str, session_id: str,
    tenant_id: str, user_id: str, origin: str, rp_id: str,
) -> tuple[Any, ...] | None:
    """Find an unexpired challenge bound to the exact restricted session and RP."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """SELECT id FROM operator_mfa_provisioning_webauthn_challenges
                WHERE challenge_hash = %s AND session_id = %s
                  AND tenant_id = %s AND user_id = %s
                  AND origin = %s AND rp_id = %s
                  AND consumed_at IS NULL AND expires_at > now()
                  AND failed_attempts < 5 LIMIT 1""",
            (challenge_hash, session_id, tenant_id, user_id, origin, rp_id),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def consume_operator_provisioning_webauthn_challenge(
    connection: Any, *, challenge_hash: str, session_id: str,
    tenant_id: str, user_id: str, origin: str, rp_id: str,
) -> bool:
    """Consume a provisioning passkey challenge once, under its complete binding."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """UPDATE operator_mfa_provisioning_webauthn_challenges SET consumed_at = now()
                WHERE challenge_hash = %s AND session_id = %s
                  AND tenant_id = %s AND user_id = %s
                  AND origin = %s AND rp_id = %s
                  AND consumed_at IS NULL AND expires_at > now()
                  AND failed_attempts < 5""",
            (challenge_hash, session_id, tenant_id, user_id, origin, rp_id),
        )
        return cursor.rowcount == 1
    finally:
        cursor.close()


def record_operator_provisioning_webauthn_failure(
    connection: Any, *, challenge_hash: str, session_id: str,
) -> None:
    """Bound failed passkey verification attempts for a provisioning ceremony."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """UPDATE operator_mfa_provisioning_webauthn_challenges
                  SET failed_attempts = failed_attempts + 1,
                      consumed_at = CASE WHEN failed_attempts >= 4 THEN now() ELSE consumed_at END
                WHERE challenge_hash = %s AND session_id = %s
                  AND consumed_at IS NULL AND expires_at > now() AND failed_attempts < 5""",
            (challenge_hash, session_id),
        )
    finally:
        cursor.close()


def get_operator_notification_queue_metrics(
    connection: Any,
) -> tuple[int, int, int, float, float, float, float, int]:
    """Return queue depths and pending/processing age statistics in seconds."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """SELECT
                   count(*) FILTER (WHERE status = 'pending'),
                   count(*) FILTER (WHERE status = 'processing'),
                   count(*) FILTER (WHERE status = 'dead_letter'),
                   coalesce(
                       extract(epoch FROM now() - (
                           min(created_at) FILTER (WHERE status = 'pending')
                       )),
                       0
                   ),
                   coalesce(
                       percentile_cont(0.50) WITHIN GROUP (
                           ORDER BY extract(epoch FROM now() - created_at)
                       ) FILTER (WHERE status = 'pending'),
                       0
                   ),
                   coalesce(
                       percentile_cont(0.95) WITHIN GROUP (
                           ORDER BY extract(epoch FROM now() - created_at)
                       ) FILTER (WHERE status = 'pending'),
                       0
                   ),
                   coalesce(
                       extract(epoch FROM now() - (
                           min(created_at) FILTER (WHERE status = 'processing')
                       )),
                       0
                   ),
                   count(*) FILTER (
                       WHERE status = 'processing' AND lease_expires_at <= now()
                   )
                 FROM operator_security_notification_outbox"""
        )
        row = cursor.fetchone()
        return (
            int(row[0] or 0),
            int(row[1] or 0),
            int(row[2] or 0),
            float(row[3] or 0),
            float(row[4] or 0),
            float(row[5] or 0),
            float(row[6] or 0),
            int(row[7] or 0),
        )
    finally:
        cursor.close()



def list_operator_notification_dead_letters(
    connection: Any, *, tenant_id: str, limit: int = 50, offset: int = 0,
) -> list[tuple[Any, ...]]:
    """List tenant-owned dead-letter notifications without exposing payload contents."""
    if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
        raise ValueError("notification listing bounds are invalid")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """SELECT notification.id, notification.event_type, recipient.email,
                      notification.attempts, notification.last_error_code,
                      notification.created_at, notification.replay_count,
                      notification.last_replayed_at
                 FROM operator_security_notification_outbox AS notification
                 JOIN operator_users AS recipient
                   ON recipient.id = notification.recipient_user_id
                WHERE notification.tenant_id = %s
                  AND notification.status = 'dead_letter'
                ORDER BY notification.created_at DESC, notification.id
                LIMIT %s OFFSET %s""",
            (tenant_id, limit, offset),
        )
        return cursor.fetchall()
    finally:
        cursor.close()


def replay_operator_security_notification(
    connection: Any, *, notification_id: str, tenant_id: str, actor_user_id: str,
) -> int | None:
    """Requeue a dead-letter notification once per request, capped at ten manual replays."""
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """UPDATE operator_security_notification_outbox
                  SET status = 'pending', attempts = 0, next_attempt_at = now(),
                      last_error_code = NULL, replay_count = replay_count + 1,
                      last_replayed_at = now(), last_replayed_by_user_id = %s
                WHERE id = %s AND tenant_id = %s AND status = 'dead_letter'
                  AND replay_count < 10
            RETURNING replay_count""",
            (actor_user_id, notification_id, tenant_id),
        )
        row = cursor.fetchone()
        return int(row[0]) if row is not None else None
    finally:
        cursor.close()

def get_operator_notification_queue_counts(connection: Any) -> tuple[int, int, int]:
    """Return pending, processing and dead-letter queue depths."""
    return get_operator_notification_queue_metrics(connection)[:3]


def get_operator_notification_dashboard(
    connection: Any, *, tenant_id: str, window_hours: int = 24,
) -> dict[str, Any]:
    """Return tenant-scoped queue health and delivered-volume buckets without payload data."""
    if not 1 <= window_hours <= 168:
        raise ValueError("notification dashboard window must be between 1 and 168 hours")
    cursor = _cursor(connection)
    try:
        cursor.execute(
            """SELECT
                   count(*) FILTER (WHERE status = 'pending'),
                   count(*) FILTER (WHERE status = 'processing'),
                   count(*) FILTER (WHERE status = 'delivered'),
                   count(*) FILTER (WHERE status = 'dead_letter'),
                   count(*) FILTER (WHERE status = 'failed'),
                   coalesce(extract(epoch FROM now() - (
                       min(created_at) FILTER (WHERE status = 'pending')
                   )), 0),
                   coalesce(percentile_cont(0.50) WITHIN GROUP (
                       ORDER BY extract(epoch FROM now() - created_at)
                   ) FILTER (WHERE status = 'pending'), 0),
                   coalesce(percentile_cont(0.95) WITHIN GROUP (
                       ORDER BY extract(epoch FROM now() - created_at)
                   ) FILTER (WHERE status = 'pending'), 0),
                   coalesce(extract(epoch FROM now() - (
                       min(created_at) FILTER (WHERE status = 'processing')
                   )), 0),
                   count(*) FILTER (
                       WHERE status = 'processing' AND lease_expires_at <= now()
                   ),
                   count(*) FILTER (
                       WHERE status = 'pending' AND attempts > 0
                   ),
                   count(*) FILTER (
                       WHERE status = 'delivered'
                         AND delivered_at >= now() - (%s * interval '1 hour')
                   ),
                   count(*) FILTER (
                       WHERE status = 'delivered' AND attempts > 1
                         AND delivered_at >= now() - (%s * interval '1 hour')
                   ),
                   count(*) FILTER (
                       WHERE status = 'dead_letter'
                         AND created_at >= now() - (%s * interval '1 hour')
                   ),
                   now()
              FROM operator_security_notification_outbox
             WHERE tenant_id = %s""",
            (window_hours, window_hours, window_hours, tenant_id),
        )
        row = cursor.fetchone()
        cursor.execute(
            """SELECT date_trunc('hour', delivered_at), count(*)
                 FROM operator_security_notification_outbox
                WHERE tenant_id = %s AND status = 'delivered'
                  AND delivered_at >= now() - (%s * interval '1 hour')
                GROUP BY date_trunc('hour', delivered_at)
                ORDER BY date_trunc('hour', delivered_at)""",
            (tenant_id, window_hours),
        )
        buckets = cursor.fetchall()
        return {
            "window_hours": window_hours,
            "queue": {
                "pending": int(row[0] or 0),
                "processing": int(row[1] or 0),
                "delivered_total": int(row[2] or 0),
                "dead_letter": int(row[3] or 0),
                "failed": int(row[4] or 0),
                "retry_waiting": int(row[10] or 0),
                "expired_processing_leases": int(row[9] or 0),
            },
            "pending_age_seconds": {
                "oldest": float(row[5] or 0),
                "p50": float(row[6] or 0),
                "p95": float(row[7] or 0),
            },
            "processing_oldest_age_seconds": float(row[8] or 0),
            "window": {
                "delivered": int(row[11] or 0),
                "delivered_after_retry": int(row[12] or 0),
                "dead_letter_created": int(row[13] or 0),
            },
            "delivered_by_hour": [
                {"bucket_start": bucket.isoformat(), "count": int(count)}
                for bucket, count in buckets
            ],
            "generated_at": row[14].isoformat(),
        }
    finally:
        cursor.close()
