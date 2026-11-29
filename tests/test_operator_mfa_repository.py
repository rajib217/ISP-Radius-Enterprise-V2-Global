from uuid import uuid4

import pytest

from isp_radius.persistence.operator_repository import (
    accept_operator_totp_step,
    consume_operator_mfa_challenge,
    consume_operator_recovery_code,
    record_operator_mfa_challenge_failure,
    revoke_operator_mfa_challenges,
    revoke_operator_sessions_for_user,
)


class FakeCursor:
    def __init__(self, *, row=None, rowcount=0):
        self.row = row
        self.rowcount = rowcount
        self.query = ""
        self.params = None
        self.closed = False

    def execute(self, query, params=None):
        self.query = query
        self.params = params

    def fetchone(self):
        return self.row

    def fetchall(self):
        return []

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


def test_mfa_challenge_consumption_is_atomic_and_origin_bound():
    cursor = FakeCursor(row=("challenge-id", "user-id"))
    result = consume_operator_mfa_challenge(
        FakeConnection(cursor), challenge_hash="a" * 64, method="webauthn",
        origin="https://console.example.com", rp_id="example.com",
    )
    assert result == ("challenge-id", "user-id")
    assert "consumed_at IS NULL" in cursor.query
    assert "expires_at > now()" in cursor.query
    assert "failed_attempts < 5" in cursor.query
    assert "origin = %s" in cursor.query
    assert cursor.params == (
        "a" * 64, "webauthn", "https://console.example.com", "example.com"
    )
    assert cursor.closed


def test_totp_step_replay_is_rejected_by_conditional_update():
    cursor = FakeCursor(row=None)
    accepted = accept_operator_totp_step(
        FakeConnection(cursor), factor_id="factor-id", user_id="user-id", time_step=12345
    )
    assert accepted is False
    assert "last_accepted_step < %s" in cursor.query
    assert cursor.params == (12345, "factor-id", "user-id", 12345)


def test_totp_step_rejects_negative_value_before_database_access():
    cursor = FakeCursor()
    with pytest.raises(ValueError, match="non-negative"):
        accept_operator_totp_step(
            FakeConnection(cursor), factor_id="factor-id", user_id="user-id", time_step=-1
        )
    assert cursor.query == ""


def test_recovery_code_consumption_is_single_use():
    batch_id = str(uuid4())
    cursor = FakeCursor(row=(batch_id,))
    consumed = consume_operator_recovery_code(
        FakeConnection(cursor), user_id="user-id", code_hash="b" * 64
    )
    assert consumed == batch_id
    assert "consumed_at IS NULL" in cursor.query
    assert cursor.params == ("user-id", "b" * 64)


def test_failed_challenge_attempts_are_bounded_and_expiring():
    cursor = FakeCursor(row=("challenge-id",))
    assert record_operator_mfa_challenge_failure(
        FakeConnection(cursor), challenge_hash="c" * 64
    )
    assert "failed_attempts = failed_attempts + 1" in cursor.query
    assert "failed_attempts < 5" in cursor.query
    assert "expires_at > now()" in cursor.query


def test_factor_reset_revokes_challenges_and_all_user_sessions():
    challenge_cursor = FakeCursor(rowcount=3)
    session_cursor = FakeCursor(rowcount=2)
    assert revoke_operator_mfa_challenges(
        FakeConnection(challenge_cursor), user_id="user-id"
    ) == 3
    assert revoke_operator_sessions_for_user(
        FakeConnection(session_cursor), user_id="user-id"
    ) == 2
    assert "consumed_at = now()" in challenge_cursor.query
    assert "revoked_at = now()" in session_cursor.query



def test_webauthn_credential_insert_stores_public_material():
    from isp_radius.persistence.operator_repository import create_operator_webauthn_credential

    cursor = FakeCursor()
    credential_id = create_operator_webauthn_credential(
        FakeConnection(cursor), user_id="user-id", credential_id=b"credential",
        public_key=b"public-key", sign_count=0, transports=["internal"],
        backup_eligible=True, backup_state=True,
    )
    assert credential_id
    assert "public_key" in cursor.query
    assert b"public-key" in cursor.params
    assert b"credential" in cursor.params


def test_webauthn_credential_lookup_is_active_only():
    from isp_radius.persistence.operator_repository import find_active_operator_webauthn_credential

    cursor = FakeCursor(row=("row-id", "user-id", b"key", 4, True, True))
    result = find_active_operator_webauthn_credential(
        FakeConnection(cursor), credential_id=b"credential"
    )
    assert result == ("row-id", "user-id", b"key", 4, True, True)
    assert "status = 'active'" in cursor.query


def test_webauthn_assertion_update_is_owner_bound():
    from isp_radius.persistence.operator_repository import (
        update_operator_webauthn_credential_after_assertion,
    )

    cursor = FakeCursor(row=("row-id",))
    assert update_operator_webauthn_credential_after_assertion(
        FakeConnection(cursor), credential_row_id="row-id", user_id="user-id",
        new_sign_count=5, backup_eligible=True, backup_state=True,
    )
    assert "GREATEST(sign_count, %s)" in cursor.query
    assert "user_id = %s" in cursor.query
    assert cursor.params == (5, True, True, "row-id", "user-id")


def test_webauthn_credential_revocation_is_owner_bound():
    from isp_radius.persistence.operator_repository import revoke_operator_webauthn_credential

    cursor = FakeCursor(row=("row-id",))
    assert revoke_operator_webauthn_credential(
        FakeConnection(cursor), user_id="user-id", credential_row_id="row-id"
    )
    assert "user_id = %s" in cursor.query
    assert "status = 'active'" in cursor.query



def test_pending_mfa_challenge_lookup_is_bound_and_does_not_consume():
    from isp_radius.persistence.operator_repository import find_pending_operator_mfa_challenge

    cursor = FakeCursor(row=("challenge-id", "user-id"))
    result = find_pending_operator_mfa_challenge(
        FakeConnection(cursor), challenge_hash="d" * 64, method="webauthn",
        origin="https://console.example.com", rp_id="example.com",
    )
    assert result == ("challenge-id", "user-id")
    assert "consumed_at IS NULL" in cursor.query
    assert "expires_at > now()" in cursor.query
    assert "failed_attempts < 5" in cursor.query
    assert "origin = %s" in cursor.query
    assert cursor.params == (
        "d" * 64, "webauthn", "https://console.example.com", "example.com"
    )
    assert cursor.closed


def test_active_webauthn_credential_ids_are_scoped_to_user():
    from isp_radius.persistence.operator_repository import (
        list_active_operator_webauthn_credential_ids,
    )

    class RowsCursor(FakeCursor):
        def fetchall(self):
            return [(b"credential-a",), (b"credential-b",)]

    cursor = RowsCursor()
    result = list_active_operator_webauthn_credential_ids(
        FakeConnection(cursor), user_id="user-id"
    )
    assert result == (b"credential-a", b"credential-b")
    assert "user_id = %s" in cursor.query
    assert "status = 'active'" in cursor.query
    assert cursor.params == ("user-id",)
    assert cursor.closed



def test_login_mfa_challenge_is_bound_to_tenant():
    from isp_radius.persistence.operator_repository import create_operator_login_mfa_challenge

    cursor = FakeCursor()
    challenge_id = create_operator_login_mfa_challenge(
        FakeConnection(cursor), user_id="user-id", tenant_id="tenant-id",
        challenge_hash="e" * 64, origin="https://console.example.com",
        rp_id="example.com", expires_at="expires",
    )
    assert challenge_id
    assert "tenant_id" in cursor.query
    assert "method" in cursor.query
    assert cursor.params == (
        challenge_id, "user-id", "tenant-id", "e" * 64, "webauthn",
        "https://console.example.com", "example.com", "expires",
    )


def test_pending_login_challenge_returns_server_bound_tenant():
    from isp_radius.persistence.operator_repository import (
        find_pending_operator_login_mfa_challenge,
    )

    cursor = FakeCursor(row=("challenge-id", "user-id", "tenant-id"))
    result = find_pending_operator_login_mfa_challenge(
        FakeConnection(cursor), challenge_hash="f" * 64,
        origin="https://console.example.com", rp_id="example.com",
    )
    assert result == ("challenge-id", "user-id", "tenant-id")
    assert "tenant_id IS NOT NULL" in cursor.query
    assert "method = %s" in cursor.query
    assert cursor.params == ("f" * 64, "webauthn", "https://console.example.com", "example.com")
    assert "consumed_at IS NULL" in cursor.query
    assert "failed_attempts < 5" in cursor.query


def test_login_challenge_consumption_returns_identity_and_tenant_atomically():
    from isp_radius.persistence.operator_repository import (
        consume_operator_login_mfa_challenge,
    )

    cursor = FakeCursor(row=("challenge-id", "user-id", "tenant-id"))
    result = consume_operator_login_mfa_challenge(
        FakeConnection(cursor), challenge_hash="1" * 64,
        origin="https://console.example.com", rp_id="example.com",
    )
    assert result == ("challenge-id", "user-id", "tenant-id")
    assert "SET consumed_at = now()" in cursor.query
    assert "tenant_id IS NOT NULL" in cursor.query
    assert "expires_at > now()" in cursor.query
    assert "method = %s" in cursor.query
    assert cursor.params == ("1" * 64, "webauthn", "https://console.example.com", "example.com")


def test_operator_membership_is_revalidated_after_mfa():
    from isp_radius.persistence.operator_repository import find_operator_tenant_membership

    cursor = FakeCursor(row=("operator@example.com", "admin"))
    result = find_operator_tenant_membership(
        FakeConnection(cursor), user_id="user-id", tenant_id="tenant-id",
    )
    assert result == ("operator@example.com", "admin")
    assert "u.status = 'active'" in cursor.query
    assert "m.status = 'active'" in cursor.query
    assert cursor.params == ("user-id", "tenant-id")


def test_totp_factor_repository_persists_only_encrypted_material():
    from isp_radius.persistence.operator_repository import create_operator_totp_factor

    cursor = FakeCursor()
    create_operator_totp_factor(
        FakeConnection(cursor), factor_id="factor-id", user_id="user-id",
        ciphertext=b"ciphertext", nonce=b"n" * 12, wrapped_data_key=b"wrapped",
        key_version="kms-key-arn", pending_expires_at="expires",
    )
    assert "secret_ciphertext" in cursor.query
    assert "wrapped_data_key" in cursor.query
    assert b"ciphertext" in cursor.params
    assert b"wrapped" in cursor.params
    assert b"plaintext-secret" not in cursor.params


def test_totp_factor_activation_stores_enrollment_step_for_replay_protection():
    from isp_radius.persistence.operator_repository import activate_operator_totp_factor

    cursor = FakeCursor(row=("factor-id",))
    assert activate_operator_totp_factor(
        FakeConnection(cursor), factor_id="factor-id", user_id="user-id", accepted_step=123,
    )
    assert "status = 'active'" in cursor.query
    assert "pending_expires_at > now()" in cursor.query
    assert "last_accepted_step = %s" in cursor.query
    assert cursor.params == (123, "factor-id", "user-id")


def test_login_challenge_can_bind_totp_method():
    from isp_radius.persistence.operator_repository import create_operator_login_mfa_challenge

    cursor = FakeCursor()
    create_operator_login_mfa_challenge(
        FakeConnection(cursor), user_id="user-id", tenant_id="tenant-id",
        challenge_hash="a" * 64, origin="https://console.example.com",
        rp_id="example.com", expires_at="expires", method="totp",
    )
    assert cursor.params[4] == "totp"


def test_totp_enrollment_failures_are_bounded_and_revoke_pending_factor():
    from isp_radius.persistence.operator_repository import record_operator_totp_enrollment_failure

    cursor = FakeCursor(row=(5,))
    assert record_operator_totp_enrollment_failure(
        FakeConnection(cursor), factor_id="factor-id", user_id="user-id",
    ) == 5
    assert "enrollment_failed_attempts < 5" in cursor.query
    assert "status = CASE" in cursor.query
    assert "revoked_at = CASE" in cursor.query
    assert cursor.params == ("factor-id", "user-id")


def test_recent_mfa_session_check_is_time_bounded():
    from isp_radius.persistence.operator_repository import operator_session_recently_mfa_verified

    cursor = FakeCursor(row=(1,))
    assert operator_session_recently_mfa_verified(
        FakeConnection(cursor), session_id="session-id", max_age_seconds=600,
    )
    assert "mfa_verified_at > now()" in cursor.query
    assert cursor.params == ("session-id", 600)


def test_recent_mfa_session_check_rejects_invalid_window_before_query():
    from isp_radius.persistence.operator_repository import operator_session_recently_mfa_verified

    cursor = FakeCursor(row=(1,))
    with pytest.raises(ValueError, match="recency window"):
        operator_session_recently_mfa_verified(
            FakeConnection(cursor), session_id="session-id", max_age_seconds=0,
        )
    assert cursor.query == ""


def test_reset_approval_requires_approver_distinct_from_target_and_requester():
    from isp_radius.persistence.operator_repository import approve_operator_factor_reset

    cursor = FakeCursor(row=None)
    assert approve_operator_factor_reset(
        FakeConnection(cursor), request_id="request-id", tenant_id="tenant-id",
        approver_user_id="admin-id",
    ) is None
    assert "r.target_user_id <> %s" in cursor.query
    assert cursor.params == (
        "admin-id", "request-id", "tenant-id", "admin-id", "admin-id", "admin-id",
    )


def test_provisioning_invitation_issuance_requires_distinct_admin_and_factorless_staff():
    from isp_radius.persistence.operator_repository import issue_operator_provisioning_invitation

    cursor = FakeCursor(rowcount=1)
    assert issue_operator_provisioning_invitation(
        FakeConnection(cursor), invitation_id="invite-id", tenant_id="tenant-id",
        target_user_id="target-id", issuer_user_id="issuer-id",
        token_hash="a" * 64, expires_at="expires",
    )
    assert "issuer.role IN ('owner', 'admin')" in cursor.query
    assert "privileged_target.role IN ('owner', 'admin')" in cursor.query
    assert "status = 'active'" in cursor.query
    assert "operator_totp_factors" in cursor.query
    assert "operator_webauthn_credentials" in cursor.query
    assert cursor.params == (
        "invite-id", "tenant-id", "target-id", "issuer-id", "a" * 64,
        "expires", "tenant-id", "target-id", "tenant-id", "issuer-id",
        "tenant-id", "target-id", "target-id", "target-id",
    )


def test_provisioning_invitation_rejects_self_issue_without_database_access():
    from isp_radius.persistence.operator_repository import issue_operator_provisioning_invitation

    cursor = FakeCursor(rowcount=1)
    assert not issue_operator_provisioning_invitation(
        FakeConnection(cursor), invitation_id="invite-id", tenant_id="tenant-id",
        target_user_id="same-id", issuer_user_id="same-id",
        token_hash="a" * 64, expires_at="expires",
    )
    assert cursor.query == ""


def test_provisioning_invitation_redemption_is_expiring_single_use_and_factorless():
    from isp_radius.persistence.operator_repository import consume_operator_provisioning_invitation

    cursor = FakeCursor(row=("invite-id", "tenant-id", "user-id", "user@example.test", "viewer"))
    result = consume_operator_provisioning_invitation(
        FakeConnection(cursor), token_hash="b" * 64,
    )
    assert result == ("invite-id", "tenant-id", "user-id", "user@example.test", "viewer")
    assert "SET consumed_at = now()" in cursor.query
    assert "consumed_at IS NULL" in cursor.query
    assert "revoked_at IS NULL" in cursor.query
    assert "expires_at > now()" in cursor.query
    assert "issuer.role IN ('owner', 'admin')" in cursor.query
    assert "operator_totp_factors" in cursor.query
    assert "operator_webauthn_credentials" in cursor.query


def test_restricted_provisioning_session_resolution_never_returns_completed_sessions():
    from isp_radius.persistence.operator_repository import resolve_operator_provisioning_session

    cursor = FakeCursor(row=("session-id", "invite-id", "tenant-id", "user-id", "user@example.test", "viewer"))
    result = resolve_operator_provisioning_session(
        FakeConnection(cursor), token_hash="c" * 64,
    )
    assert result == ("session-id", "invite-id", "tenant-id", "user-id", "user@example.test", "viewer")
    assert "completed_at IS NULL" in cursor.query
    assert "revoked_at IS NULL" in cursor.query
    assert "expires_at > now()" in cursor.query
    assert "membership.status = 'active'" in cursor.query


def test_restricted_provisioning_session_completion_is_one_time():
    from isp_radius.persistence.operator_repository import complete_operator_provisioning_session

    cursor = FakeCursor(rowcount=1)
    assert complete_operator_provisioning_session(
        FakeConnection(cursor), session_id="session-id", user_id="user-id",
    )
    assert "completed_at IS NULL" in cursor.query
    assert "revoked_at IS NULL" in cursor.query
    assert cursor.params == ("session-id", "user-id")


def test_privileged_provisioning_approval_requires_a_distinct_active_admin():
    from isp_radius.persistence.operator_repository import approve_operator_provisioning_invitation

    cursor = FakeCursor(row=("target-id",))
    result = approve_operator_provisioning_invitation(
        FakeConnection(cursor), invitation_id="invite-id",
        tenant_id="tenant-id", approver_user_id="approver-id",
    )
    assert result == "target-id"
    assert "approval_required = true" in cursor.query
    assert "approved_at IS NULL" in cursor.query
    assert "issuer_user_id <> %s" in cursor.query
    assert "target_user_id <> %s" in cursor.query
    assert "approver.role IN ('owner', 'admin')" in cursor.query
    assert "issuer.role IN ('owner', 'admin')" in cursor.query
    assert "target.role IN ('owner', 'admin')" in cursor.query
    assert cursor.params == (
        "approver-id", "invite-id", "tenant-id", "approver-id",
        "approver-id", "approver-id",
    )


def test_reset_queue_is_tenant_scoped_and_bounded():
    from isp_radius.persistence.operator_repository import list_operator_mfa_reset_requests

    cursor = FakeCursor()
    assert list_operator_mfa_reset_requests(
        FakeConnection(cursor), tenant_id="tenant-id", limit=25,
    ) == []
    assert "r.tenant_id = %s" in cursor.query
    assert "r.status = 'pending'" in cursor.query
    assert cursor.params == ("tenant-id", 25)


def test_privileged_provisioning_queue_only_lists_unapproved_live_invites():
    from isp_radius.persistence.operator_repository import list_operator_provisioning_approvals

    cursor = FakeCursor()
    list_operator_provisioning_approvals(
        FakeConnection(cursor), tenant_id="tenant-id", limit=25,
    )
    assert "approval_required = true" in cursor.query
    assert "approved_at IS NULL" in cursor.query
    assert "consumed_at IS NULL" in cursor.query
    assert "revoked_at IS NULL" in cursor.query
    assert "expires_at > now()" in cursor.query


def test_recovery_code_status_returns_count_only():
    from isp_radius.persistence.operator_repository import count_available_operator_recovery_codes

    cursor = FakeCursor(row=(7,))
    assert count_available_operator_recovery_codes(
        FakeConnection(cursor), user_id="user-id",
    ) == 7
    assert "count(*)" in cursor.query
    assert "code_hash" not in cursor.query


def test_security_notification_outbox_rejects_unrecognized_event_types():
    from isp_radius.persistence.operator_repository import enqueue_operator_security_notification

    cursor = FakeCursor(rowcount=1)
    assert not enqueue_operator_security_notification(
        FakeConnection(cursor), notification_id="n", tenant_id="t",
        recipient_user_id="u", event_type="arbitrary.event",
        dedupe_key="d",
    )
    assert cursor.query == ""


def test_invitation_revocation_is_tenant_scoped_and_invalidates_restricted_sessions():
    from isp_radius.persistence.operator_repository import revoke_operator_provisioning_invitation

    cursor = FakeCursor(row=("target-id",))
    result = revoke_operator_provisioning_invitation(
        FakeConnection(cursor), invitation_id="invite-id", tenant_id="tenant-id",
    )
    assert result == "target-id"
    assert "consumed_at IS NULL" in cursor.query
    assert "revoked_at IS NULL" in cursor.query
    assert "session.invitation_id = revoked.id" in cursor.query
    assert "LEFT JOIN sessions_revoked" in cursor.query
    assert cursor.params == ("invite-id", "tenant-id")


def test_notification_leasing_uses_skip_locked_and_bounded_parameters():
    from isp_radius.persistence.operator_repository import lease_operator_security_notifications

    cursor = FakeCursor()
    assert lease_operator_security_notifications(
        FakeConnection(cursor), limit=12, lease_seconds=90, max_attempts=6,
    ) == []
    assert "LIMIT %s FOR UPDATE SKIP LOCKED" in cursor.query
    assert "status = 'processing'" in cursor.query
    assert "lease_expires_at" in cursor.query
    assert cursor.params == (6, 12, 90)


def test_notification_lease_finish_is_token_bound():
    from isp_radius.persistence.operator_repository import finish_operator_security_notification

    cursor = FakeCursor(row=("notification-id",))
    assert finish_operator_security_notification(
        FakeConnection(cursor), notification_id="notification-id",
        lease_token="lease-token", outcome="delivered",
    )
    assert "status = 'processing'" in cursor.query
    assert "lease_token = %s" in cursor.query
    assert cursor.params == (
        "delivered", "delivered", "delivered", 0, None,
        "notification-id", "lease-token",
    )


def test_notification_retry_requires_bounded_delay():
    from isp_radius.persistence.operator_repository import finish_operator_security_notification

    cursor = FakeCursor()
    with pytest.raises(ValueError):
        finish_operator_security_notification(
            FakeConnection(cursor), notification_id="notification-id",
            lease_token="lease-token", outcome="retry", retry_after_seconds=0,
        )



def test_provisioning_webauthn_challenge_is_bound_to_session_and_tenant():
    from isp_radius.persistence.operator_repository import (
        create_operator_provisioning_webauthn_challenge,
    )

    cursor = FakeCursor(rowcount=1)
    create_operator_provisioning_webauthn_challenge(
        FakeConnection(cursor), challenge_id="challenge-id", session_id="session-id",
        tenant_id="tenant-id", user_id="user-id", challenge_hash="a" * 64,
        origin="https://console.example.test", rp_id="example.test",
        expires_at="2030-01-01T00:00:00Z",
    )
    assert "session.tenant_id = %s" in cursor.query
    assert "session.user_id = %s" in cursor.query
    assert "session.completed_at IS NULL" in cursor.query
    assert cursor.params == (
        "challenge-id", "tenant-id", "user-id", "a" * 64,
        "https://console.example.test", "example.test", "2030-01-01T00:00:00Z",
        "session-id", "tenant-id", "user-id",
    )


def test_provisioning_webauthn_challenge_rejects_invalid_hash():
    from isp_radius.persistence.operator_repository import (
        create_operator_provisioning_webauthn_challenge,
    )

    with pytest.raises(ValueError):
        create_operator_provisioning_webauthn_challenge(
            FakeConnection(FakeCursor()), challenge_id="challenge-id",
            session_id="session-id", tenant_id="tenant-id", user_id="user-id",
            challenge_hash="not-a-digest", origin="https://console.example.test",
            rp_id="example.test", expires_at="2030-01-01T00:00:00Z",
        )


def test_provisioning_webauthn_challenge_consumption_is_one_time_and_fully_bound():
    from isp_radius.persistence.operator_repository import (
        consume_operator_provisioning_webauthn_challenge,
    )

    cursor = FakeCursor(rowcount=1)
    assert consume_operator_provisioning_webauthn_challenge(
        FakeConnection(cursor), challenge_hash="b" * 64, session_id="session-id",
        tenant_id="tenant-id", user_id="user-id", origin="https://console.example.test",
        rp_id="example.test",
    )
    assert "consumed_at IS NULL" in cursor.query
    assert "failed_attempts < 5" in cursor.query
    assert cursor.params == (
        "b" * 64, "session-id", "tenant-id", "user-id",
        "https://console.example.test", "example.test",
    )


def test_notification_queue_counts_are_returned_as_integers():
    from isp_radius.persistence.operator_repository import get_operator_notification_queue_counts

    cursor = FakeCursor(row=(3, 2, 1, 10.0, 5.0, 9.0, 20.0, 2))
    assert get_operator_notification_queue_counts(FakeConnection(cursor)) == (3, 2, 1)
    assert "percentile_cont(0.50)" in cursor.query
    assert "percentile_cont(0.95)" in cursor.query


def test_notification_queue_metrics_return_depths_and_ages():
    from isp_radius.persistence.operator_repository import get_operator_notification_queue_metrics

    cursor = FakeCursor(row=(3, 2, 1, 10.0, 5.0, 9.0, 20.0, 2))
    assert get_operator_notification_queue_metrics(FakeConnection(cursor)) == (
        3, 2, 1, 10.0, 5.0, 9.0, 20.0, 2,
    )
    assert "status = 'pending'" in cursor.query
    assert "status = 'processing'" in cursor.query
