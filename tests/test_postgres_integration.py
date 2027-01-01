"""Real PostgreSQL migration and accounting lifecycle tests.

These tests run in CI against PostgreSQL 16. Local runs skip when DATABASE_URL
or psycopg is unavailable.
"""
import hashlib
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

psycopg = pytest.importorskip("psycopg")
DATABASE_URL = os.getenv("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="DATABASE_URL is not configured")

def _record_refund_with_test_approval(
    connection, *, tenant_id, payment_id, created_by, approver_user_id,
    idempotency_key, amount, refund_channel, external_reference, reason, refunded_at,
):
    from isp_radius.billing.refund_approvals import (
        create_refund_approval_request,
        decide_refund_approval_request,
    )
    from isp_radius.billing.refunds import record_manual_refund

    approval = create_refund_approval_request(
        connection, tenant_id=tenant_id, payment_id=payment_id,
        requester_user_id=created_by, idempotency_key="approval-" + idempotency_key,
        amount=amount, refund_channel=refund_channel,
        external_reference=external_reference, reason=reason, refunded_at=refunded_at,
    )
    approval = decide_refund_approval_request(
        connection, tenant_id=tenant_id, request_id=str(approval["id"]),
        approver_user_id=approver_user_id, approve=True,
        decision_reason="Independent test approval",
    )
    return record_manual_refund(
        connection, tenant_id=tenant_id, payment_id=payment_id, created_by=created_by,
        idempotency_key=idempotency_key, amount=amount, refund_channel=refund_channel,
        external_reference=external_reference, reason=reason, refunded_at=refunded_at,
        approval_request_id=str(approval["id"]),
    )




def _event(status, event_time, input_octets, username="integration-subscriber"):
    from isp_radius.aaa.accounting import AccountingEvent, AccountingStatus

    return AccountingEvent(
        nas_id="integration-bng",
        session_id="integration-session",
        username=username,
        status=AccountingStatus(status),
        event_time=event_time,
        input_octets=input_octets,
        output_octets=input_octets * 2,
        session_seconds=int((event_time - datetime(2026, 11, 27, 10, 0, tzinfo=UTC)).total_seconds()),
        terminate_cause="User-Request" if status == "Stop" else None,
    )


def test_all_migrations_and_accounting_session_lifecycle():
    from isp_radius.persistence.session_repository import record_accounting_event

    root = Path(__file__).parents[1]
    connection = psycopg.connect(DATABASE_URL)
    try:
        for migration in sorted((root / "migrations").glob("[0-9][0-9][0-9][0-9]_*.sql")):
            connection.execute(migration.read_text(encoding="utf-8"))

        tenant_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO tenants (id, name, slug, default_currency, timezone)
            VALUES (%s, %s, %s, 'BDT', 'Asia/Dhaka')
            """,
            (tenant_id, "Integration Tenant", f"it-{tenant_id[:8]}"),
        )

        # Operator identity, tenant membership, opaque sessions and immutable audit.
        from isp_radius.aaa.authentication import hash_subscriber_password

        operator_id = str(uuid4())
        membership_session_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO operator_users (id, email, password_hash)
            VALUES (%s, 'operator@example.test', %s)
            """,
            (operator_id, hash_subscriber_password("operator-test-password")),
        )
        connection.execute(
            """
            INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
            VALUES (%s, %s, 'viewer')
            """,
            (tenant_id, operator_id),
        )

        # Gateway credentials are encrypted, tenant-bound, versioned and append-only.
        from isp_radius.persistence.payment_gateway_credentials_repository import (
            create_or_rotate_payment_gateway_credentials,
            get_next_payment_gateway_credential_version,
            resolve_active_payment_gateway_credential,
        )
        from isp_radius.security.payment_gateway_credentials import (
            decrypt_gateway_credentials,
            encrypt_gateway_credentials,
        )

        class _PaymentCredentialKeyProvider:
            def generate_data_key(self):
                return b"g" * 32, b"wrapped-gateway-key", "test-kms-version"

            def decrypt_data_key(self, *, wrapped_key, key_version):
                assert wrapped_key == b"wrapped-gateway-key"
                assert key_version == "test-kms-version"
                return b"g" * 32

        gateway_key_provider = _PaymentCredentialKeyProvider()
        with connection.transaction():
            version = get_next_payment_gateway_credential_version(
                connection, tenant_id=tenant_id, provider="testgateway",
                account_key="integration-merchant",
            )
        encrypted_credentials = encrypt_gateway_credentials(
            {"merchant_id": "integration-merchant", "secret_key": "test-secret"},
            tenant_id=tenant_id, provider="testgateway",
            account_key="integration-merchant", credential_version=version,
            key_provider=gateway_key_provider,
        )
        with connection.transaction():
            gateway_account = create_or_rotate_payment_gateway_credentials(
                connection, tenant_id=tenant_id, actor_user_id=operator_id,
                provider="testgateway", account_key="integration-merchant",
                credential_version=version, encrypted=encrypted_credentials,
            )
        assert gateway_account["credential_version"] == 1
        active_gateway_credential = resolve_active_payment_gateway_credential(
            connection, provider="testgateway", account_key="integration-merchant",
        )
        assert active_gateway_credential is not None
        assert decrypt_gateway_credentials(
            active_gateway_credential["encrypted"],
            tenant_id=active_gateway_credential["tenant_id"],
            provider=active_gateway_credential["provider"],
            account_key=active_gateway_credential["account_key"],
            credential_version=active_gateway_credential["credential_version"],
            key_provider=gateway_key_provider,
        ) == {"merchant_id": "integration-merchant", "secret_key": "test-secret"}
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                """
                UPDATE payment_gateway_credential_versions
                   SET kms_key_version = 'tampered'
                 WHERE tenant_id = %s AND provider = 'testgateway'
                   AND account_key = 'integration-merchant'
                """,
                (tenant_id,),
            )
        with connection.transaction():
            version = get_next_payment_gateway_credential_version(
                connection, tenant_id=tenant_id, provider="testgateway",
                account_key="integration-merchant",
            )
        encrypted_credentials = encrypt_gateway_credentials(
            {"merchant_id": "integration-merchant", "secret_key": "rotated-secret"},
            tenant_id=tenant_id, provider="testgateway",
            account_key="integration-merchant", credential_version=version,
            key_provider=gateway_key_provider,
        )
        with connection.transaction():
            rotated_account = create_or_rotate_payment_gateway_credentials(
                connection, tenant_id=tenant_id, actor_user_id=operator_id,
                provider="testgateway", account_key="integration-merchant",
                credential_version=version, encrypted=encrypted_credentials,
            )
        assert rotated_account["credential_version"] == 2
        with connection.transaction():
            second_account_version = get_next_payment_gateway_credential_version(
                connection, tenant_id=tenant_id, provider="testgateway",
                account_key="integration-merchant-two",
            )
        second_account_encrypted = encrypt_gateway_credentials(
            {"merchant_id": "integration-merchant-two", "secret_key": "second-secret"},
            tenant_id=tenant_id, provider="testgateway",
            account_key="integration-merchant-two",
            credential_version=second_account_version,
            key_provider=gateway_key_provider,
        )
        with connection.transaction():
            create_or_rotate_payment_gateway_credentials(
                connection, tenant_id=tenant_id, actor_user_id=operator_id,
                provider="testgateway", account_key="integration-merchant-two",
                credential_version=second_account_version, encrypted=second_account_encrypted,
            )
        tenant_two = str(uuid4())
        operator_two = str(uuid4())
        connection.execute(
            """
            INSERT INTO tenants (id, name, slug, default_currency, timezone)
            VALUES (%s, 'Second Integration Tenant', %s, 'BDT', 'Asia/Dhaka')
            """,
            (tenant_two, f"it-{tenant_two[:8]}"),
        )
        connection.execute(
            "INSERT INTO operator_users (id, email, password_hash) VALUES (%s, %s, %s)",
            (
                operator_two, f"operator-{tenant_two[:8]}@example.test",
                hash_subscriber_password("operator-test-password-two"),
            ),
        )
        connection.execute(
            """
            INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
            VALUES (%s, %s, 'billing')
            """,
            (tenant_two, operator_two),
        )
        with pytest.raises(psycopg.errors.UniqueViolation), connection.transaction():
            version = get_next_payment_gateway_credential_version(
                connection, tenant_id=tenant_two, provider="testgateway",
                account_key="integration-merchant",
            )
            other_tenant_ciphertext = encrypt_gateway_credentials(
                {"merchant_id": "other-merchant", "secret_key": "other-secret"},
                tenant_id=tenant_two, provider="testgateway",
                account_key="integration-merchant", credential_version=version,
                key_provider=gateway_key_provider,
            )
            create_or_rotate_payment_gateway_credentials(
                connection, tenant_id=tenant_two, actor_user_id=operator_two,
                provider="testgateway", account_key="integration-merchant",
                credential_version=version, encrypted=other_tenant_ciphertext,
            )
        connection.execute(
            """
            INSERT INTO operator_sessions (
                id, tenant_id, user_id, token_hash, csrf_token_hash, expires_at
            ) VALUES (%s, %s, %s, %s, %s, now() + interval '1 hour')
            """,
            (
                membership_session_id, tenant_id, operator_id,
                "a" * 64, "b" * 64,
            ),
        )
        audit_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO operator_audit_events (
                id, tenant_id, actor_user_id, actor_kind, action, metadata
            ) VALUES (%s, %s, %s, 'operator', 'auth.session.created', '{"source":"integration"}')
            """,
            (audit_id, tenant_id, operator_id),
        )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
                connection.execute(
                    "UPDATE operator_audit_events SET action = 'tampered' WHERE id = %s",
                    (audit_id,),
                )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
                connection.execute(
                    "DELETE FROM operator_audit_events WHERE id = %s",
                    (audit_id,),
                )
        with pytest.raises(psycopg.errors.UniqueViolation), connection.transaction():
                connection.execute(
                    """
                    INSERT INTO operator_users (id, email, password_hash)
                    VALUES (%s, 'operator@example.test', %s)
                    """,
                    (str(uuid4()), hash_subscriber_password("duplicate-email")),
                )
        from isp_radius.aaa.authentication import (
            authenticate_subscriber,
            hash_subscriber_password,
        )

        plan_id = str(uuid4())
        subscriber_id = str(uuid4())
        nas_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO service_plans (
                id, tenant_id, code, name, price, currency,
                billing_period_days, download_bps, upload_bps
            ) VALUES (%s, %s, 'BASIC', 'Basic 50M', 500, 'BDT', 30, 50000000, 10000000)
            """,
            (plan_id, tenant_id),
        )
        connection.execute(
            """
            INSERT INTO subscribers (id, tenant_id, username, full_name, status, service_plan_id)
            VALUES (%s, %s, 'integration-user', 'Integration User', 'active', %s)
            """,
            (subscriber_id, tenant_id, plan_id),
        )

        # Subscriber contact PII is tenant-bound, encrypted and verified only
        # through a delivered, expiring, one-time challenge.
        from isp_radius.persistence.subscriber_contact_verification_repository import (
            create_subscriber_contact_verification_challenge,
            finish_subscriber_contact_verification_delivery,
            lease_subscriber_contact_verification_deliveries,
            verify_subscriber_contact_verification_challenge,
        )
        from isp_radius.persistence.subscriber_contacts_repository import (
            get_next_subscriber_contact_version,
            get_subscriber_contact_profile_metadata,
            save_subscriber_contact_profile,
        )
        from isp_radius.security.subscriber_contacts import (
            decrypt_subscriber_contact_profile,
            encrypt_contact_verification_code,
            encrypt_subscriber_contact_profile,
            hash_contact_verification_code,
        )

        class _SubscriberContactKeyProvider:
            def generate_data_key(self):
                return b"c" * 32, b"wrapped-contact-key", "contact-kms-test-v1"

            def decrypt_data_key(self, *, wrapped_key, key_version):
                assert wrapped_key == b"wrapped-contact-key"
                assert key_version == "contact-kms-test-v1"
                return b"c" * 32

        contact_key_provider = _SubscriberContactKeyProvider()
        contact_version = get_next_subscriber_contact_version(
            connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
        )
        encrypted_contact = encrypt_subscriber_contact_profile(
            {"email": "Customer@Example.com", "phone": "+880 1700-000-000"},
            tenant_id=tenant_id, subscriber_id=subscriber_id,
            contact_version=contact_version, key_provider=contact_key_provider,
        )
        with connection.transaction():
            save_subscriber_contact_profile(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                actor_user_id=operator_id, expected_version=contact_version,
                encrypted=encrypted_contact,
            )
        contact_metadata = get_subscriber_contact_profile_metadata(
            connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
        )
        assert contact_metadata is not None
        assert decrypt_subscriber_contact_profile(
            contact_metadata["encrypted"], tenant_id=tenant_id,
            subscriber_id=subscriber_id, contact_version=contact_version,
            key_provider=contact_key_provider,
        ) == {"email": "customer@example.com", "phone": "+8801700000000"}
        assert b"customer@example.com" not in contact_metadata["encrypted"].ciphertext

        with pytest.raises(psycopg.errors.RaiseException, match="verification challenge"), connection.transaction():
            connection.execute(
                """
                UPDATE subscriber_contact_profiles
                   SET email_verified_at = now()
                 WHERE tenant_id = %s AND subscriber_id = %s
                """,
                (tenant_id, subscriber_id),
            )

        contact_pepper = b"p" * 32
        email_challenge_id = str(uuid4())
        email_code = "12345678"
        email_digest = hash_contact_verification_code(
            email_code, pepper=contact_pepper, tenant_id=tenant_id,
            subscriber_id=subscriber_id, challenge_id=email_challenge_id,
            channel="email", contact_version=contact_version,
        )
        encrypted_email_code = encrypt_contact_verification_code(
            email_code, tenant_id=tenant_id, subscriber_id=subscriber_id,
            challenge_id=email_challenge_id, channel="email",
            contact_version=contact_version, key_provider=contact_key_provider,
        )
        with connection.transaction():
            create_subscriber_contact_verification_challenge(
                connection, challenge_id=email_challenge_id, tenant_id=tenant_id,
                subscriber_id=subscriber_id, channel="email",
                contact_version=contact_version, code_digest=email_digest,
                encrypted_code=encrypted_email_code,
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
        with connection.transaction():
            delivery = lease_subscriber_contact_verification_deliveries(
                connection, channels=("email",), limit=1, lease_seconds=30,
            )
        assert len(delivery) == 1
        assert delivery[0]["id"] == email_challenge_id
        with connection.transaction():
            assert finish_subscriber_contact_verification_delivery(
                connection, challenge_id=email_challenge_id,
                lease_token=delivery[0]["lease_token"], outcome="delivered",
            )
        with connection.transaction():
            wrong_code = verify_subscriber_contact_verification_challenge(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                challenge_id=email_challenge_id, channel="email", code="00000000",
                pepper=contact_pepper, actor_user_id=operator_id,
            )
        assert wrong_code == {"status": "invalid_code", "attempts": 1}
        with connection.transaction():
            verified_email = verify_subscriber_contact_verification_challenge(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                challenge_id=email_challenge_id, channel="email", code=email_code,
                pepper=contact_pepper, actor_user_id=operator_id,
            )
        assert verified_email["status"] == "verified"
        verified_metadata = get_subscriber_contact_profile_metadata(
            connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
        )
        assert verified_metadata["email_verified_at"] is not None
        assert verified_metadata["phone_verified_at"] is None
        with connection.transaction():
            replayed = verify_subscriber_contact_verification_challenge(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                challenge_id=email_challenge_id, channel="email", code=email_code,
                pepper=contact_pepper, actor_user_id=operator_id,
            )
        assert replayed["status"] == "consumed"

        phone_challenge_id = str(uuid4())
        phone_code = "87654321"
        phone_digest = hash_contact_verification_code(
            phone_code, pepper=contact_pepper, tenant_id=tenant_id,
            subscriber_id=subscriber_id, challenge_id=phone_challenge_id,
            channel="phone", contact_version=contact_version,
        )
        encrypted_phone_code = encrypt_contact_verification_code(
            phone_code, tenant_id=tenant_id, subscriber_id=subscriber_id,
            challenge_id=phone_challenge_id, channel="phone",
            contact_version=contact_version, key_provider=contact_key_provider,
        )
        with connection.transaction():
            create_subscriber_contact_verification_challenge(
                connection, challenge_id=phone_challenge_id, tenant_id=tenant_id,
                subscriber_id=subscriber_id, channel="phone",
                contact_version=contact_version, code_digest=phone_digest,
                encrypted_code=encrypted_phone_code,
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
        contact_version = get_next_subscriber_contact_version(
            connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
        )
        rotated_contact = encrypt_subscriber_contact_profile(
            {"email": "new@example.com", "phone": "+8801700000001"},
            tenant_id=tenant_id, subscriber_id=subscriber_id,
            contact_version=contact_version, key_provider=contact_key_provider,
        )
        with connection.transaction():
            save_subscriber_contact_profile(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                actor_user_id=operator_id, expected_version=contact_version,
                encrypted=rotated_contact,
            )
        rotated_metadata = get_subscriber_contact_profile_metadata(
            connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
        )
        assert rotated_metadata["email_verified_at"] is None
        assert rotated_metadata["phone_verified_at"] is None
        cancelled_challenge = connection.execute(
            """
            SELECT status, delivery_status
              FROM subscriber_contact_verification_challenges
             WHERE id = %s
            """,
            (phone_challenge_id,),
        ).fetchone()
        assert cancelled_challenge == ("cancelled", "dead_letter")

        # Verify both channels on the current contact version before testing
        # SSLCommerz checkout reservation and retry behavior.
        verified_codes = {"email": "24681357", "phone": "13572468"}
        challenge_ids = {}
        for channel, code in verified_codes.items():
            challenge_id = str(uuid4())
            challenge_ids[channel] = challenge_id
            digest = hash_contact_verification_code(
                code, pepper=contact_pepper, tenant_id=tenant_id,
                subscriber_id=subscriber_id, challenge_id=challenge_id,
                channel=channel, contact_version=contact_version,
            )
            encrypted_code = encrypt_contact_verification_code(
                code, tenant_id=tenant_id, subscriber_id=subscriber_id,
                challenge_id=challenge_id, channel=channel,
                contact_version=contact_version, key_provider=contact_key_provider,
            )
            with connection.transaction():
                create_subscriber_contact_verification_challenge(
                    connection, challenge_id=challenge_id, tenant_id=tenant_id,
                    subscriber_id=subscriber_id, channel=channel,
                    contact_version=contact_version, code_digest=digest,
                    encrypted_code=encrypted_code,
                    expires_at=datetime.now(UTC) + timedelta(minutes=10),
                )
        with connection.transaction():
            verification_deliveries = lease_subscriber_contact_verification_deliveries(
                connection, channels=("email", "phone"), limit=2, lease_seconds=30,
            )
        assert {item["channel"] for item in verification_deliveries} == {"email", "phone"}
        for delivery in verification_deliveries:
            with connection.transaction():
                assert finish_subscriber_contact_verification_delivery(
                    connection, challenge_id=delivery["id"],
                    lease_token=delivery["lease_token"], outcome="delivered",
                )
        for channel, code in verified_codes.items():
            with connection.transaction():
                verified_result = verify_subscriber_contact_verification_challenge(
                    connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                    challenge_id=challenge_ids[channel], channel=channel, code=code,
                    pepper=contact_pepper, actor_user_id=operator_id,
                )
            assert verified_result["status"] == "verified"
        verified_contact_metadata = get_subscriber_contact_profile_metadata(
            connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
        )
        assert verified_contact_metadata["email_verified_at"] is not None
        assert verified_contact_metadata["phone_verified_at"] is not None

        # Bound verification attempts, enforce challenge expiry and throttle issuance.
        from time import sleep

        locked_challenge_id = str(uuid4())
        locked_code = "11112222"
        locked_digest = hash_contact_verification_code(
            locked_code, pepper=contact_pepper, tenant_id=tenant_id,
            subscriber_id=subscriber_id, challenge_id=locked_challenge_id,
            channel="email", contact_version=contact_version,
        )
        encrypted_locked_code = encrypt_contact_verification_code(
            locked_code, tenant_id=tenant_id, subscriber_id=subscriber_id,
            challenge_id=locked_challenge_id, channel="email",
            contact_version=contact_version, key_provider=contact_key_provider,
        )
        with connection.transaction():
            create_subscriber_contact_verification_challenge(
                connection, challenge_id=locked_challenge_id, tenant_id=tenant_id,
                subscriber_id=subscriber_id, channel="email",
                contact_version=contact_version, code_digest=locked_digest,
                encrypted_code=encrypted_locked_code,
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
        with connection.transaction():
            locked_delivery = lease_subscriber_contact_verification_deliveries(
                connection, channels=("email",), limit=1, lease_seconds=30,
            )
        assert len(locked_delivery) == 1
        with connection.transaction():
            assert finish_subscriber_contact_verification_delivery(
                connection, challenge_id=locked_challenge_id,
                lease_token=locked_delivery[0]["lease_token"], outcome="delivered",
            )
        for expected_attempt in range(1, 6):
            with connection.transaction():
                failed_attempt = verify_subscriber_contact_verification_challenge(
                    connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                    challenge_id=locked_challenge_id, channel="email", code="00000000",
                    pepper=contact_pepper, actor_user_id=operator_id,
                )
            assert failed_attempt["attempts"] == expected_attempt
        assert failed_attempt["status"] == "locked"

        expired_challenge_id = str(uuid4())
        expired_code = "33334444"
        expired_digest = hash_contact_verification_code(
            expired_code, pepper=contact_pepper, tenant_id=tenant_id,
            subscriber_id=subscriber_id, challenge_id=expired_challenge_id,
            channel="phone", contact_version=contact_version,
        )
        encrypted_expired_code = encrypt_contact_verification_code(
            expired_code, tenant_id=tenant_id, subscriber_id=subscriber_id,
            challenge_id=expired_challenge_id, channel="phone",
            contact_version=contact_version, key_provider=contact_key_provider,
        )
        with connection.transaction():
            create_subscriber_contact_verification_challenge(
                connection, challenge_id=expired_challenge_id, tenant_id=tenant_id,
                subscriber_id=subscriber_id, channel="phone",
                contact_version=contact_version, code_digest=expired_digest,
                encrypted_code=encrypted_expired_code,
                expires_at=datetime.now(UTC) + timedelta(seconds=2),
            )
        with connection.transaction():
            expired_delivery = lease_subscriber_contact_verification_deliveries(
                connection, channels=("phone",), limit=1, lease_seconds=30,
            )
        assert len(expired_delivery) == 1
        with connection.transaction():
            assert finish_subscriber_contact_verification_delivery(
                connection, challenge_id=expired_challenge_id,
                lease_token=expired_delivery[0]["lease_token"], outcome="delivered",
            )
        sleep(2.1)
        with connection.transaction():
            expired_result = verify_subscriber_contact_verification_challenge(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                challenge_id=expired_challenge_id, channel="phone", code=expired_code,
                pepper=contact_pepper, actor_user_id=operator_id,
            )
        assert expired_result["status"] == "expired"

        throttled_id = str(uuid4())
        throttled_digest = hash_contact_verification_code(
            "55556666", pepper=contact_pepper, tenant_id=tenant_id,
            subscriber_id=subscriber_id, challenge_id=throttled_id,
            channel="email", contact_version=contact_version,
        )
        throttled_encrypted = encrypt_contact_verification_code(
            "55556666", tenant_id=tenant_id, subscriber_id=subscriber_id,
            challenge_id=throttled_id, channel="email",
            contact_version=contact_version, key_provider=contact_key_provider,
        )
        with pytest.raises(ValueError, match="rate limit exceeded"), connection.transaction():
            create_subscriber_contact_verification_challenge(
                connection, challenge_id=throttled_id, tenant_id=tenant_id,
                subscriber_id=subscriber_id, channel="email",
                contact_version=contact_version, code_digest=throttled_digest,
                encrypted_code=throttled_encrypted,
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
        connection.execute(
            """
            INSERT INTO nas_devices (id, tenant_id, name, role, protocol, address)
            VALUES (%s, %s, 'integration-nas', 'bng', 'radius_udp', '192.0.2.55')
            """,
            (nas_id, tenant_id),
        )
        connection.execute(
            """
            INSERT INTO subscriber_credentials (tenant_id, subscriber_id, password_hash)
            VALUES (%s, %s, %s)
            """,
            (tenant_id, subscriber_id, hash_subscriber_password("integration-secret")),
        )
        connection.execute(
            "UPDATE nas_devices SET radius_profile = 'mikrotik' WHERE tenant_id = %s AND id = %s",
            (tenant_id, nas_id),
        )
        from isp_radius.aaa.authorization import authorize_subscriber

        policy_result = authorize_subscriber(
            connection,
            nas_ip="192.0.2.55",
            username="integration-user",
        )
        assert policy_result is not None
        assert policy_result.attributes == {
            "Mikrotik-Rate-Limit": "10000000/50000000"
        }

        auth_result = authenticate_subscriber(
            connection,
            nas_ip="192.0.2.55",
            username="integration-user",
            password="integration-secret",
        )
        assert auth_result is not None
        assert auth_result.tenant_id == tenant_id
        assert auth_result.download_bps == 50_000_000
        assert auth_result.upload_bps == 10_000_000

        base = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
        interim = _event("Interim-Update", base + timedelta(seconds=20), 250)
        with connection.transaction():
            assert record_accounting_event(connection, tenant_id=tenant_id, event=interim)

        # The NAS inventory name must match the canonical accounting NAS identity.
        coa_nas_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO nas_devices (id, tenant_id, name, role, protocol, address, radius_profile)
            VALUES (%s, %s, 'integration-bng', 'bng', 'radius_udp', '192.0.2.56', 'mikrotik')
            """,
            (coa_nas_id, tenant_id),
        )
        from isp_radius.aaa.dynamic_authorization_service import (
            enqueue_bandwidth_coa,
            enqueue_disconnect,
        )

        with connection.transaction():
            disconnect = enqueue_disconnect(
                connection,
                tenant_id=tenant_id,
                nas_identifier="integration-bng",
                session_id="integration-session",
                username="integration-subscriber",
                idempotency_key="integration-disconnect-001",
                requested_by="integration-operator",
            )
            coa = enqueue_bandwidth_coa(
                connection,
                tenant_id=tenant_id,
                nas_identifier="integration-bng",
                session_id="integration-session",
                username="integration-subscriber",
                download_bps=20_000_000,
                upload_bps=5_000_000,
                idempotency_key="integration-coa-001",
                requested_by="integration-operator",
            )
        assert disconnect.request_type.value == "disconnect"
        assert coa.attributes == {"Mikrotik-Rate-Limit": "5000000/20000000"}

        outbox_rows = connection.execute(
            """
            SELECT request_type, attributes, status
              FROM dynamic_authorization_requests
             WHERE tenant_id = %s
             ORDER BY request_type
            """,
            (tenant_id,),
        ).fetchall()
        assert len(outbox_rows) == 2
        assert outbox_rows[0][0] == "coa"
        assert outbox_rows[0][1] == {"Mikrotik-Rate-Limit": "5000000/20000000"}
        assert outbox_rows[0][2] == "pending"
        assert outbox_rows[1] == ("disconnect", {}, "pending")

        # A delayed Start fills the unknown start time without rewinding counters/time.
        start = _event("Start", base, 100)
        with connection.transaction():
            assert record_accounting_event(connection, tenant_id=tenant_id, event=start)
        with connection.transaction():
            assert not record_accounting_event(connection, tenant_id=tenant_id, event=start)

        # A reused NAS/session key must never let another username overwrite
        # the established session projection or its usage counters.
        conflicting_owner = _event(
            "Interim-Update",
            base + timedelta(seconds=25),
            999,
            username="different-subscriber",
        )
        with connection.transaction():
            assert record_accounting_event(
                connection, tenant_id=tenant_id, event=conflicting_owner
            )
        stale = _event("Interim-Update", base + timedelta(seconds=10), 175)
        with connection.transaction():
            assert record_accounting_event(connection, tenant_id=tenant_id, event=stale)

        stop = _event("Stop", base + timedelta(seconds=30), 300)
        with connection.transaction():
            assert record_accounting_event(connection, tenant_id=tenant_id, event=stop)

        late_start = _event("Start", base + timedelta(seconds=40), 400)
        with connection.transaction():
            assert record_accounting_event(connection, tenant_id=tenant_id, event=late_start)

        row = connection.execute(
            """
            SELECT status, started_at, last_event_at, stopped_at,
                   input_octets, output_octets, session_seconds, terminate_cause
              FROM subscriber_sessions
             WHERE tenant_id = %s AND nas_identifier = 'integration-bng'
               AND session_id = 'integration-session'
            """,
            (tenant_id,),
        ).fetchone()

        assert row[0] == "stopped"
        assert row[1] == base
        assert row[2] == base + timedelta(seconds=30)
        assert row[3] == base + timedelta(seconds=30)
        assert row[4] == 300
        assert row[5] == 600
        assert row[6] == 30
        assert row[7] == "User-Request"
        owner = connection.execute(
            """
            SELECT username FROM subscriber_sessions
             WHERE tenant_id = %s AND nas_identifier = 'integration-bng'
               AND session_id = 'integration-session'
            """,
            (tenant_id,),
        ).fetchone()
        assert owner[0] == "integration-subscriber"

        # Exercise monitoring queries against PostgreSQL, not only fake cursors.
        from isp_radius.persistence.session_monitoring_repository import (
            get_subscriber_session_summary,
            list_subscriber_sessions,
        )

        now = datetime.now(UTC)
        online_id = str(uuid4())
        stale_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO subscriber_sessions (
                id, tenant_id, nas_identifier, session_id, username, status,
                started_at, last_event_at, input_octets, output_octets, session_seconds
            ) VALUES
                (%s, %s, 'integration-bng', 'monitor-online', 'monitor-online-user',
                 'active', %s, %s, 10, 20, 0),
                (%s, %s, 'integration-bng', 'monitor-stale', 'monitor-stale-user',
                 'active', %s, %s, 30, 40, 0)
            """,
            (
                online_id, tenant_id, now - timedelta(seconds=120),
                now - timedelta(seconds=10),
                stale_id, tenant_id, now - timedelta(hours=1),
                now - timedelta(minutes=10),
            ),
        )

        online_rows = list_subscriber_sessions(
            connection, tenant_id=tenant_id, state="online",
            search="monitor-online-user", stale_after_seconds=300,
        )
        stale_rows = list_subscriber_sessions(
            connection, tenant_id=tenant_id, state="stale",
            nas_identifier="integration-bng", stale_after_seconds=300,
        )
        offline_rows = list_subscriber_sessions(
            connection, tenant_id=tenant_id, state="offline",
            search="integration-subscriber", stale_after_seconds=300,
        )
        assert [str(item["id"]) for item in online_rows] == [online_id]
        assert online_rows[0]["state"] == "online"
        assert online_rows[0]["duration_seconds"] >= 60
        assert [str(item["id"]) for item in stale_rows] == [stale_id]
        assert stale_rows[0]["state"] == "stale"
        assert [item["state"] for item in offline_rows] == ["offline"]

        monitoring_summary = get_subscriber_session_summary(
            connection, tenant_id=tenant_id, stale_after_seconds=300
        )
        assert monitoring_summary["total_sessions"] == 3
        assert monitoring_summary["online"] == 1
        assert monitoring_summary["stale"] == 1
        assert monitoring_summary["offline"] == 1

        counts = connection.execute(
            "SELECT COUNT(*) FROM accounting_events WHERE tenant_id = %s",
            (tenant_id,),
        ).fetchone()
        assert counts[0] == 6
    finally:
        connection.close()


def test_notification_worker_postgres_delivery_and_smtp_recovery():
    import smtplib

    from psycopg_pool import ConnectionPool

    from isp_radius.persistence.operator_repository import (
        enqueue_operator_security_notification,
        finish_operator_security_notification,
        lease_operator_security_notifications,
    )
    from isp_radius.worker.notification_dispatcher import (
        NotificationWorkerConfig,
        OperatorNotificationWorker,
    )

    root = Path(__file__).parents[1]
    setup = psycopg.connect(DATABASE_URL)
    pool = None
    try:
        if setup.execute(
            "SELECT to_regclass('public.operator_security_notification_outbox')"
        ).fetchone()[0] is None:
            for migration in sorted((root / "migrations").glob("[0-9][0-9][0-9][0-9]_*.sql")):
                setup.execute(migration.read_text(encoding="utf-8"))

        tenant_id, user_id = str(uuid4()), str(uuid4())
        setup.execute(
            """
            INSERT INTO tenants (id, name, slug, default_currency, timezone)
            VALUES (%s, 'Notification Worker Tenant', %s, 'BDT', 'Asia/Dhaka')
            """,
            (tenant_id, f"notify-{tenant_id[:8]}"),
        )
        from isp_radius.aaa.authentication import hash_subscriber_password

        setup.execute(
            "INSERT INTO operator_users (id, email, password_hash) VALUES (%s, %s, %s)",
            (user_id, f"notify-{user_id[:8]}@example.test",
             hash_subscriber_password("notification-integration-password")),
        )
        setup.execute(
            """
            INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
            VALUES (%s, %s, 'viewer')
            """,
            (tenant_id, user_id),
        )
        transient_id = str(uuid4())
        with setup.transaction():
            assert enqueue_operator_security_notification(
                setup, notification_id=transient_id, tenant_id=tenant_id,
                recipient_user_id=user_id, event_type="mfa.factor_reset.requested",
                dedupe_key=f"worker-transient:{transient_id}",
            )
        setup.commit()

        class RecoveringSender:
            def __init__(self):
                self.calls = 0

            def send(self, recipient, event_type, *, notification_id=None):
                self.calls += 1
                assert recipient == f"notify-{user_id[:8]}@example.test"
                assert event_type == "mfa.factor_reset.requested"
                assert notification_id == transient_id
                if self.calls == 1:
                    raise smtplib.SMTPServerDisconnected("simulated SMTP disconnect")

        class PermanentFailureSender:
            def send(self, _recipient, _event_type, *, notification_id=None):
                assert notification_id == permanent_id
                raise smtplib.SMTPDataError(550, b"mailbox unavailable")

        pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=2, open=True)
        config = NotificationWorkerConfig(
            database_url=DATABASE_URL, smtp_host="smtp.integration.test",
            smtp_from="security@example.test", retry_base_seconds=1,
            retry_max_seconds=2,
        )
        recovering_sender = RecoveringSender()
        recovery_worker = OperatorNotificationWorker(
            pool=pool, config=config, sender=recovering_sender,
        )
        assert recovery_worker.run_once() >= 1
        retry_state = setup.execute(
            "SELECT status, attempts, last_error_code FROM operator_security_notification_outbox WHERE id = %s",
            (transient_id,),
        ).fetchone()
        assert retry_state == ("pending", 1, "smtp_delivery_failed")
        setup.execute(
            """
            UPDATE operator_security_notification_outbox
               SET next_attempt_at = now() - interval '1 second'
             WHERE id = %s
            """,
            (transient_id,),
        )
        setup.commit()
        assert recovery_worker.run_once() == 1
        delivered_state = setup.execute(
            """
            SELECT status, attempts, delivered_at IS NOT NULL, lease_token IS NULL
              FROM operator_security_notification_outbox WHERE id = %s
            """,
            (transient_id,),
        ).fetchone()
        assert delivered_state == ("delivered", 2, True, True)
        assert recovering_sender.calls == 2

        permanent_id = str(uuid4())
        with setup.transaction():
            assert enqueue_operator_security_notification(
                setup, notification_id=permanent_id, tenant_id=tenant_id,
                recipient_user_id=user_id, event_type="mfa.factor_reset.completed",
                dedupe_key=f"worker-permanent:{permanent_id}",
            )
        setup.commit()

        permanent_worker = OperatorNotificationWorker(
            pool=pool, config=config, sender=PermanentFailureSender(),
        )
        assert permanent_worker.run_once() == 1
        permanent_state = setup.execute(
            """
            SELECT status, attempts, last_error_code, lease_token IS NULL
              FROM operator_security_notification_outbox WHERE id = %s
            """,
            (permanent_id,),
        ).fetchone()
        assert permanent_state == ("dead_letter", 1, "smtp_permanent_failure", True)

        # Duplicate outbox events with the same idempotency key are rejected.
        duplicate_key = f"worker-dedupe:{uuid4()}"
        with setup.transaction():
            assert enqueue_operator_security_notification(
                setup, notification_id=str(uuid4()), tenant_id=tenant_id,
                recipient_user_id=user_id, event_type="mfa.factor_reset.requested",
                dedupe_key=duplicate_key,
            )
            assert not enqueue_operator_security_notification(
                setup, notification_id=str(uuid4()), tenant_id=tenant_id,
                recipient_user_id=user_id, event_type="mfa.factor_reset.requested",
                dedupe_key=duplicate_key,
            )
        assert setup.execute(
            "SELECT count(*) FROM operator_security_notification_outbox WHERE dedupe_key = %s",
            (duplicate_key,),
        ).fetchone()[0] == 1
        # Keep this completed idempotency fixture out of the worker's claim batch.
        setup.execute(
            """
            UPDATE operator_security_notification_outbox
               SET status = 'delivered', delivered_at = now()
             WHERE dedupe_key = %s
            """,
            (duplicate_key,),
        )
        setup.commit()

        # A crashed worker's expired lease is reclaimed with a fresh fencing token.
        reclaim_id = str(uuid4())
        with setup.transaction():
            assert enqueue_operator_security_notification(
                setup, notification_id=reclaim_id, tenant_id=tenant_id,
                recipient_user_id=user_id, event_type="mfa.factor_reset.requested",
                dedupe_key=f"worker-reclaim:{reclaim_id}",
            )
        first_lease = lease_operator_security_notifications(
            setup, limit=1, lease_seconds=5, max_attempts=8,
        )
        assert len(first_lease) == 1
        first_row = first_lease[0]
        assert str(first_row[0]) == reclaim_id
        assert int(first_row[5]) == 1
        setup.execute(
            """
            UPDATE operator_security_notification_outbox
               SET lease_expires_at = now() - interval '1 second'
             WHERE id = %s
            """,
            (reclaim_id,),
        )
        setup.commit()

        # Expired leases are observable and cannot be acknowledged by the old worker.
        with setup.transaction():
            assert not finish_operator_security_notification(
                setup, notification_id=reclaim_id, lease_token=str(first_row[6]),
                outcome="delivered",
            )
        from isp_radius.persistence.operator_repository import (
            get_operator_notification_queue_metrics,
        )
        expired_metrics = get_operator_notification_queue_metrics(setup)
        assert expired_metrics[7] == 1

        second_lease = lease_operator_security_notifications(
            setup, limit=1, lease_seconds=5, max_attempts=8,
        )
        assert len(second_lease) == 1
        second_row = second_lease[0]
        assert str(second_row[0]) == reclaim_id
        assert int(second_row[5]) == 2
        assert str(first_row[6]) != str(second_row[6])

        # The old worker cannot ACK after its lease has been reclaimed.
        assert not finish_operator_security_notification(
            setup, notification_id=reclaim_id, lease_token=str(first_row[6]),
            outcome="delivered",
        )
        assert finish_operator_security_notification(
            setup, notification_id=reclaim_id, lease_token=str(second_row[6]),
            outcome="delivered",
        )
        reclaimed_state = setup.execute(
            """
            SELECT status, attempts, delivered_at IS NOT NULL,
                   lease_token IS NULL, lease_expires_at IS NULL
              FROM operator_security_notification_outbox WHERE id = %s
            """,
            (reclaim_id,),
        ).fetchone()
        assert reclaimed_state == ("delivered", 2, True, True, True)
    finally:
        if pool is not None:
            pool.close()
        setup.close()


def test_operator_recovery_redemption_and_factor_reset_are_concurrency_safe():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from isp_radius.persistence.operator_repository import (
        approve_operator_factor_reset,
        consume_operator_recovery_code,
        create_operator_factor_reset_request,
        replace_operator_recovery_codes,
    )

    root = Path(__file__).parents[1]
    setup = psycopg.connect(DATABASE_URL)
    try:
        has_reset_table = setup.execute(
            "SELECT to_regclass('public.operator_mfa_reset_requests')"
        ).fetchone()[0]
        if has_reset_table is None:
            for migration in sorted((root / "migrations").glob("[0-9][0-9][0-9][0-9]_*.sql")):
                setup.execute(migration.read_text(encoding="utf-8"))
        has_mfa_stamp = setup.execute(
            """
            SELECT 1 FROM information_schema.columns
             WHERE table_schema = 'public' AND table_name = 'operator_sessions'
               AND column_name = 'mfa_verified_at'
            """
        ).fetchone()
        if has_mfa_stamp is None:
            setup.execute(
                (root / "migrations/0020_operator_session_mfa_verification.sql").read_text(
                    encoding="utf-8"
                )
            )

        tenant_id = str(uuid4())
        requester_id, approver_id, target_id = (str(uuid4()) for _ in range(3))
        setup.execute(
            """
            INSERT INTO tenants (id, name, slug, default_currency, timezone)
            VALUES (%s, 'MFA Integration Tenant', %s, 'BDT', 'Asia/Dhaka')
            """,
            (tenant_id, f"mfa-{tenant_id[:8]}"),
        )
        from isp_radius.aaa.authentication import hash_subscriber_password

        for user_id, role in (
            (requester_id, "owner"), (approver_id, "admin"), (target_id, "viewer"),
        ):
            setup.execute(
                "INSERT INTO operator_users (id, email, password_hash) VALUES (%s, %s, %s)",
                (
                    user_id, f"mfa-{user_id[:8]}@example.test",
                    hash_subscriber_password("integration-password"),
                ),
            )
            setup.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, %s)
                """,
                (tenant_id, user_id, role),
            )

        recovery_batch = str(uuid4())
        recovery_digest = "a" * 64
        replace_operator_recovery_codes(
            setup, user_id=target_id, batch_id=recovery_batch,
            code_hashes=[recovery_digest] + [f"{value:064x}" for value in range(1, 10)],
        )
        setup.commit()

        redemption_barrier = Barrier(2)

        def redeem_once():
            redemption_barrier.wait()
            with psycopg.connect(DATABASE_URL) as connection, connection.transaction():
                return consume_operator_recovery_code(
                    connection, user_id=target_id, code_hash=recovery_digest,
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            redemption_results = list(executor.map(lambda _: redeem_once(), range(2)))
        assert redemption_results.count(recovery_batch) == 1
        assert redemption_results.count(None) == 1

        # Restore a fresh batch and seed every factor/session type so reset
        # revocation is verified against PostgreSQL, not mocked repositories.
        reset_batch = str(uuid4())
        replace_operator_recovery_codes(
            setup, user_id=target_id, batch_id=reset_batch,
            code_hashes=[f"{value:064x}" for value in range(20, 30)],
        )
        totp_id, credential_id, session_id = str(uuid4()), str(uuid4()), str(uuid4())
        setup.execute(
            """
            INSERT INTO operator_totp_factors (
                id, user_id, secret_ciphertext, nonce, key_version, wrapped_data_key,
                status, pending_expires_at, last_accepted_step, activated_at
            ) VALUES (%s, %s, %s, %s, 'integration-kms-key', %s, 'active', NULL, 10, now())
            """,
            (totp_id, target_id, b"c" * 32, b"n" * 12, b"wrapped-integration-key"),
        )
        setup.execute(
            """
            INSERT INTO operator_webauthn_credentials (
                id, user_id, credential_id, public_key, sign_count, status
            ) VALUES (%s, %s, %s, %s, 0, 'active')
            """,
            (credential_id, target_id, b"mfa-integration-credential", b"public-key"),
        )
        setup.execute(
            """
            INSERT INTO operator_sessions (
                id, tenant_id, user_id, token_hash, csrf_token_hash,
                expires_at, mfa_verified_at
            ) VALUES (%s, %s, %s, %s, %s, now() + interval '1 hour', now())
            """,
            (session_id, tenant_id, target_id, "c" * 64, "d" * 64),
        )
        request_id = str(uuid4())
        assert create_operator_factor_reset_request(
            setup, request_id=request_id, tenant_id=tenant_id,
            target_user_id=target_id, requester_user_id=requester_id,
            reason="Lost registered authenticator during integration test",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        setup.commit()

        approval_barrier = Barrier(2)

        def approve_once():
            approval_barrier.wait()
            with psycopg.connect(DATABASE_URL) as connection, connection.transaction():
                return approve_operator_factor_reset(
                    connection, request_id=request_id, tenant_id=tenant_id,
                    approver_user_id=approver_id,
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            approval_results = list(executor.map(lambda _: approve_once(), range(2)))
        assert approval_results.count(target_id) == 1
        assert approval_results.count(None) == 1

        factor_states = setup.execute(
            """
            SELECT
                (SELECT status FROM operator_totp_factors WHERE id = %s),
                (SELECT status FROM operator_webauthn_credentials WHERE id = %s),
                (SELECT revoked_at IS NOT NULL FROM operator_sessions WHERE id = %s),
                (SELECT count(*) FROM operator_mfa_recovery_codes
                  WHERE user_id = %s AND consumed_at IS NULL),
                (SELECT status FROM operator_mfa_reset_requests WHERE id = %s)
            """,
            (totp_id, credential_id, session_id, target_id, request_id),
        ).fetchone()
        assert factor_states == ("revoked", "revoked", True, 0, "completed")

        # Privileged first-factor provisioning is held until a distinct admin approves.
        from isp_radius.persistence.operator_repository import (
            approve_operator_provisioning_invitation,
            consume_operator_provisioning_invitation,
            enqueue_operator_security_notification,
            finish_operator_security_notification,
            issue_operator_provisioning_invitation,
            lease_operator_security_notifications,
            revoke_operator_provisioning_invitation,
        )

        privileged_target_id = str(uuid4())
        setup.execute(
            "INSERT INTO operator_users (id, email, password_hash) VALUES (%s, %s, %s)",
            (
                privileged_target_id, f"privileged-{privileged_target_id[:8]}@example.test",
                hash_subscriber_password("integration-password"),
            ),
        )
        setup.execute(
            """
            INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
            VALUES (%s, %s, 'admin')
            """,
            (tenant_id, privileged_target_id),
        )
        invitation_id = str(uuid4())
        invitation_digest = "e" * 64
        assert issue_operator_provisioning_invitation(
            setup, invitation_id=invitation_id, tenant_id=tenant_id,
            target_user_id=privileged_target_id, issuer_user_id=requester_id,
            token_hash=invitation_digest,
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
        setup.commit()

        approval_barrier = Barrier(2)

        def approve_invitation_once():
            approval_barrier.wait()
            with psycopg.connect(DATABASE_URL) as connection, connection.transaction():
                return approve_operator_provisioning_invitation(
                    connection, invitation_id=invitation_id, tenant_id=tenant_id,
                    approver_user_id=approver_id,
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            invitation_approvals = list(
                executor.map(lambda _: approve_invitation_once(), range(2))
            )
        assert invitation_approvals.count(privileged_target_id) == 1
        assert invitation_approvals.count(None) == 1

        with setup.transaction():
            claimed = consume_operator_provisioning_invitation(
                setup, token_hash=invitation_digest,
            )
        assert claimed is not None
        assert str(claimed[2]) == privileged_target_id
        with setup.transaction():
            assert consume_operator_provisioning_invitation(
                setup, token_hash=invitation_digest,
            ) is None

        with setup.transaction():
            assert enqueue_operator_security_notification(
                setup, notification_id=str(uuid4()), tenant_id=tenant_id,
                recipient_user_id=privileged_target_id,
                event_type="mfa.privileged_provisioning.approved",
                dedupe_key=f"test-provisioning-approved:{invitation_id}",
                payload={"invitation_id": invitation_id},
            )
        outbox = setup.execute(
            "SELECT event_type, status FROM operator_security_notification_outbox WHERE dedupe_key = %s",
            (f"test-provisioning-approved:{invitation_id}",),
        ).fetchone()
        assert outbox == ("mfa.privileged_provisioning.approved", "pending")

        # First-factor passkey challenges are bound to the exact restricted session.
        from isp_radius.persistence.operator_repository import (
            consume_operator_provisioning_webauthn_challenge,
            create_operator_provisioning_session,
            create_operator_provisioning_webauthn_challenge,
            find_pending_operator_provisioning_webauthn_challenge,
        )

        provisioning_session_id = str(uuid4())
        assert create_operator_provisioning_session(
            setup, session_id=provisioning_session_id, invitation_id=invitation_id,
            tenant_id=tenant_id, user_id=privileged_target_id,
            token_hash="c" * 64,
            expires_at=datetime.now(UTC) + timedelta(minutes=8),
        )
        provisioning_challenge_hash = "d" * 64
        with setup.transaction():
            create_operator_provisioning_webauthn_challenge(
                setup, challenge_id=str(uuid4()), session_id=provisioning_session_id,
                tenant_id=tenant_id, user_id=privileged_target_id,
                challenge_hash=provisioning_challenge_hash,
                origin="https://console.example.test", rp_id="example.test",
                expires_at=datetime.now(UTC) + timedelta(minutes=4),
            )
        assert find_pending_operator_provisioning_webauthn_challenge(
            setup, challenge_hash=provisioning_challenge_hash,
            session_id=provisioning_session_id, tenant_id=tenant_id,
            user_id=privileged_target_id, origin="https://console.example.test",
            rp_id="example.test",
        ) is not None
        assert find_pending_operator_provisioning_webauthn_challenge(
            setup, challenge_hash=provisioning_challenge_hash,
            session_id=str(uuid4()), tenant_id=tenant_id,
            user_id=privileged_target_id, origin="https://console.example.test",
            rp_id="example.test",
        ) is None
        with setup.transaction():
            assert consume_operator_provisioning_webauthn_challenge(
                setup, challenge_hash=provisioning_challenge_hash,
                session_id=provisioning_session_id, tenant_id=tenant_id,
                user_id=privileged_target_id, origin="https://console.example.test",
                rp_id="example.test",
            )
        with setup.transaction():
            assert not consume_operator_provisioning_webauthn_challenge(
                setup, challenge_hash=provisioning_challenge_hash,
                session_id=provisioning_session_id, tenant_id=tenant_id,
                user_id=privileged_target_id, origin="https://console.example.test",
                rp_id="example.test",
            )

        # Exercise the real PostgreSQL lease, acknowledgement and retry path.
        delivered_id, retry_id = str(uuid4()), str(uuid4())
        with setup.transaction():
            assert enqueue_operator_security_notification(
                setup, notification_id=delivered_id, tenant_id=tenant_id,
                recipient_user_id=privileged_target_id,
                event_type="mfa.factor_reset.requested",
                dedupe_key=f"test-notification-delivered:{delivered_id}",
                payload={"request_id": str(uuid4())},
            )
            assert enqueue_operator_security_notification(
                setup, notification_id=retry_id, tenant_id=tenant_id,
                recipient_user_id=privileged_target_id,
                event_type="mfa.recovery_code.redeemed",
                dedupe_key=f"test-notification-retry:{retry_id}",
                payload={},
            )
        with setup.transaction():
            leased_notifications = lease_operator_security_notifications(
                setup, limit=100, lease_seconds=60, max_attempts=8,
            )
        leases_by_id = {str(row[0]): row for row in leased_notifications}
        assert delivered_id in leases_by_id
        assert retry_id in leases_by_id
        delivered_lease, retry_lease = leases_by_id[delivered_id], leases_by_id[retry_id]
        with setup.transaction():
            assert finish_operator_security_notification(
                setup, notification_id=delivered_id, lease_token=str(delivered_lease[6]),
                outcome="delivered",
            )
            assert finish_operator_security_notification(
                setup, notification_id=retry_id, lease_token=str(retry_lease[6]),
                outcome="retry", retry_after_seconds=5, error_code="smtp_delivery_failed",
            )
        delivery_states = setup.execute(
            """SELECT id, status, delivered_at IS NOT NULL, lease_token IS NULL
                 FROM operator_security_notification_outbox
                WHERE id IN (%s, %s) ORDER BY id""",
            (delivered_id, retry_id),
        ).fetchall()
        states = {str(row[0]): row[1:] for row in delivery_states}
        assert states[delivered_id] == ("delivered", True, True)
        assert states[retry_id] == ("pending", False, True)

        # Revocation must return the target even when no restricted session exists.
        revoked_invitation_id, revoked_digest = str(uuid4()), "f" * 64
        with setup.transaction():
            assert issue_operator_provisioning_invitation(
                setup, invitation_id=revoked_invitation_id, tenant_id=tenant_id,
                target_user_id=target_id, issuer_user_id=requester_id,
                token_hash=revoked_digest,
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
            assert revoke_operator_provisioning_invitation(
                setup, invitation_id=revoked_invitation_id, tenant_id=tenant_id,
            ) == target_id
            assert enqueue_operator_security_notification(
                setup, notification_id=str(uuid4()), tenant_id=tenant_id,
                recipient_user_id=target_id,
                event_type="mfa.provisioning_invitation.revoked",
                dedupe_key=f"test-provisioning-revoked:{revoked_invitation_id}",
                payload={"invitation_id": revoked_invitation_id},
            )
        revoked_state = setup.execute(
            """SELECT invitation.revoked_at IS NOT NULL, notification.event_type
                 FROM operator_mfa_provisioning_invitations AS invitation
                 JOIN operator_security_notification_outbox AS notification
                   ON notification.dedupe_key = %s
                WHERE invitation.id = %s""",
            (f"test-provisioning-revoked:{revoked_invitation_id}", revoked_invitation_id),
        ).fetchone()
        assert revoked_state == (True, "mfa.provisioning_invitation.revoked")
    finally:
        setup.close()


def test_notification_dead_letter_admin_listing_and_replay():
    from isp_radius.persistence.operator_repository import (
        list_operator_notification_dead_letters,
        replay_operator_security_notification,
    )

    tenant_id, operator_id, notification_id = (
        str(uuid4()), str(uuid4()), str(uuid4()),
    )
    with psycopg.connect(DATABASE_URL) as connection:
        with connection.transaction():
            connection.execute(
                """INSERT INTO tenants (id, name, slug, default_currency, timezone)
                   VALUES (%s, 'DLQ Tenant', %s, 'BDT', 'Asia/Dhaka')""",
                (tenant_id, f"dlq-{tenant_id[:8]}"),
            )
            from isp_radius.aaa.authentication import hash_subscriber_password

            connection.execute(
                """INSERT INTO operator_users (id, email, password_hash)
                   VALUES (%s, %s, %s)""",
                (operator_id, f"dlq-{operator_id[:8]}@example.test",
                 hash_subscriber_password("dlq-test-password")),
            )
            connection.execute(
                """INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                   VALUES (%s, %s, 'admin')""",
                (tenant_id, operator_id),
            )
            connection.execute(
                """INSERT INTO operator_security_notification_outbox (
                       id, tenant_id, recipient_user_id, event_type, dedupe_key,
                       payload, status, attempts, last_error_code
                   ) VALUES (%s, %s, %s, 'mfa.factor_reset.requested', %s,
                             '{"private":"must-not-be-listed"}', 'dead_letter', 8,
                             'smtp_permanent_failure')""",
                (notification_id, tenant_id, operator_id, f"dlq:{notification_id}"),
            )
        rows = list_operator_notification_dead_letters(
            connection, tenant_id=tenant_id, limit=10, offset=0,
        )
        assert len(rows) == 1
        assert str(rows[0][0]) == notification_id
        assert rows[0][1] == "mfa.factor_reset.requested"
        assert rows[0][3] == 8
        assert rows[0][4] == "smtp_permanent_failure"
        assert len(rows[0]) == 8

        with connection.transaction():
            replay_count = replay_operator_security_notification(
                connection, notification_id=notification_id,
                tenant_id=tenant_id, actor_user_id=operator_id,
            )
        assert replay_count == 1

        state = connection.execute(
            """SELECT status, attempts, replay_count, last_error_code,
                      last_replayed_by_user_id, lease_token, lease_expires_at
                 FROM operator_security_notification_outbox WHERE id = %s""",
            (notification_id,),
        ).fetchone()
        assert state[:4] == ("pending", 0, 1, None)
        assert str(state[4]) == operator_id
        assert state[5:] == (None, None)

        with connection.transaction():
            assert replay_operator_security_notification(
                connection, notification_id=notification_id,
                tenant_id=str(uuid4()), actor_user_id=operator_id,
            ) is None
            assert replay_operator_security_notification(
                connection, notification_id=notification_id,
                tenant_id=tenant_id, actor_user_id=operator_id,
            ) is None



def test_notification_dashboard_repository_is_tenant_scoped():
    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.persistence.operator_repository import (
        get_operator_notification_dashboard,
    )

    root = Path(__file__).parents[1]
    connection = psycopg.connect(DATABASE_URL)
    try:
        if connection.execute(
            "SELECT to_regclass('public.tenants')"
        ).fetchone()[0] is None:
            for migration in sorted((root / "migrations").glob("[0-9][0-9][0-9][0-9]_*.sql")):
                connection.execute(migration.read_text(encoding="utf-8"))

        tenant_id, other_tenant_id, user_id = str(uuid4()), str(uuid4()), str(uuid4())
        connection.execute(
            """INSERT INTO tenants (id, name, slug, default_currency, timezone)
               VALUES (%s, 'Notification Dashboard Tenant', %s, 'BDT', 'Asia/Dhaka'),
                      (%s, 'Other Notification Tenant', %s, 'BDT', 'Asia/Dhaka')""",
            (tenant_id, f"nd-{tenant_id[:8]}", other_tenant_id, f"nd-{other_tenant_id[:8]}"),
        )
        connection.execute(
            "INSERT INTO operator_users (id, email, password_hash) VALUES (%s, %s, %s)",
            (user_id, f"dashboard-{user_id[:8]}@example.test",
             hash_subscriber_password("notification-dashboard-test")),
        )
        connection.execute(
            """INSERT INTO operator_security_notification_outbox
               (id, tenant_id, recipient_user_id, event_type, dedupe_key, status,
                attempts, created_at)
               VALUES (%s, %s, %s, 'mfa.factor_reset.requested', %s, 'pending',
                       2, now() - interval '10 minutes'),
                      (%s, %s, %s, 'mfa.factor_reset.requested', %s, 'pending',
                       0, now() - interval '20 minutes')""",
            (str(uuid4()), tenant_id, user_id, f"dashboard-pending-{tenant_id}",
             str(uuid4()), other_tenant_id, user_id, f"dashboard-pending-{other_tenant_id}"),
        )
        delivered_id = str(uuid4())
        connection.execute(
            """INSERT INTO operator_security_notification_outbox
               (id, tenant_id, recipient_user_id, event_type, dedupe_key, status,
                attempts, created_at, delivered_at)
               VALUES (%s, %s, %s, 'mfa.factor_reset.requested', %s, 'delivered',
                       2, now() - interval '2 hours', now() - interval '1 hour')""",
            (delivered_id, tenant_id, user_id, f"dashboard-delivered-{delivered_id}"),
        )
        dashboard = get_operator_notification_dashboard(
            connection, tenant_id=tenant_id, window_hours=24,
        )
        assert dashboard["queue"]["pending"] == 1
        assert dashboard["queue"]["delivered_total"] == 1
        assert dashboard["queue"]["retry_waiting"] == 1
        assert dashboard["window"]["delivered"] == 1
        assert dashboard["window"]["delivered_after_retry"] == 1
        assert len(dashboard["delivered_by_hour"]) == 1
        assert "payload" not in dashboard
        with pytest.raises(ValueError):
            get_operator_notification_dashboard(
                connection, tenant_id=tenant_id, window_hours=0,
            )
    finally:
        connection.close()


# Financial journal integrity tests. Kept in this module so the migration lifecycle
# test above creates the PostgreSQL schema before these cases run.


def _ledger_create_tenant_and_accounts(connection):
    tenant_id = str(uuid4())
    debit_account_id, credit_account_id = str(uuid4()), str(uuid4())
    connection.execute(
        """
        INSERT INTO tenants (id, name, slug, default_currency, timezone)
        VALUES (%s, 'Ledger Integrity Tenant', %s, 'BDT', 'Asia/Dhaka')
        """,
        (tenant_id, f"ledger-{tenant_id[:8]}"),
    )
    connection.execute(
        """
        INSERT INTO chart_of_accounts
            (id, tenant_id, code, name, account_type, currency)
        VALUES
            (%s, %s, '1000', 'Cash at Bank', 'asset', 'BDT'),
            (%s, %s, '4000', 'Service Revenue', 'revenue', 'BDT')
        """,
        (debit_account_id, tenant_id, credit_account_id, tenant_id),
    )
    return tenant_id, debit_account_id, credit_account_id


def _ledger_insert_journal(connection, tenant_id, reference, reversal_of=None):
    journal_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO journal_entries
            (id, tenant_id, reference, description, effective_at, reversal_of)
        VALUES (%s, %s, %s, 'Integration test journal', now(), %s)
        """,
        (journal_id, tenant_id, reference, reversal_of),
    )
    return journal_id


def _ledger_insert_line(
    connection, tenant_id, journal_id, account_id, line_no, side, amount, currency="BDT"
):
    line_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO journal_lines
            (id, tenant_id, journal_entry_id, account_id, line_number, side, amount, currency)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (line_id, tenant_id, journal_id, account_id, line_no, side, amount, currency),
    )
    return line_id


def test_posted_journal_is_immutable_and_account_currency_is_enforced():
    with psycopg.connect(DATABASE_URL) as connection:
        tenant_id, debit_account, credit_account = _ledger_create_tenant_and_accounts(connection)
        journal_id = _ledger_insert_journal(connection, tenant_id, f"posted-{uuid4()}")
        debit_line = _ledger_insert_line(
            connection, tenant_id, journal_id, debit_account, 1, "debit", 1250
        )
        _ledger_insert_line(
            connection, tenant_id, journal_id, credit_account, 2, "credit", 1250
        )
        connection.execute(
            "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
            (tenant_id, journal_id),
        )

        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE journal_entries SET description = 'tampered' WHERE tenant_id = %s AND id = %s",
                (tenant_id, journal_id),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE journal_lines SET amount = 1 WHERE tenant_id = %s AND id = %s",
                (tenant_id, debit_line),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "DELETE FROM journal_lines WHERE tenant_id = %s AND id = %s",
                (tenant_id, debit_line),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "DELETE FROM journal_entries WHERE tenant_id = %s AND id = %s",
                (tenant_id, journal_id),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE journal_entries SET status = 'draft' WHERE tenant_id = %s AND id = %s",
                (tenant_id, journal_id),
            )

        draft_id = _ledger_insert_journal(connection, tenant_id, f"currency-{uuid4()}")
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE journal_lines SET journal_entry_id = %s WHERE tenant_id = %s AND id = %s",
                (draft_id, tenant_id, debit_line),
            )
        with pytest.raises(psycopg.errors.ForeignKeyViolation), connection.transaction():
            _ledger_insert_line(
                connection, tenant_id, draft_id, debit_account, 1, "debit", 100, currency="USD"
            )


def test_posted_journal_must_balance_and_reversal_must_exactly_invert():
    with psycopg.connect(DATABASE_URL) as connection:
        tenant_id, debit_account, credit_account = _ledger_create_tenant_and_accounts(connection)

        unbalanced_id = _ledger_insert_journal(
            connection, tenant_id, f"unbalanced-{uuid4()}"
        )
        _ledger_insert_line(
            connection, tenant_id, unbalanced_id, debit_account, 1, "debit", 100
        )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
                (tenant_id, unbalanced_id),
            )
            connection.execute("SET CONSTRAINTS journal_posting_balance_check IMMEDIATE")

        original_id = _ledger_insert_journal(connection, tenant_id, f"original-{uuid4()}")
        _ledger_insert_line(
            connection, tenant_id, original_id, debit_account, 1, "debit", 900
        )
        _ledger_insert_line(
            connection, tenant_id, original_id, credit_account, 2, "credit", 900
        )
        connection.execute(
            "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
            (tenant_id, original_id),
        )

        reversal_id = _ledger_insert_journal(
            connection, tenant_id, f"reversal-{uuid4()}", reversal_of=original_id
        )
        _ledger_insert_line(
            connection, tenant_id, reversal_id, credit_account, 1, "debit", 900
        )
        _ledger_insert_line(
            connection, tenant_id, reversal_id, debit_account, 2, "credit", 900
        )
        connection.execute(
            "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
            (tenant_id, reversal_id),
        )
        connection.execute(
            "UPDATE journal_entries SET status = 'reversed' WHERE tenant_id = %s AND id = %s",
            (tenant_id, original_id),
        )

        state = connection.execute(
            """
            SELECT original.status, reversal.status, reversal.reversal_of
              FROM journal_entries original
              JOIN journal_entries reversal
                ON reversal.tenant_id = original.tenant_id
               AND reversal.reversal_of = original.id
             WHERE original.tenant_id = %s AND original.id = %s
            """,
            (tenant_id, original_id),
        ).fetchone()
        assert state[:2] == ("reversed", "posted")
        assert str(state[2]) == str(original_id)
        connection.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_invoice_draft_issue_idempotency_and_immutability():
    from decimal import Decimal

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.billing.invoices import (
        InvoiceLineInput,
        create_invoice_draft,
        get_invoice,
        issue_invoice,
        list_invoices,
        void_invoice,
    )
    from isp_radius.billing.reports import get_subscriber_account_statement

    connection = psycopg.connect(DATABASE_URL)
    tenant_id, operator_id = str(uuid4()), str(uuid4())
    plan_id, subscriber_id = str(uuid4()), str(uuid4())
    receivable_id, revenue_id = str(uuid4()), str(uuid4())
    invoice_id = None
    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'Invoice Integration Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"invoice-{tenant_id[:8]}"),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (
                    operator_id, f"invoice-{operator_id[:8]}@example.test",
                    hash_subscriber_password("invoice-integration-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )
            connection.execute(
                """
                INSERT INTO service_plans (
                    id, tenant_id, code, name, price, currency,
                    billing_period_days, download_bps, upload_bps
                ) VALUES (%s, %s, 'INV-BASIC', 'Invoice Basic 50M', 500, 'BDT',
                          30, 50000000, 10000000)
                """,
                (plan_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO subscribers (
                    id, tenant_id, username, full_name, status, service_plan_id
                ) VALUES (%s, %s, 'invoice-user', 'Invoice Customer', 'active', %s)
                """,
                (subscriber_id, tenant_id, plan_id),
            )
            connection.execute(
                """
                INSERT INTO chart_of_accounts (
                    id, tenant_id, code, name, account_type, currency
                ) VALUES
                    (%s, %s, '1100-AR', 'Accounts Receivable', 'asset', 'BDT'),
                    (%s, %s, '4000-REV', 'Service Revenue', 'revenue', 'BDT')
                """,
                (receivable_id, tenant_id, revenue_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO invoice_posting_profiles (
                    tenant_id, currency, receivable_account_id, service_revenue_account_id
                ) VALUES (%s, 'BDT', %s, %s)
                """,
                (tenant_id, receivable_id, revenue_id),
            )
            line = InvoiceLineInput(
                description="Monthly service",
                quantity=Decimal("1.0000"),
                unit_price=Decimal(0),
                service_plan_id=plan_id,
            )
            draft = create_invoice_draft(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="invoice-draft-integration-001",
                due_date=date(2026, 12, 20),
                lines=(line,),
                service_period_start=date(2026, 12, 1),
                service_period_end=date(2026, 12, 31),
            )
            invoice_id = str(draft["id"])
            assert draft["status"] == "draft"
            assert draft["customer_name"] == "Invoice Customer"
            assert draft["total"] == Decimal("500.0000")
            assert draft["lines"][0]["plan_name"] == "Invoice Basic 50M"

            replay = create_invoice_draft(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="invoice-draft-integration-001",
                due_date=date(2026, 12, 20),
                lines=(line,),
                service_period_start=date(2026, 12, 1),
                service_period_end=date(2026, 12, 31),
            )
            assert str(replay["id"]) == invoice_id

            with pytest.raises(ValueError, match="different invoice request"):
                create_invoice_draft(
                    connection,
                    tenant_id=tenant_id,
                    subscriber_id=subscriber_id,
                    created_by=operator_id,
                    idempotency_key="invoice-draft-integration-001",
                    due_date=date(2026, 12, 21),
                    lines=(line,),
                )

            connection.execute(
                """
                UPDATE service_plans
                   SET price = 600, name = 'Invoice Basic 60M'
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, plan_id),
            )
            issued = issue_invoice(
                connection,
                tenant_id=tenant_id,
                invoice_id=invoice_id,
                issue_date=date(2026, 12, 5),
            )
            assert issued["status"] == "issued"
            assert issued["invoice_number"] == "INV-2026-000001"
            assert issued["issued_at"] is not None
            assert issued["total"] == Decimal("600.0000")
            assert issued["lines"][0]["unit_price"] == Decimal("600.0000")
            assert issued["lines"][0]["plan_name"] == "Invoice Basic 60M"
            journal = connection.execute(
                """
                SELECT status FROM journal_entries
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, issued["journal_entry_id"]),
            ).fetchone()
            assert journal == ("posted",)
            journal_totals = connection.execute(
                """
                SELECT
                    SUM(amount) FILTER (WHERE side = 'debit'),
                    SUM(amount) FILTER (WHERE side = 'credit')
                  FROM journal_lines
                 WHERE tenant_id = %s AND journal_entry_id = %s
                """,
                (tenant_id, issued["journal_entry_id"]),
            ).fetchone()
            assert journal_totals == (Decimal("600.0000"), Decimal("600.0000"))
            listed = list_invoices(
                connection, tenant_id=tenant_id, status="issued", limit=10, offset=0,
            )
            assert listed["total"] == 1
            assert str(listed["items"][0]["id"]) == invoice_id

        with pytest.raises(LookupError, match="not found"):
            get_invoice(
                connection,
                tenant_id=str(uuid4()),
                invoice_id=invoice_id,
            )

        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE invoices SET total = 1 WHERE tenant_id = %s AND id = %s",
                (tenant_id, invoice_id),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE invoice_lines SET unit_price = 1 WHERE tenant_id = %s AND invoice_id = %s",
                (tenant_id, invoice_id),
            )

        with connection.transaction():
            voided = void_invoice(
                connection,
                tenant_id=tenant_id,
                invoice_id=invoice_id,
                voided_by=operator_id,
                idempotency_key="invoice-void-integration-001",
                reason="Invoice issued in error before settlement",
            )
            assert voided["status"] == "void"
            assert voided["void_reason"] == "Invoice issued in error before settlement"
            assert str(voided["voided_by"]) == operator_id
            assert voided["reversal_journal_entry_id"] is not None
            replay = void_invoice(
                connection,
                tenant_id=tenant_id,
                invoice_id=invoice_id,
                voided_by=operator_id,
                idempotency_key="invoice-void-integration-001",
                reason="Invoice issued in error before settlement",
            )
            assert replay["status"] == "void"
            assert replay["reversal_journal_entry_id"] == voided["reversal_journal_entry_id"]
            with pytest.raises(ValueError, match="different void request"):
                void_invoice(
                    connection,
                    tenant_id=tenant_id,
                    invoice_id=invoice_id,
                    voided_by=operator_id,
                    idempotency_key="invoice-void-integration-001",
                    reason="A different reason for this retry",
                )
            void_list = list_invoices(
                connection, tenant_id=tenant_id, status="void", limit=10, offset=0,
            )
            assert void_list["total"] == 1
            assert str(void_list["items"][0]["id"]) == invoice_id
            statuses = connection.execute(
                """
                SELECT original.status, reversal.status, reversal.reversal_of
                  FROM journal_entries original
                  JOIN journal_entries reversal
                    ON reversal.tenant_id = original.tenant_id
                   AND reversal.reversal_of = original.id
                 WHERE original.tenant_id = %s AND original.id = %s
                """,
                (tenant_id, issued["journal_entry_id"]),
            ).fetchone()
            assert statuses[:2] == ("reversed", "posted")
            assert str(statuses[2]) == str(issued["journal_entry_id"])
            void_events = connection.execute(
                "SELECT COUNT(*) FROM invoice_void_events WHERE tenant_id = %s AND invoice_id = %s",
                (tenant_id, invoice_id),
            ).fetchone()[0]
            assert void_events == 1
            statement = get_subscriber_account_statement(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                date_from=date.today() - timedelta(days=1),
                date_to=date.today() + timedelta(days=1),
                limit=1,
                offset=0,
            )
            assert statement["subscriber"]["username"] == "invoice-user"
            assert statement["total"] == 2
            assert len(statement["items"]) == 1
            assert statement["items"][0]["transaction_type"] == "invoice_issued"
            assert statement["items"][0]["running_balance"] == Decimal("600.0000")
            assert statement["currency_totals"] == [{
                "currency": "BDT",
                "opening_balance": Decimal(0),
                "period_debits": Decimal("600.0000"),
                "period_credits": Decimal("600.0000"),
                "closing_balance": Decimal("0.0000"),
                "transaction_count": 2,
            }]
            second_page = get_subscriber_account_statement(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                date_from=date.today() - timedelta(days=1),
                date_to=date.today() + timedelta(days=1),
                limit=1,
                offset=1,
            )
            assert second_page["items"][0]["transaction_type"] == "invoice_void"
            assert second_page["items"][0]["running_balance"] == Decimal("0.0000")
    finally:
        connection.close()


def test_payment_manual_gateway_idempotency_and_ledger_posting(monkeypatch):
    from decimal import Decimal
    from zoneinfo import ZoneInfo

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.api.payment_gateway_accounts import create_payment_gateway_account_router
    from isp_radius.api.sslcommerz import create_sslcommerz_webhook_router
    from isp_radius.billing.gateways import VerifiedGatewayEvent
    from isp_radius.billing.payments import (
        create_payment_intent,
        get_payment,
        get_payment_intent,
        list_payments,
        process_verified_gateway_event,
        record_manual_payment,
    )
    from isp_radius.billing.sslcommerz import SSLCommerzValidation
    from isp_radius.persistence.payment_gateway_credentials_repository import (
        create_or_rotate_payment_gateway_credentials,
        disable_payment_gateway_account,
        get_next_payment_gateway_credential_version,
        resolve_active_payment_gateway_credential,
    )
    from isp_radius.persistence.subscriber_contacts_repository import (
        get_next_subscriber_contact_version,
        save_subscriber_contact_profile,
    )
    from isp_radius.security.operator_auth import OperatorPrincipal
    from isp_radius.security.payment_gateway_credentials import encrypt_gateway_credentials
    from isp_radius.security.subscriber_contacts import encrypt_subscriber_contact_profile

    connection = psycopg.connect(DATABASE_URL)
    tenant_id, operator_id = str(uuid4()), str(uuid4())
    reviewer_id, releaser_id = str(uuid4()), str(uuid4())
    plan_id, subscriber_id = str(uuid4()), str(uuid4())
    settlement_id, credit_id = str(uuid4()), str(uuid4())

    class _PaymentCredentialKeyProvider:
        def generate_data_key(self):
            return b"z" * 32, b"wrapped-reenable-key", "test-kms-version"

        def decrypt_data_key(self, *, wrapped_key, key_version):
            assert wrapped_key == b"wrapped-reenable-key"
            assert key_version == "test-kms-version"
            return b"z" * 32

    gateway_key_provider = _PaymentCredentialKeyProvider()
    class _SubscriberContactKeyProvider:
        def generate_data_key(self):
            return b"s" * 32, b"wrapped-subscriber-contact", "test-contact-kms-version"

        def decrypt_data_key(self, *, wrapped_key, key_version):
            assert wrapped_key == b"wrapped-subscriber-contact"
            assert key_version == "test-contact-kms-version"
            return b"s" * 32

    contact_key_provider = _SubscriberContactKeyProvider()
    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'Payment Intake Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"payment-{tenant_id[:8]}"),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (
                    operator_id, f"payment-{operator_id[:8]}@example.test",
                    hash_subscriber_password("payment-integration-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES
                    (%s, %s, %s),
                    (%s, %s, %s)
                """,
                (
                    reviewer_id, f"reviewer-{reviewer_id[:8]}@example.test",
                    hash_subscriber_password("reviewer-integration-password"),
                    releaser_id, f"releaser-{releaser_id[:8]}@example.test",
                    hash_subscriber_password("releaser-integration-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES
                    (%s, %s, 'billing'),
                    (%s, %s, 'owner')
                """,
                (tenant_id, reviewer_id, tenant_id, releaser_id),
            )
            connection.execute(
                """
                INSERT INTO service_plans (
                    id, tenant_id, code, name, price, currency,
                    billing_period_days, download_bps, upload_bps
                ) VALUES (%s, %s, 'PAY-BASIC', 'Payment Basic', 500, 'BDT',
                          30, 50000000, 10000000)
                """,
                (plan_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO subscribers (
                    id, tenant_id, username, full_name, status, service_plan_id
                ) VALUES (%s, %s, 'payment-user', 'Payment Customer', 'active', %s)
                """,
                (subscriber_id, tenant_id, plan_id),
            )
            contact_version = get_next_subscriber_contact_version(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
            )
            encrypted_contact = encrypt_subscriber_contact_profile(
                {"email": "payment-customer@example.test", "phone": "+8801700000000"},
                tenant_id=tenant_id, subscriber_id=subscriber_id,
                contact_version=contact_version, key_provider=contact_key_provider,
            )
            save_subscriber_contact_profile(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                actor_user_id=operator_id, expected_version=contact_version,
                encrypted=encrypted_contact,
            )
            connection.execute(
                "SELECT set_config('isp_radius.contact_verification', 'verified', true)"
            )
            connection.execute(
                """
                UPDATE subscriber_contact_profiles
                   SET email_verified_at = now(), phone_verified_at = now()
                 WHERE tenant_id = %s AND subscriber_id = %s
                """,
                (tenant_id, subscriber_id),
            )
            connection.execute(
                """
                INSERT INTO chart_of_accounts (
                    id, tenant_id, code, name, account_type, currency
                ) VALUES
                    (%s, %s, '1000-CASH', 'Cash and Clearing', 'asset', 'BDT'),
                    (%s, %s, '2100-ADV', 'Customer Advances', 'liability', 'BDT')
                """,
                (settlement_id, tenant_id, credit_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO payment_posting_profiles (
                    tenant_id, currency, channel,
                    settlement_account_id, customer_credit_account_id
                ) VALUES
                    (%s, 'BDT', 'bank_transfer', %s, %s),
                    (%s, 'BDT', 'gateway', %s, %s)
                """,
                (tenant_id, settlement_id, credit_id,
                 tenant_id, settlement_id, credit_id),
            )

            received_at = datetime.now(UTC) - timedelta(minutes=2)
            manual = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="manual-payment-integration-001",
                amount=Decimal("125.5000"),
                currency="BDT",
                channel="bank_transfer",
                reference="BANK-REF-1001",
                reason="Verified customer bank transfer",
                payer_name="Payment Customer",
                received_at=received_at,
            )
            assert manual["payment_number"] == (
                f"PAY-{received_at.astimezone(ZoneInfo('Asia/Dhaka')).year}-000001"
            )
            assert manual["amount"] == Decimal("125.5000")
            replay = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="manual-payment-integration-001",
                amount=Decimal("125.5000"),
                currency="BDT",
                channel="bank_transfer",
                reference="BANK-REF-1001",
                reason="Verified customer bank transfer",
                payer_name="Payment Customer",
                received_at=received_at,
            )
            assert str(replay["id"]) == str(manual["id"])
            with pytest.raises(ValueError, match="reference has already"):
                record_manual_payment(
                    connection,
                    tenant_id=tenant_id,
                    subscriber_id=subscriber_id,
                    created_by=operator_id,
                    idempotency_key="manual-payment-integration-002",
                    amount=Decimal("125.5000"),
                    currency="BDT",
                    channel="bank_transfer",
                    reference="BANK-REF-1001",
                    reason="Duplicate bank reference",
                    payer_name="Payment Customer",
                    received_at=received_at,
                )
            with pytest.raises(ValueError, match="different payment"):
                record_manual_payment(
                    connection,
                    tenant_id=tenant_id,
                    subscriber_id=subscriber_id,
                    created_by=operator_id,
                    idempotency_key="manual-payment-integration-001",
                    amount=Decimal("126.0000"),
                    currency="BDT",
                    channel="bank_transfer",
                    reference="BANK-REF-1001",
                    reason="Verified customer bank transfer",
                    payer_name="Payment Customer",
                    received_at=received_at,
                )

            manual_journal = connection.execute(
                """
                SELECT status FROM journal_entries
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, manual["journal_entry_id"]),
            ).fetchone()
            assert manual_journal == ("posted",)

            connection.execute(
                """
                INSERT INTO payment_gateway_accounts (
                    tenant_id, provider, account_key, active_credential_version,
                    status, created_by, updated_by
                ) VALUES (%s, 'testgateway', 'integration-merchant', NULL,
                          'disabled', %s, %s)
                """,
                (tenant_id, operator_id, operator_id),
            )
            connection.execute(
                """
                INSERT INTO payment_gateway_credential_versions (
                    tenant_id, provider, account_key, credential_version,
                    ciphertext, nonce, wrapped_data_key, kms_key_version, created_by
                ) VALUES (%s, 'testgateway', 'integration-merchant', 1,
                          %s, %s, %s, 'test-kms-version', %s)
                """,
                (tenant_id, b"x" * 17, b"n" * 12, b"wrapped-key", operator_id),
            )
            connection.execute(
                """
                UPDATE payment_gateway_accounts
                   SET active_credential_version = 1, status = 'active',
                       updated_by = %s, updated_at = now()
                 WHERE tenant_id = %s AND provider = 'testgateway'
                   AND account_key = 'integration-merchant'
                """,
                (operator_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO payment_gateway_accounts (
                    tenant_id, provider, account_key, active_credential_version,
                    status, created_by, updated_by
                ) VALUES (%s, 'testgateway', 'integration-merchant-two', NULL,
                          'disabled', %s, %s)
                """,
                (tenant_id, operator_id, operator_id),
            )
            connection.execute(
                """
                INSERT INTO payment_gateway_credential_versions (
                    tenant_id, provider, account_key, credential_version,
                    ciphertext, nonce, wrapped_data_key, kms_key_version, created_by
                ) VALUES (%s, 'testgateway', 'integration-merchant-two', 1,
                          %s, %s, %s, 'test-kms-version', %s)
                """,
                (tenant_id, b"y" * 17, b"m" * 12, b"wrapped-key-two", operator_id),
            )
            connection.execute(
                """
                UPDATE payment_gateway_accounts
                   SET active_credential_version = 1, status = 'active',
                       updated_by = %s, updated_at = now()
                 WHERE tenant_id = %s AND provider = 'testgateway'
                   AND account_key = 'integration-merchant-two'
                """,
                (operator_id, tenant_id),
            )

            expiry = datetime.now(UTC) + timedelta(minutes=10)

            # Exercise the SSLCommerz checkout-session schema and repository against real
            # PostgreSQL, including durable retries and terminal-record immutability.
            from isp_radius.persistence.payment_gateway_checkout_repository import (
                complete_sslcommerz_checkout,
                reserve_sslcommerz_checkout,
            )

            sslcommerz_version = get_next_payment_gateway_credential_version(
                connection,
                tenant_id=tenant_id,
                provider="sslcommerz",
                account_key="sslcommerz-main",
            )
            sslcommerz_encrypted = encrypt_gateway_credentials(
                {
                    "store_id": "sandbox-store",
                    "store_passwd": "sandbox-password",
                    "environment": "sandbox",
                },
                tenant_id=tenant_id,
                provider="sslcommerz",
                account_key="sslcommerz-main",
                credential_version=sslcommerz_version,
                key_provider=_PaymentCredentialKeyProvider(),
            )
            with connection.transaction():
                sslcommerz_account = create_or_rotate_payment_gateway_credentials(
                    connection,
                    tenant_id=tenant_id,
                    actor_user_id=operator_id,
                    provider="sslcommerz",
                    account_key="sslcommerz-main",
                    credential_version=sslcommerz_version,
                    encrypted=sslcommerz_encrypted,
                )
            assert sslcommerz_account["credential_version"] == 1

            sslcommerz_intent = create_payment_intent(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="sslcommerz-checkout-integration-001",
                provider="sslcommerz",
                gateway_account_key="sslcommerz-main",
                provider_order_reference="SSL-ORDER-1001",
                amount=Decimal("125.0000"),
                currency="BDT",
                expires_at=expiry,
            )
            contact_digest = "c" * 64
            with connection.transaction():
                checkout_reservation = reserve_sslcommerz_checkout(
                    connection,
                    tenant_id=tenant_id,
                    intent_id=str(sslcommerz_intent["id"]),
                    actor_user_id=operator_id,
                    credential_version=sslcommerz_version,
                    customer_data_digest=contact_digest,
                    subscriber_contact_version=contact_version,
                )
            assert checkout_reservation["status"] == "creating"
            assert checkout_reservation["duplicate"] is False
            assert checkout_reservation["amount"] == Decimal("125.0000")
            assert checkout_reservation["currency"] == "BDT"
            assert checkout_reservation["order_reference"] == "SSL-ORDER-1001"

            checkout_url = "https://sandbox.sslcommerz.com/gwprocess/v4/test-session"
            with connection.transaction():
                complete_sslcommerz_checkout(
                    connection,
                    tenant_id=tenant_id,
                    session_id=str(checkout_reservation["session_id"]),
                    provider_session_key="sandbox-session-1001",
                    checkout_url=checkout_url,
                )
            with connection.transaction():
                checkout_retry = reserve_sslcommerz_checkout(
                    connection,
                    tenant_id=tenant_id,
                    intent_id=str(sslcommerz_intent["id"]),
                    actor_user_id=operator_id,
                    credential_version=sslcommerz_version,
                    customer_data_digest=contact_digest,
                    subscriber_contact_version=contact_version,
                )
            assert checkout_retry["status"] == "created"
            assert checkout_retry["duplicate"] is True
            assert checkout_retry["session_key"] == "sandbox-session-1001"
            assert checkout_retry["checkout_url"] == checkout_url

            with pytest.raises(ValueError, match="different customer contact data"), connection.transaction():
                reserve_sslcommerz_checkout(
                    connection,
                    tenant_id=tenant_id,
                    intent_id=str(sslcommerz_intent["id"]),
                    actor_user_id=operator_id,
                    credential_version=sslcommerz_version,
                    customer_data_digest="d" * 64,
                    subscriber_contact_version=contact_version,
                )
            stored_checkout = connection.execute(
                """
                SELECT status, credential_version, customer_data_digest,
                       subscriber_contact_version, provider_session_key, checkout_url
                  FROM payment_gateway_checkout_sessions
                 WHERE tenant_id = %s AND payment_intent_id = %s
                """,
                (tenant_id, sslcommerz_intent["id"]),
            ).fetchone()
            assert stored_checkout == (
                "created", 1, contact_digest, contact_version,
                "sandbox-session-1001", checkout_url,
            )
            with pytest.raises(psycopg.errors.RaiseException, match="immutable"), connection.transaction():
                connection.execute(
                    """
                    UPDATE payment_gateway_checkout_sessions
                       SET checkout_url = 'https://sandbox.sslcommerz.com/gwprocess/v4/tampered'
                     WHERE tenant_id = %s AND payment_intent_id = %s
                    """,
                    (tenant_id, sslcommerz_intent["id"]),
                )

            # Stripe uses a separate durable checkout table and the same verified
            # subscriber-contact provenance, without changing SSLCommerz persistence.
            from isp_radius.persistence.stripe_checkout_repository import (
                complete_stripe_checkout,
                reserve_stripe_checkout,
            )

            stripe_version = get_next_payment_gateway_credential_version(
                connection, tenant_id=tenant_id, provider="stripe", account_key="stripe-main",
            )
            stripe_encrypted = encrypt_gateway_credentials(
                {
                    "secret_key": "sk_test_" + "k" * 24,
                    "webhook_signing_secret": "whsec_" + "s" * 24,
                    "environment": "sandbox",
                },
                tenant_id=tenant_id, provider="stripe", account_key="stripe-main",
                credential_version=stripe_version,
                key_provider=_PaymentCredentialKeyProvider(),
            )
            with connection.transaction():
                stripe_account = create_or_rotate_payment_gateway_credentials(
                    connection, tenant_id=tenant_id, actor_user_id=operator_id,
                    provider="stripe", account_key="stripe-main",
                    credential_version=stripe_version, encrypted=stripe_encrypted,
                )
            assert stripe_account["credential_version"] == 1

            stripe_expiry = datetime.now(UTC) + timedelta(minutes=35)
            stripe_intent = create_payment_intent(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                created_by=operator_id, idempotency_key="stripe-checkout-integration-001",
                provider="stripe", gateway_account_key="stripe-main",
                provider_order_reference="STRIPE-ORDER-1001",
                amount=Decimal("125.5000"), currency="BDT", expires_at=stripe_expiry,
            )
            stripe_contact_digest = "f" * 64
            with connection.transaction():
                stripe_reservation = reserve_stripe_checkout(
                    connection, tenant_id=tenant_id, intent_id=str(stripe_intent["id"]),
                    actor_user_id=operator_id, credential_version=stripe_version,
                    customer_data_digest=stripe_contact_digest,
                    subscriber_contact_version=contact_version,
                )
            assert stripe_reservation["status"] == "creating"
            assert stripe_reservation["duplicate"] is False
            assert stripe_reservation["amount"] == Decimal("125.5000")
            assert stripe_reservation["order_reference"] == "STRIPE-ORDER-1001"

            stripe_checkout_url = "https://checkout.stripe.com/c/pay/cs_test_1234567890"
            with connection.transaction():
                complete_stripe_checkout(
                    connection, tenant_id=tenant_id,
                    session_id=str(stripe_reservation["session_id"]),
                    provider_session_id="cs_test_1234567890",
                    checkout_url=stripe_checkout_url,
                )
            with connection.transaction():
                stripe_retry = reserve_stripe_checkout(
                    connection, tenant_id=tenant_id, intent_id=str(stripe_intent["id"]),
                    actor_user_id=operator_id, credential_version=stripe_version,
                    customer_data_digest=stripe_contact_digest,
                    subscriber_contact_version=contact_version,
                )
            assert stripe_retry["status"] == "created"
            assert stripe_retry["duplicate"] is True
            assert stripe_retry["provider_session_id"] == "cs_test_1234567890"
            assert stripe_retry["checkout_url"] == stripe_checkout_url
            with pytest.raises(psycopg.errors.RaiseException, match="immutable"), connection.transaction():
                connection.execute(
                    """
                    UPDATE stripe_checkout_sessions
                       SET checkout_url = 'https://checkout.stripe.com/c/pay/tampered'
                     WHERE tenant_id = %s AND payment_intent_id = %s
                    """,
                    (tenant_id, stripe_intent["id"]),
                )

            pending_stripe_intent = create_payment_intent(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                created_by=operator_id, idempotency_key="stripe-contact-rotation-002",
                provider="stripe", gateway_account_key="stripe-main",
                provider_order_reference="STRIPE-ORDER-1002",
                amount=Decimal("50.0000"), currency="BDT", expires_at=stripe_expiry,
            )
            with connection.transaction():
                reserve_stripe_checkout(
                    connection, tenant_id=tenant_id, intent_id=str(pending_stripe_intent["id"]),
                    actor_user_id=operator_id, credential_version=stripe_version,
                    customer_data_digest="9" * 64,
                    subscriber_contact_version=contact_version,
                )

            # bKash Tokenized Checkout has its own session table and encrypted
            # token cache. Token refresh is serialized across workers by a fenced lease.
            from isp_radius.billing.bkash import BkashToken
            from isp_radius.persistence.bkash_checkout_repository import (
                complete_bkash_checkout,
                get_bkash_access_token,
                reserve_bkash_checkout,
            )
            bkash_version = get_next_payment_gateway_credential_version(
                connection, tenant_id=tenant_id, provider="bkash", account_key="bkash-main",
            )
            bkash_encrypted = encrypt_gateway_credentials(
                {
                    "app_key": "bkash-test-app-key",
                    "app_secret": "bkash-test-app-secret",
                    "username": "bkash-test-user",
                    "password": "bkash-test-password",
                    "environment": "sandbox",
                },
                tenant_id=tenant_id, provider="bkash", account_key="bkash-main",
                credential_version=bkash_version,
                key_provider=_PaymentCredentialKeyProvider(),
            )
            with connection.transaction():
                bkash_account = create_or_rotate_payment_gateway_credentials(
                    connection, tenant_id=tenant_id, actor_user_id=operator_id,
                    provider="bkash", account_key="bkash-main",
                    credential_version=bkash_version, encrypted=bkash_encrypted,
                )
            assert bkash_account["credential_version"] == 1

            bkash_expiry = datetime.now(UTC) + timedelta(hours=2)
            bkash_intent = create_payment_intent(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                created_by=operator_id, idempotency_key="bkash-checkout-integration-001",
                provider="bkash", gateway_account_key="bkash-main",
                provider_order_reference="BKASH-ORDER-1001",
                amount=Decimal("125.5000"), currency="BDT", expires_at=bkash_expiry,
            )
            bkash_contact_digest = hashlib.sha256(
                f"{tenant_id}:{subscriber_id}:{contact_version}".encode()
            ).hexdigest()
            with connection.transaction():
                bkash_reservation = reserve_bkash_checkout(
                    connection, tenant_id=tenant_id, intent_id=str(bkash_intent["id"]),
                    actor_user_id=operator_id, credential_version=bkash_version,
                    customer_data_digest=bkash_contact_digest,
                    subscriber_contact_version=contact_version,
                )
            assert bkash_reservation["status"] == "creating"
            assert bkash_reservation["amount"] == Decimal("125.5000")
            assert bkash_reservation["currency"] == "BDT"
            assert bkash_reservation["order_reference"] == "BKASH-ORDER-1001"

            bkash_checkout_url = (
                "https://merchantdemo.sandbox.bka.sh/checkout?paymentId=TR0001VK1565072365492"
            )
            with connection.transaction():
                complete_bkash_checkout(
                    connection, tenant_id=tenant_id,
                    session_id=str(bkash_reservation["session_id"]),
                    provider_payment_id="TR0001VK1565072365492",
                    checkout_url=bkash_checkout_url,
                )
            with connection.transaction():
                bkash_retry = reserve_bkash_checkout(
                    connection, tenant_id=tenant_id, intent_id=str(bkash_intent["id"]),
                    actor_user_id=operator_id, credential_version=bkash_version,
                    customer_data_digest=bkash_contact_digest,
                    subscriber_contact_version=contact_version,
                )
            assert bkash_retry["status"] == "created"
            assert bkash_retry["duplicate"] is True
            assert bkash_retry["provider_payment_id"] == "TR0001VK1565072365492"
            assert bkash_retry["checkout_url"] == bkash_checkout_url
            with pytest.raises(psycopg.errors.RaiseException, match="immutable"), connection.transaction():
                connection.execute(
                    """
                    UPDATE bkash_checkout_sessions
                       SET checkout_url = 'https://merchantdemo.sandbox.bka.sh/checkout?tampered=1'
                     WHERE tenant_id = %s AND payment_intent_id = %s
                    """,
                    (tenant_id, bkash_intent["id"]),
                )

            class _BkashTokenClient:
                def __init__(self):
                    self.grants = 0
                    self.refreshes = 0

                def _token(self, prefix):
                    now = datetime.now(UTC)
                    return BkashToken(
                        id_token=prefix + "-access-token-0123456789",
                        refresh_token=prefix + "-refresh-token-0123456789",
                        expires_at=now + timedelta(hours=1),
                        refresh_expires_at=now + timedelta(days=28),
                    )

                def grant_token(self):
                    self.grants += 1
                    return self._token("grant")

                def refresh_token(self, _refresh_token):
                    self.refreshes += 1
                    return self._token("refresh")

            bkash_token_client = _BkashTokenClient()
            bkash_token_account = {
                "tenant_id": tenant_id, "account_key": "bkash-main",
                "credential_version": bkash_version,
            }
            first_bkash_token = get_bkash_access_token(
                connection, account=bkash_token_account, credentials=object(),
                client=bkash_token_client, key_provider=_PaymentCredentialKeyProvider(),
            )
            cached_bkash_token = get_bkash_access_token(
                connection, account=bkash_token_account, credentials=object(),
                client=bkash_token_client, key_provider=_PaymentCredentialKeyProvider(),
            )
            assert first_bkash_token.id_token == cached_bkash_token.id_token
            assert bkash_token_client.grants == 1
            assert bkash_token_client.refreshes == 0
            token_cache_row = connection.execute(
                """
                SELECT ciphertext, nonce, wrapped_data_key, access_expires_at,
                       refresh_expires_at, lease_id, lease_expires_at
                  FROM bkash_token_cache
                 WHERE tenant_id = %s AND gateway_account_key = 'bkash-main'
                   AND credential_version = %s
                """,
                (tenant_id, bkash_version),
            ).fetchone()
            assert token_cache_row[0] is not None
            assert first_bkash_token.id_token.encode() not in bytes(token_cache_row[0])
            assert token_cache_row[5] is None and token_cache_row[6] is None

            connection.execute(
                """
                UPDATE bkash_token_cache
                   SET access_expires_at = now() - interval '2 minutes'
                 WHERE tenant_id = %s AND gateway_account_key = 'bkash-main'
                   AND credential_version = %s
                """,
                (tenant_id, bkash_version),
            )
            refreshed_bkash_token = get_bkash_access_token(
                connection, account=bkash_token_account, credentials=object(),
                client=bkash_token_client, key_provider=_PaymentCredentialKeyProvider(),
            )
            assert refreshed_bkash_token.id_token.startswith("refresh-")
            assert bkash_token_client.refreshes == 1

            connection.execute(
                """
                UPDATE bkash_token_cache
                   SET access_expires_at = now() - interval '2 minutes',
                       lease_id = %s, lease_expires_at = now() + interval '1 minute'
                 WHERE tenant_id = %s AND gateway_account_key = 'bkash-main'
                   AND credential_version = %s
                """,
                (str(uuid4()), tenant_id, bkash_version),
            )
            reclaimed_bkash_token = get_bkash_access_token(
                connection, account=bkash_token_account, credentials=object(),
                client=bkash_token_client, key_provider=_PaymentCredentialKeyProvider(),
            )
            assert reclaimed_bkash_token.id_token.startswith("refresh-")
            assert bkash_token_client.refreshes == 2
            reclaimed_lease = connection.execute(
                """
                SELECT lease_id, lease_expires_at
                  FROM bkash_token_cache
                 WHERE tenant_id = %s AND gateway_account_key = 'bkash-main'
                   AND credential_version = %s
                """,
                (tenant_id, bkash_version),
            ).fetchone()
            assert reclaimed_lease == (None, None)

            pending_bkash_intent = create_payment_intent(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                created_by=operator_id, idempotency_key="bkash-contact-rotation-002",
                provider="bkash", gateway_account_key="bkash-main",
                provider_order_reference="BKASH-ORDER-1002",
                amount=Decimal("50.0000"), currency="BDT", expires_at=bkash_expiry,
            )
            with connection.transaction():
                pending_bkash_reservation = reserve_bkash_checkout(
                    connection, tenant_id=tenant_id, intent_id=str(pending_bkash_intent["id"]),
                    actor_user_id=operator_id, credential_version=bkash_version,
                    customer_data_digest="d" * 64,
                    subscriber_contact_version=contact_version,
                )

            rotated_bkash_version = get_next_payment_gateway_credential_version(
                connection, tenant_id=tenant_id, provider="bkash", account_key="bkash-main",
            )
            rotated_bkash_encrypted = encrypt_gateway_credentials(
                {
                    "app_key": "bkash-test-app-key-rotated",
                    "app_secret": "bkash-test-app-secret-rotated",
                    "username": "bkash-test-user",
                    "password": "bkash-test-password",
                    "environment": "sandbox",
                },
                tenant_id=tenant_id, provider="bkash", account_key="bkash-main",
                credential_version=rotated_bkash_version,
                key_provider=_PaymentCredentialKeyProvider(),
            )
            with connection.transaction():
                create_or_rotate_payment_gateway_credentials(
                    connection, tenant_id=tenant_id, actor_user_id=operator_id,
                    provider="bkash", account_key="bkash-main",
                    credential_version=rotated_bkash_version, encrypted=rotated_bkash_encrypted,
                )
            with pytest.raises(ValueError, match="reservation is no longer active"), connection.transaction():
                complete_bkash_checkout(
                    connection, tenant_id=tenant_id,
                    session_id=str(pending_bkash_reservation["session_id"]),
                    provider_payment_id="TR0001VK1565072365493",
                    checkout_url="https://merchantdemo.sandbox.bka.sh/checkout?paymentId=TR0001VK1565072365493",
                )

            # A contact change during a second checkout's creation lease invalidates
            # the lease. A provider result can no longer be committed or returned.
            pending_contact_intent = create_payment_intent(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="sslcommerz-contact-rotation-002",
                provider="sslcommerz",
                gateway_account_key="sslcommerz-main",
                provider_order_reference="SSL-ORDER-1002",
                amount=Decimal("50.0000"),
                currency="BDT",
                expires_at=expiry,
            )
            with connection.transaction():
                reserve_sslcommerz_checkout(
                    connection,
                    tenant_id=tenant_id,
                    intent_id=str(pending_contact_intent["id"]),
                    actor_user_id=operator_id,
                    credential_version=sslcommerz_version,
                    customer_data_digest="e" * 64,
                    subscriber_contact_version=contact_version,
                )
            next_contact_version = get_next_subscriber_contact_version(
                connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
            )
            changed_contact = encrypt_subscriber_contact_profile(
                {"email": "rotated@example.com", "phone": "+8801700000002"},
                tenant_id=tenant_id, subscriber_id=subscriber_id,
                contact_version=next_contact_version, key_provider=contact_key_provider,
            )
            with connection.transaction():
                save_subscriber_contact_profile(
                    connection, tenant_id=tenant_id, subscriber_id=subscriber_id,
                    actor_user_id=operator_id, expected_version=next_contact_version,
                    encrypted=changed_contact,
                )
            invalidated_checkout = connection.execute(
                """
                SELECT status, lease_expires_at
                  FROM payment_gateway_checkout_sessions
                 WHERE tenant_id = %s AND payment_intent_id = %s
                """,
                (tenant_id, pending_contact_intent["id"]),
            ).fetchone()
            assert invalidated_checkout == ("unknown", None)

            invalidated_stripe_checkout = connection.execute(
                """
                SELECT status, lease_expires_at
                  FROM stripe_checkout_sessions
                 WHERE tenant_id = %s AND payment_intent_id = %s
                """,
                (tenant_id, pending_stripe_intent["id"]),
            ).fetchone()
            assert invalidated_stripe_checkout == ("unknown", None)

            invalidated_bkash_checkout = connection.execute(
                """
                SELECT status, lease_expires_at
                  FROM bkash_checkout_sessions
                 WHERE tenant_id = %s AND payment_intent_id = %s
                """,
                (tenant_id, pending_bkash_intent["id"]),
            ).fetchone()
            assert invalidated_bkash_checkout == ("unknown", None)


            intent = create_payment_intent(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="payment-intent-integration-001",
                provider="testgateway",
                gateway_account_key="integration-merchant",
                provider_order_reference="ORDER-1001",
                amount=Decimal("300.0000"),
                currency="BDT",
                expires_at=expiry,
            )
            assert intent["status"] == "pending"

            # A provider-validated risk-level-1 transaction is durable review evidence,
            # not a payment and not permission to post subscriber credit.
            risk_intent = create_payment_intent(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="payment-intent-risk-review-001",
                provider="testgateway",
                gateway_account_key="integration-merchant-two",
                provider_order_reference="ORDER-RISK-1002",
                amount=Decimal("75.0000"),
                currency="BDT",
                expires_at=expiry,
            )
            risk_review_id = str(uuid4())
            connection.execute(
                """
                INSERT INTO payment_gateway_risk_reviews (
                    id, tenant_id, provider, gateway_account_key,
                    payment_intent_id, provider_order_reference,
                    provider_validation_id, external_transaction_id,
                    amount, currency, provider_occurred_at, payload_digest, risk_level
                ) VALUES (%s, %s, 'testgateway', 'integration-merchant-two',
                          %s, 'ORDER-RISK-1002', 'VAL-RISK-1002', 'TXN-RISK-1002',
                          75.0000, 'BDT', %s, %s, 1)
                """,
                (
                    risk_review_id, tenant_id, risk_intent["id"],
                    datetime.now(UTC), "b" * 64,
                ),
            )
            risk_review = connection.execute(
                """
                SELECT status, risk_level, payment_intent_id
                  FROM payment_gateway_risk_reviews
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, risk_review_id),
            ).fetchone()
            assert risk_review == ("pending", 1, UUID(str(risk_intent["id"])))
            assert connection.execute(
                "SELECT count(*) FROM payments WHERE tenant_id = %s AND payment_intent_id = %s",
                (tenant_id, risk_intent["id"]),
            ).fetchone()[0] == 0

            second_operator_id = str(uuid4())
            connection.execute(
                "INSERT INTO operator_users (id, email, password_hash) VALUES (%s, %s, %s)",
                (
                    second_operator_id,
                    "risk-reviewer@example.test",
                    hash_subscriber_password("second-operator-test-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'viewer')
                """,
                (tenant_id, second_operator_id),
            )
            connection.execute(
                """
                UPDATE payment_gateway_risk_reviews
                   SET status = 'approval_pending',
                       review_requested_by = %s,
                       review_requested_at = now()
                 WHERE tenant_id = %s AND id = %s
                """,
                (operator_id, tenant_id, risk_review_id),
            )
            with pytest.raises(psycopg.errors.RaiseException, match="different operator"), connection.transaction():
                    connection.execute(
                        """
                        UPDATE payment_gateway_risk_reviews
                           SET status = 'cleared', reviewed_by = %s,
                               reviewed_at = now(), review_reason = 'Same operator attempt'
                         WHERE tenant_id = %s AND id = %s
                        """,
                        (operator_id, tenant_id, risk_review_id),
                    )
            connection.execute(
                """
                UPDATE payment_gateway_risk_reviews
                   SET status = 'cleared', reviewed_by = %s,
                       reviewed_at = now(), review_reason = 'Independent review passed'
                 WHERE tenant_id = %s AND id = %s
                """,
                (second_operator_id, tenant_id, risk_review_id),
            )
            assert connection.execute(
                "SELECT status FROM payment_gateway_risk_reviews WHERE tenant_id = %s AND id = %s",
                (tenant_id, risk_review_id),
            ).fetchone()[0] == "cleared"
            assert connection.execute(
                "SELECT count(*) FROM payments WHERE tenant_id = %s AND payment_intent_id = %s",
                (tenant_id, risk_intent["id"]),
            ).fetchone()[0] == 0

            with pytest.raises(psycopg.errors.RaiseException, match="immutable"), connection.transaction():
                    connection.execute(
                        """
                        UPDATE payment_gateway_risk_reviews
                           SET amount = 76.0000
                         WHERE tenant_id = %s AND id = %s
                        """,
                        (tenant_id, risk_review_id),
                    )

            with pytest.raises(ValueError, match="order reference has already"):
                create_payment_intent(
                    connection,
                    tenant_id=tenant_id,
                    subscriber_id=subscriber_id,
                    created_by=operator_id,
                    idempotency_key="payment-intent-integration-duplicate",
                    provider="testgateway",
                    gateway_account_key="integration-merchant",
                    provider_order_reference="ORDER-1001",
                    amount=Decimal("300.0000"),
                    currency="BDT",
                    expires_at=expiry,
                )
            event_time = datetime.now(UTC)
            event = VerifiedGatewayEvent(
                event_id="event-1001",
                order_reference="ORDER-1001",
                external_transaction_id="GW-TXN-1001",
                status="confirmed",
                amount=Decimal("300.0000"),
                currency="BDT",
                occurred_at=event_time,
                payload_digest="a" * 64,
            )
            wrong_account_event = process_verified_gateway_event(
                connection, tenant_id=tenant_id, provider="testgateway",
                gateway_account_key="integration-merchant-two",
                event=VerifiedGatewayEvent(
                    event_id="event-1001-wrong-account",
                    order_reference="ORDER-1001",
                    external_transaction_id="GW-TXN-1001",
                    status="confirmed",
                    amount=Decimal("300.0000"),
                    currency="BDT",
                    occurred_at=event_time,
                    payload_digest="e" * 64,
                ),
            )
            assert wrong_account_event["outcome"] == "rejected"
            result = process_verified_gateway_event(
                connection, tenant_id=tenant_id, provider="testgateway",
                gateway_account_key="integration-merchant", event=event
            )
            assert result["outcome"] == "confirmed"
            assert result["payment"]["payment_number"] == (
                f"PAY-{event_time.astimezone(ZoneInfo('Asia/Dhaka')).year}-000002"
            )
            duplicate = process_verified_gateway_event(
                connection, tenant_id=tenant_id, provider="testgateway",
                gateway_account_key="integration-merchant", event=event
            )
            assert duplicate["duplicate"] is True
            assert str(duplicate["payment"]["id"]) == str(result["payment"]["id"])
            with pytest.raises(ValueError, match="different payload"):
                process_verified_gateway_event(
                    connection,
                    tenant_id=tenant_id,
                    provider="testgateway",
                    gateway_account_key="integration-merchant",
                    event=VerifiedGatewayEvent(
                        event_id="event-1001",
                        order_reference="ORDER-1001",
                        external_transaction_id="GW-TXN-1001",
                        status="confirmed",
                        amount=Decimal("300.0000"),
                        currency="BDT",
                        occurred_at=event_time,
                        payload_digest="f" * 64,
                    ),
                )

            second_event = VerifiedGatewayEvent(
                event_id="event-1001-retry",
                order_reference="ORDER-1001",
                external_transaction_id="GW-TXN-1001",
                status="confirmed",
                amount=Decimal("300.0000"),
                currency="BDT",
                occurred_at=event_time,
                payload_digest="b" * 64,
            )
            retry_result = process_verified_gateway_event(
                connection, tenant_id=tenant_id, provider="testgateway",
                gateway_account_key="integration-merchant", event=second_event
            )
            assert retry_result["outcome"] == "confirmed"
            assert retry_result["duplicate"] is True
            assert result["payment"]["gateway_account_key"] == "integration-merchant"

            create_payment_intent(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="payment-intent-second-account",
                provider="testgateway",
                gateway_account_key="integration-merchant-two",
                provider_order_reference="ORDER-1001",
                amount=Decimal("75.0000"),
                currency="BDT",
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
            second_account_event = VerifiedGatewayEvent(
                event_id="event-1001",
                order_reference="ORDER-1001",
                external_transaction_id="GW-TXN-1001",
                status="confirmed",
                amount=Decimal("75.0000"),
                currency="BDT",
                occurred_at=datetime.now(UTC),
                payload_digest="7" * 64,
            )
            second_account_result = process_verified_gateway_event(
                connection, tenant_id=tenant_id, provider="testgateway",
                gateway_account_key="integration-merchant-two",
                event=second_account_event,
            )
            assert second_account_result["outcome"] == "confirmed"
            assert second_account_result["payment"]["payment_number"] == (
                f"PAY-{event_time.astimezone(ZoneInfo('Asia/Dhaka')).year}-000003"
            )
            assert second_account_result["payment"]["gateway_account_key"] == "integration-merchant-two"

            confirmed_intent = get_payment_intent(
                connection, tenant_id=tenant_id, intent_id=str(intent["id"])
            )
            assert confirmed_intent["status"] == "confirmed"
            assert str(confirmed_intent["payment_id"]) == str(result["payment"]["id"])

            wrong_intent = create_payment_intent(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="payment-intent-integration-002",
                provider="testgateway",
                gateway_account_key="integration-merchant",
                provider_order_reference="ORDER-1002",
                amount=Decimal("100.0000"),
                currency="BDT",
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
            rejected = process_verified_gateway_event(
                connection,
                tenant_id=tenant_id,
                provider="testgateway",
                gateway_account_key="integration-merchant",
                event=VerifiedGatewayEvent(
                    event_id="event-1002",
                    order_reference="ORDER-1002",
                    external_transaction_id="GW-TXN-1002",
                    status="confirmed",
                    amount=Decimal("101.0000"),
                    currency="BDT",
                    occurred_at=datetime.now(UTC),
                    payload_digest="c" * 64,
                ),
            )
            assert rejected["outcome"] == "rejected"
            assert get_payment_intent(
                connection, tenant_id=tenant_id, intent_id=str(wrong_intent["id"])
            )["status"] == "pending"

            failed_intent = create_payment_intent(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="payment-intent-integration-003",
                provider="testgateway",
                gateway_account_key="integration-merchant",
                provider_order_reference="ORDER-1003",
                amount=Decimal("50.0000"),
                currency="BDT",
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
            failed_result = process_verified_gateway_event(
                connection,
                tenant_id=tenant_id,
                provider="testgateway",
                gateway_account_key="integration-merchant",
                event=VerifiedGatewayEvent(
                    event_id="event-1003",
                    order_reference="ORDER-1003",
                    external_transaction_id="GW-TXN-1003",
                    status="failed",
                    amount=Decimal("50.0000"),
                    currency="BDT",
                    occurred_at=datetime.now(UTC),
                    payload_digest="d" * 64,
                ),
            )
            assert failed_result["outcome"] == "failed"
            assert get_payment_intent(
                connection, tenant_id=tenant_id, intent_id=str(failed_intent["id"])
            )["status"] == "failed"

            payments = list_payments(connection, tenant_id=tenant_id, limit=10, offset=0)
            assert payments["total"] == 3
            assert len(payments["items"]) == 3
            with connection.transaction():
                assert disable_payment_gateway_account(
                    connection, tenant_id=tenant_id, actor_user_id=operator_id,
                    provider="testgateway", account_key="integration-merchant",
                )
            assert resolve_active_payment_gateway_credential(
                connection, provider="testgateway", account_key="integration-merchant",
            ) is None
            with connection.transaction():
                reenable_version = get_next_payment_gateway_credential_version(
                    connection, tenant_id=tenant_id, provider="testgateway",
                    account_key="integration-merchant",
                )
            reenabled_credentials = encrypt_gateway_credentials(
                {"merchant_id": "integration-merchant", "secret_key": "reenabled-secret"},
                tenant_id=tenant_id, provider="testgateway",
                account_key="integration-merchant", credential_version=reenable_version,
                key_provider=gateway_key_provider,
            )
            with connection.transaction():
                reenabled_account = create_or_rotate_payment_gateway_credentials(
                    connection, tenant_id=tenant_id, actor_user_id=operator_id,
                    provider="testgateway", account_key="integration-merchant",
                    credential_version=reenable_version, encrypted=reenabled_credentials,
                )
            assert reenabled_account["credential_version"] == 2

        with pytest.raises(LookupError, match="not found"):
            get_payment(connection, tenant_id=str(uuid4()), payment_id=str(manual["id"]))

        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE payments SET amount = 1 WHERE tenant_id = %s AND id = %s",
                (tenant_id, manual["id"]),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "DELETE FROM payments WHERE tenant_id = %s AND id = %s",
                (tenant_id, manual["id"]),
            )
        event_row = connection.execute(
            """
            SELECT id FROM payment_gateway_events
             WHERE tenant_id = %s AND provider_event_id = 'event-1001'
            """,
            (tenant_id,),
        ).fetchone()
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE payment_gateway_events SET outcome = 'rejected' WHERE tenant_id = %s AND id = %s",
                (tenant_id, event_row[0]),
            )
        # Finish the preceding manual-payment assertions before exercising the
        # separate SSLCommerz IPN route and its own committed payment lifecycle.
        connection.commit()
        # Exercise the actual SSLCommerz IPN route against PostgreSQL. Provider
        # validation is represented by a deterministic sandbox response fixture.
        class _FakeSSLCommerzClient:
            def __init__(self):
                self.validation = None
                self.notifications = []

            def validate_notification(self, *, notification):
                self.notifications.append(notification)
                return self.validation

        provider_client = _FakeSSLCommerzClient()

        def _ipn_database_dependency():
            yield connection

        ipn_app = FastAPI()
        ipn_app.include_router(
            create_sslcommerz_webhook_router(
                database_dependency=_ipn_database_dependency,
                credential_key_provider_factory=lambda: gateway_key_provider,
                client_factory=lambda _credentials: provider_client,
            )
        )
        ipn_client = TestClient(ipn_app, client=("127.0.0.1", 50001))

        def _sslcommerz_validation(
            *, validation_id, order_reference, transaction_id,
            amount, risk_level,
        ):
            return SSLCommerzValidation(
                validation_id=validation_id,
                transaction_id=order_reference,
                bank_transaction_id=transaction_id,
                status="VALID",
                amount=Decimal(amount),
                currency="BDT",
                risk_level=risk_level,
                transaction_at=(datetime.now(UTC) + timedelta(seconds=10)).astimezone(
                    ZoneInfo("Asia/Dhaka")
                ).strftime("%Y-%m-%d %H:%M:%S"),
            )

        provider_client.validation = _sslcommerz_validation(
            validation_id="VAL-SSL-1001",
            order_reference="SSL-ORDER-1001",
            transaction_id="BANK-SSL-1001",
            amount="125.00",
            risk_level=0,
        )
        risk_zero_form = (
            "status=VALID&tran_id=SSL-ORDER-1001&val_id=VAL-SSL-1001"
        )
        risk_zero_response = ipn_client.post(
            "/webhooks/payments/sslcommerz/sslcommerz-main",
            content=risk_zero_form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert risk_zero_response.status_code == 200, risk_zero_response.text
        assert risk_zero_response.json()["outcome"] == "confirmed"
        assert risk_zero_response.json()["duplicate"] is False
        duplicate_zero_response = ipn_client.post(
            "/webhooks/payments/sslcommerz/sslcommerz-main",
            content=risk_zero_form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert duplicate_zero_response.status_code == 200
        assert duplicate_zero_response.json()["duplicate"] is True
        with connection.transaction():
            risk_zero_payment_count = connection.execute(
                """
                SELECT count(*)
                  FROM payments
                 WHERE tenant_id = %s AND provider = 'sslcommerz'
                   AND external_transaction_id = 'BANK-SSL-1001'
                """,
                (tenant_id,),
            ).fetchone()[0]
        assert risk_zero_payment_count == 1

        # Exercise signed Stripe webhook intake against PostgreSQL and prove
        # distinct provider event IDs for the same transaction still post once.
        import hmac
        import json

        from isp_radius.api.stripe import create_stripe_router

        class _FakeStripeCheckoutClient:
            def __init__(self):
                self.verified_event = None

            def reconcile_checkout_event(self, **kwargs):
                assert kwargs["intent"].intent_id == str(stripe_intent["id"])
                assert kwargs["intent"].tenant_id == tenant_id
                return self.verified_event

        stripe_provider_client = _FakeStripeCheckoutClient()
        stripe_app = FastAPI()
        stripe_app.include_router(
            create_stripe_router(
                database_dependency=_ipn_database_dependency,
                credential_key_provider_factory=lambda: gateway_key_provider,
                client_factory=lambda _credentials: stripe_provider_client,
            )
        )
        stripe_client = TestClient(stripe_app, client=("127.0.0.1", 50002))
        stripe_webhook_secret = "whsec_" + "s" * 24
        stripe_event_time = datetime.now(UTC)

        def _post_stripe_event(
            event_id, *, external_transaction_id="pi_stripe_1001",
            amount=Decimal("125.5000"), currency="BDT",
            order_reference="STRIPE-ORDER-1001", tenant_override=None,
        ):
            occurred_at = stripe_event_time
            event_body = {
                "id": event_id,
                "type": "checkout.session.completed",
                "created": int(occurred_at.timestamp()),
                "data": {"object": {
                    "id": "cs_test_1234567890",
                    "metadata": {
                        "intent_id": str(stripe_intent["id"]),
                        "tenant_id": str(tenant_override or tenant_id),
                    },
                }},
            }
            raw_body = json.dumps(
                event_body, separators=(",", ":"), sort_keys=True,
            ).encode("utf-8")
            signature_timestamp = int(datetime.now(UTC).timestamp())
            signed_payload = str(signature_timestamp).encode() + b"." + raw_body
            signature = hmac.new(
                stripe_webhook_secret.encode(), signed_payload, hashlib.sha256,
            ).hexdigest()
            stripe_provider_client.verified_event = VerifiedGatewayEvent(
                event_id=event_id,
                order_reference=order_reference,
                external_transaction_id=external_transaction_id,
                status="confirmed",
                amount=amount,
                currency=currency,
                occurred_at=occurred_at,
                payload_digest=hashlib.sha256(raw_body).hexdigest(),
            )
            return stripe_client.post(
                "/webhooks/payments/stripe/stripe-main",
                content=raw_body,
                headers={
                    "Content-Type": "application/json",
                    "Stripe-Signature": f"t={signature_timestamp},v1={signature}",
                },
            )

        stripe_first = _post_stripe_event("evt_stripe1001")
        assert stripe_first.status_code == 200, stripe_first.text
        assert stripe_first.json()["outcome"] == "confirmed"
        assert stripe_first.json()["duplicate"] is False
        stripe_replay = _post_stripe_event("evt_stripe1001")
        assert stripe_replay.status_code == 200
        assert stripe_replay.json()["duplicate"] is True
        stripe_second_event_same_transaction = _post_stripe_event("evt_stripe1002")
        assert stripe_second_event_same_transaction.status_code == 200
        assert stripe_second_event_same_transaction.json()["duplicate"] is True
        with connection.transaction():
            stripe_payment_count = connection.execute(
                """
                SELECT count(*)
                  FROM payments
                 WHERE tenant_id = %s AND provider = 'stripe'
                   AND payment_intent_id = %s
                   AND external_transaction_id = 'pi_stripe_1001'
                """,
                (tenant_id, stripe_intent["id"]),
            ).fetchone()[0]
        assert stripe_payment_count == 1

        # Provider-object reconciliation is not enough by itself: the canonical
        # event must also match the immutable intent facts at the ledger boundary.
        stripe_wrong_amount = _post_stripe_event(
            "evt_stripebadamount", amount=Decimal("125.4900"),
        )
        assert stripe_wrong_amount.status_code == 409
        assert stripe_wrong_amount.json()["outcome"] == "rejected"
        stripe_wrong_currency = _post_stripe_event(
            "evt_stripebadcurrency", currency="USD",
        )
        assert stripe_wrong_currency.status_code == 409
        assert stripe_wrong_currency.json()["outcome"] == "rejected"
        stripe_wrong_order = _post_stripe_event(
            "evt_stripebadorder", order_reference="STRIPE-ORDER-OTHER",
        )
        assert stripe_wrong_order.status_code == 409
        assert stripe_wrong_order.json()["outcome"] == "rejected"
        stripe_wrong_tenant = _post_stripe_event(
            "evt_stripebadtenant", tenant_override=str(uuid4()),
        )
        assert stripe_wrong_tenant.status_code == 409
        assert "tenant binding mismatch" in stripe_wrong_tenant.json()["detail"]
        with connection.transaction():
            stripe_payment_count_after_rejections = connection.execute(
                """
                SELECT count(*)
                  FROM payments
                 WHERE tenant_id = %s AND provider = 'stripe'
                   AND payment_intent_id = %s
                   AND external_transaction_id = 'pi_stripe_1001'
                """,
                (tenant_id, stripe_intent["id"]),
            ).fetchone()[0]
        assert stripe_payment_count_after_rejections == 1

        with connection.transaction():
            risk_one_intent = create_payment_intent(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="sslcommerz-risk-review-integration-001",
                provider="sslcommerz",
                gateway_account_key="sslcommerz-main",
                provider_order_reference="SSL-ORDER-RISK-1001",
                amount=Decimal("75.0000"),
                currency="BDT",
                expires_at=expiry,
            )
        provider_client.validation = _sslcommerz_validation(
            validation_id="VAL-SSL-RISK-1001",
            order_reference="SSL-ORDER-RISK-1001",
            transaction_id="BANK-SSL-RISK-1001",
            amount="75.00",
            risk_level=1,
        )
        risk_one_form = (
            "status=VALID&tran_id=SSL-ORDER-RISK-1001&val_id=VAL-SSL-RISK-1001"
        )
        risk_one_response = ipn_client.post(
            "/webhooks/payments/sslcommerz/sslcommerz-main",
            content=risk_one_form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert risk_one_response.status_code == 202, risk_one_response.text
        assert risk_one_response.json()["outcome"] == "risk_review_required"
        review_id = risk_one_response.json()["risk_review_id"]
        with connection.transaction():
            pending_risk_intent = connection.execute(
                """
                SELECT status FROM payment_intents
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, risk_one_intent["id"]),
            ).fetchone()
        assert pending_risk_intent == ("pending",)
        with connection.transaction():
            risk_one_payment_count = connection.execute(
                """
                SELECT count(*) FROM payments
                 WHERE tenant_id = %s AND external_transaction_id = 'BANK-SSL-RISK-1001'
                """,
                (tenant_id,),
            ).fetchone()[0]
        assert risk_one_payment_count == 0

        monkeypatch.setattr(
            "isp_radius.api.payment_gateway_accounts._require_recent_mfa",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            "isp_radius.api.payment_gateway_accounts._enqueue_risk_review_notifications",
            lambda *_args, **_kwargs: None,
        )

        def _risk_review_client(actor_id, role):
            principal = OperatorPrincipal(
                user_id=actor_id,
                email=f"{actor_id[:8]}@example.test",
                tenant_id=tenant_id,
                role=role,
                session_id=str(uuid4()),
                csrf_token_hash="f" * 64,
            )

            def _operator_database_dependency():
                yield connection

            app = FastAPI()
            app.include_router(
                create_payment_gateway_account_router(
                    database_dependency=_operator_database_dependency,
                    require_permission=lambda _permission: (lambda: principal),
                    csrf_guard=lambda *_args, **_kwargs: None,
                    origin_guard=lambda *_args, **_kwargs: None,
                    key_provider_factory=lambda: gateway_key_provider,
                )
            )
            return TestClient(app, client=("127.0.0.1", 50000))

        request_client = _risk_review_client(operator_id, "billing")
        reviewer_client = _risk_review_client(reviewer_id, "billing")
        releaser_client = _risk_review_client(releaser_id, "owner")
        risk_headers = {
            "Origin": "https://operator.example.test",
            "X-CSRF-Token": "integration-csrf",
        }
        request_review_response = request_client.post(
            f"/operator/payment-gateway-risk-reviews/{review_id}/request",
            headers=risk_headers,
        )
        assert request_review_response.status_code == 200
        assert request_review_response.json()["status"] == "approval_pending"
        decision_response = reviewer_client.post(
            f"/operator/payment-gateway-risk-reviews/{review_id}/decision",
            json={"decision": "cleared", "reason": "Sandbox validation evidence matched"},
            headers=risk_headers,
        )
        assert decision_response.status_code == 200
        assert decision_response.json()["status"] == "cleared"
        assert decision_response.json()["ledger_posted"] is False
        review_before_release = connection.execute(
            """
            SELECT status, released_at, released_payment_id
              FROM payment_gateway_risk_reviews
             WHERE tenant_id = %s AND id = %s
            """,
            (tenant_id, review_id),
        ).fetchone()
        assert review_before_release == ("cleared", None, None)

        release_response = releaser_client.post(
            f"/operator/payment-gateway-risk-reviews/{review_id}/release",
            headers=risk_headers,
        )
        assert release_response.status_code == 200
        assert release_response.json()["status"] == "released"
        assert release_response.json()["duplicate"] is False
        duplicate_release_response = releaser_client.post(
            f"/operator/payment-gateway-risk-reviews/{review_id}/release",
            headers=risk_headers,
        )
        assert duplicate_release_response.status_code == 200
        assert duplicate_release_response.json()["duplicate"] is True

        with connection.transaction():
            risk_one_payment_count = connection.execute(
                """
                SELECT count(*)
                  FROM payments
                 WHERE tenant_id = %s AND provider = 'sslcommerz'
                   AND external_transaction_id = 'BANK-SSL-RISK-1001'
                """,
                (tenant_id,),
            ).fetchone()[0]
            released_risk_intent = connection.execute(
                """
                SELECT status FROM payment_intents
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, risk_one_intent["id"]),
            ).fetchone()
        assert risk_one_payment_count == 1
        assert released_risk_intent == ("confirmed",)

        duplicate_risk_ipn = ipn_client.post(
            "/webhooks/payments/sslcommerz/sslcommerz-main",
            content=risk_one_form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert duplicate_risk_ipn.status_code == 200
        assert duplicate_risk_ipn.json()["outcome"] == "confirmed"
        assert duplicate_risk_ipn.json()["duplicate"] is True
        with connection.transaction():
            final_risk_payment_count = connection.execute(
                """
                SELECT count(*) FROM payments
                 WHERE tenant_id = %s AND provider = 'sslcommerz'
                   AND external_transaction_id = 'BANK-SSL-RISK-1001'
                """,
                (tenant_id,),
            ).fetchone()[0]
        assert final_risk_payment_count == 1

    finally:
        connection.close()


def test_payment_allocation_partial_reversal_and_concurrent_overallocation():
    from concurrent.futures import ThreadPoolExecutor
    from decimal import Decimal
    from threading import Barrier

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.billing.allocations import (
        create_payment_allocation,
        get_invoice_outstanding_balance,
        get_payment_allocation,
        get_payment_credit_balance,
        list_payment_allocations,
        reverse_payment_allocation,
    )
    from isp_radius.billing.invoices import (
        InvoiceLineInput,
        create_invoice_draft,
        issue_invoice,
        void_invoice,
    )
    from isp_radius.billing.payments import record_manual_payment

    connection = psycopg.connect(DATABASE_URL)
    tenant_id, operator_id = str(uuid4()), str(uuid4())
    plan_id, subscriber_id = str(uuid4()), str(uuid4())
    cash_id, credit_id, receivable_id, revenue_id = (
        str(uuid4()), str(uuid4()), str(uuid4()), str(uuid4())
    )
    payment_id = None
    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'Allocation Integration Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"allocation-{tenant_id[:8]}"),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (
                    operator_id, f"allocation-{operator_id[:8]}@example.test",
                    hash_subscriber_password("allocation-integration-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )
            connection.execute(
                """
                INSERT INTO service_plans (
                    id, tenant_id, code, name, price, currency,
                    billing_period_days, download_bps, upload_bps
                ) VALUES (%s, %s, 'ALLOC-BASIC', 'Allocation Basic', 100, 'BDT',
                          30, 50000000, 10000000)
                """,
                (plan_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO subscribers (
                    id, tenant_id, username, full_name, status, service_plan_id
                ) VALUES (%s, %s, 'allocation-user', 'Allocation Customer', 'active', %s)
                """,
                (subscriber_id, tenant_id, plan_id),
            )
            connection.execute(
                """
                INSERT INTO chart_of_accounts (
                    id, tenant_id, code, name, account_type, currency
                ) VALUES
                    (%s, %s, '1000-CASH', 'Bank Clearing', 'asset', 'BDT'),
                    (%s, %s, '2100-ADV', 'Customer Advances', 'liability', 'BDT'),
                    (%s, %s, '1100-AR', 'Accounts Receivable', 'asset', 'BDT'),
                    (%s, %s, '4000-REV', 'Service Revenue', 'revenue', 'BDT')
                """,
                (
                    cash_id, tenant_id, credit_id, tenant_id,
                    receivable_id, tenant_id, revenue_id, tenant_id,
                ),
            )
            connection.execute(
                """
                INSERT INTO payment_posting_profiles (
                    tenant_id, currency, channel,
                    settlement_account_id, customer_credit_account_id
                ) VALUES (%s, 'BDT', 'bank_transfer', %s, %s)
                """,
                (tenant_id, cash_id, credit_id),
            )
            connection.execute(
                """
                INSERT INTO invoice_posting_profiles (
                    tenant_id, currency, receivable_account_id, service_revenue_account_id
                ) VALUES (%s, 'BDT', %s, %s)
                """,
                (tenant_id, receivable_id, revenue_id),
            )
            payment = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="allocation-payment-integration-001",
                amount=Decimal("150.0000"),
                currency="BDT",
                channel="bank_transfer",
                reference="ALLOC-BANK-REF-001",
                reason="Verified transfer for invoice allocation",
                received_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            payment_id = str(payment["id"])

            def make_invoice(key: str):
                draft = create_invoice_draft(
                    connection,
                    tenant_id=tenant_id,
                    subscriber_id=subscriber_id,
                    created_by=operator_id,
                    idempotency_key=key,
                    due_date=date(2026, 12, 20),
                    lines=(
                        InvoiceLineInput(
                            description="Monthly broadband",
                            quantity=Decimal("1.0000"),
                            unit_price=Decimal(0),
                            service_plan_id=plan_id,
                        ),
                    ),
                )
                issued = issue_invoice(
                    connection,
                    tenant_id=tenant_id,
                    invoice_id=str(draft["id"]),
                    issue_date=date(2026, 12, 5),
                )
                return str(issued["id"])

            first_invoice_id = make_invoice("allocation-invoice-001")
            second_invoice_id = make_invoice("allocation-invoice-002")
            third_invoice_id = make_invoice("allocation-invoice-003")

            first_allocation = create_payment_allocation(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                invoice_id=first_invoice_id,
                created_by=operator_id,
                idempotency_key="allocation-first-001",
                amount=Decimal("60.0000"),
                reason="Allocate first partial payment",
            )
            replay = create_payment_allocation(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                invoice_id=first_invoice_id,
                created_by=operator_id,
                idempotency_key="allocation-first-001",
                amount=Decimal("60.0000"),
                reason="Allocate first partial payment",
            )
            assert str(replay["id"]) == str(first_allocation["id"])
            with pytest.raises(ValueError, match="settlement or adjustment history"):
                void_invoice(
                    connection,
                    tenant_id=tenant_id,
                    invoice_id=first_invoice_id,
                    voided_by=operator_id,
                    idempotency_key="allocation-invoice-void-001",
                    reason="Attempt to void after payment allocation",
                )
            with pytest.raises(ValueError, match="different allocation"):
                create_payment_allocation(
                    connection,
                    tenant_id=tenant_id,
                    payment_id=payment_id,
                    invoice_id=first_invoice_id,
                    created_by=operator_id,
                    idempotency_key="allocation-first-001",
                    amount=Decimal("50.0000"),
                    reason="Changed allocation request",
                )
            second_allocation = create_payment_allocation(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                invoice_id=first_invoice_id,
                created_by=operator_id,
                idempotency_key="allocation-second-001",
                amount=Decimal("30.0000"),
                reason="Allocate second partial payment",
            )
            assert second_allocation["amount"] == Decimal("30.0000")
            with pytest.raises(ValueError, match="invoice outstanding"):
                create_payment_allocation(
                    connection,
                    tenant_id=tenant_id,
                    payment_id=payment_id,
                    invoice_id=first_invoice_id,
                    created_by=operator_id,
                    idempotency_key="allocation-over-invoice-001",
                    amount=Decimal("20.0000"),
                    reason="Attempt over invoice allocation",
                )

            reversal = reverse_payment_allocation(
                connection,
                tenant_id=tenant_id,
                allocation_id=str(first_allocation["id"]),
                created_by=operator_id,
                idempotency_key="allocation-reversal-001",
                amount=Decimal("20.0000"),
                reason="Correct partial allocation",
            )
            reversal_replay = reverse_payment_allocation(
                connection,
                tenant_id=tenant_id,
                allocation_id=str(first_allocation["id"]),
                created_by=operator_id,
                idempotency_key="allocation-reversal-001",
                amount=Decimal("20.0000"),
                reason="Correct partial allocation",
            )
            assert str(reversal_replay["id"]) == str(reversal["id"])
            allocation_detail = get_payment_allocation(
                connection, tenant_id=tenant_id, allocation_id=str(first_allocation["id"])
            )
            assert allocation_detail["reversed_amount"] == Decimal("20.0000")
            assert allocation_detail["remaining_amount"] == Decimal("40.0000")

            payment_balance = get_payment_credit_balance(
                connection, tenant_id=tenant_id, payment_id=payment_id
            )
            invoice_balance = get_invoice_outstanding_balance(
                connection, tenant_id=tenant_id, invoice_id=first_invoice_id
            )
            assert payment_balance["available_credit"] == Decimal("80.0000")
            assert invoice_balance["outstanding_amount"] == Decimal("30.0000")
            with pytest.raises(ValueError, match="remaining allocated amount"):
                reverse_payment_allocation(
                    connection,
                    tenant_id=tenant_id,
                    allocation_id=str(first_allocation["id"]),
                    created_by=operator_id,
                    idempotency_key="allocation-reversal-over-001",
                    amount=Decimal("41.0000"),
                    reason="Attempt excessive reversal",
                )
            allocations = list_payment_allocations(
                connection, tenant_id=tenant_id, payment_id=payment_id, limit=10, offset=0
            )
            assert allocations["total"] == 2
            assert len(allocations["items"]) == 2

        barrier = Barrier(2)

        def concurrent_allocate(target_invoice: str, key: str):
            worker_connection = psycopg.connect(DATABASE_URL)
            try:
                barrier.wait(timeout=10)
                with worker_connection.transaction():
                    return create_payment_allocation(
                        worker_connection,
                        tenant_id=tenant_id,
                        payment_id=payment_id,
                        invoice_id=target_invoice,
                        created_by=operator_id,
                        idempotency_key=key,
                        amount=Decimal("50.0000"),
                        reason="Concurrent allocation race",
                    )
            except ValueError:
                return None
            finally:
                worker_connection.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(
                    concurrent_allocate, second_invoice_id, "allocation-race-001"
                ),
                executor.submit(
                    concurrent_allocate, third_invoice_id, "allocation-race-002"
                ),
            ]
            results = [future.result(timeout=30) for future in futures]
        assert sum(result is not None for result in results) == 1

        final_balance = get_payment_credit_balance(
            connection, tenant_id=tenant_id, payment_id=payment_id
        )
        assert final_balance["available_credit"] == Decimal("30.0000")
        final_first_invoice = get_invoice_outstanding_balance(
            connection, tenant_id=tenant_id, invoice_id=first_invoice_id
        )
        assert final_first_invoice["outstanding_amount"] == Decimal("30.0000")

        with pytest.raises(LookupError, match="not found"):
            get_payment_credit_balance(
                connection, tenant_id=str(uuid4()), payment_id=payment_id
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                """
                UPDATE payment_allocations SET amount = 1
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, first_allocation["id"]),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                """
                DELETE FROM payment_allocation_reversals
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, reversal["id"]),
            )
    finally:
        connection.close()



def test_manual_refund_uses_only_unallocated_credit_and_is_concurrency_safe():
    from concurrent.futures import ThreadPoolExecutor
    from decimal import Decimal
    from threading import Barrier

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.billing.allocations import (
        create_payment_allocation,
        get_payment_credit_balance,
    )
    from isp_radius.billing.invoices import (
        InvoiceLineInput,
        create_invoice_draft,
        issue_invoice,
    )
    from isp_radius.billing.payments import record_manual_payment
    from isp_radius.billing.refund_approvals import (
        create_refund_approval_request,
        decide_refund_approval_request,
    )
    from isp_radius.billing.refunds import (
        list_payment_refunds,
        record_manual_refund,
    )

    connection = psycopg.connect(DATABASE_URL)
    tenant_id, operator_id, approver_id = str(uuid4()), str(uuid4()), str(uuid4())
    plan_id, subscriber_id = str(uuid4()), str(uuid4())
    cash_id, credit_id, receivable_id, revenue_id = (
        str(uuid4()), str(uuid4()), str(uuid4()), str(uuid4())
    )

    def approved_record(db, **kwargs):
        approval = create_refund_approval_request(
            db, tenant_id=kwargs["tenant_id"], payment_id=kwargs["payment_id"],
            requester_user_id=kwargs["created_by"],
            idempotency_key="approval-" + kwargs["idempotency_key"],
            amount=kwargs["amount"], refund_channel=kwargs["refund_channel"],
            external_reference=kwargs["external_reference"], reason=kwargs["reason"],
            refunded_at=kwargs["refunded_at"],
        )
        if approval["status"] == "pending":
            approval = decide_refund_approval_request(
                db, tenant_id=kwargs["tenant_id"], request_id=str(approval["id"]),
                approver_user_id=approver_id, approve=True,
                decision_reason="Independent finance approval",
            )
        return record_manual_refund(
            db, **kwargs, approval_request_id=str(approval["id"])
        )

    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'Refund Integration Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"refund-{tenant_id[:8]}"),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (
                    operator_id, f"refund-{operator_id[:8]}@example.test",
                    hash_subscriber_password("refund-integration-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )
            connection.execute(
                """INSERT INTO operator_users (id,email,password_hash)
                   VALUES (%s,%s,%s)""",
                (approver_id, f"refund-approver-{approver_id[:8]}@example.test",
                 hash_subscriber_password("refund-approver-password")),
            )
            connection.execute(
                """INSERT INTO operator_tenant_memberships (tenant_id,user_id,role)
                   VALUES (%s,%s,'admin')""", (tenant_id,approver_id),
            )
            connection.execute(
                """
                INSERT INTO service_plans (
                    id, tenant_id, code, name, price, currency,
                    billing_period_days, download_bps, upload_bps
                ) VALUES (%s, %s, 'REFUND-BASIC', 'Refund Basic', 60, 'BDT',
                          30, 50000000, 10000000)
                """,
                (plan_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO subscribers (
                    id, tenant_id, username, full_name, status, service_plan_id
                ) VALUES (%s, %s, 'refund-user', 'Refund Customer', 'active', %s)
                """,
                (subscriber_id, tenant_id, plan_id),
            )
            connection.execute(
                """
                INSERT INTO chart_of_accounts (
                    id, tenant_id, code, name, account_type, currency
                ) VALUES
                    (%s, %s, '1000-CASH', 'Bank Clearing', 'asset', 'BDT'),
                    (%s, %s, '2100-ADV', 'Customer Advances', 'liability', 'BDT'),
                    (%s, %s, '1100-AR', 'Accounts Receivable', 'asset', 'BDT'),
                    (%s, %s, '4000-REV', 'Service Revenue', 'revenue', 'BDT')
                """,
                (
                    cash_id, tenant_id, credit_id, tenant_id,
                    receivable_id, tenant_id, revenue_id, tenant_id,
                ),
            )
            connection.execute(
                """
                INSERT INTO payment_posting_profiles (
                    tenant_id, currency, channel,
                    settlement_account_id, customer_credit_account_id
                ) VALUES (%s, 'BDT', 'bank_transfer', %s, %s)
                """,
                (tenant_id, cash_id, credit_id),
            )
            connection.execute(
                """
                INSERT INTO invoice_posting_profiles (
                    tenant_id, currency, receivable_account_id, service_revenue_account_id
                ) VALUES (%s, 'BDT', %s, %s)
                """,
                (tenant_id, receivable_id, revenue_id),
            )

            payment = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="refund-payment-allocated-001",
                amount=Decimal("100.0000"),
                currency="BDT",
                channel="bank_transfer",
                reference="REFUND-BANK-ALLOC-001",
                reason="Customer bank transfer",
                received_at=datetime.now(UTC) - timedelta(minutes=2),
            )
            payment_id = str(payment["id"])
            draft = create_invoice_draft(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="refund-invoice-allocated-001",
                due_date=date(2026, 12, 20),
                lines=(
                    InvoiceLineInput(
                        description="Monthly broadband",
                        quantity=Decimal("1.0000"),
                        unit_price=Decimal("60.0000"),
                        service_plan_id=plan_id,
                    ),
                ),
            )
            invoice = issue_invoice(
                connection,
                tenant_id=tenant_id,
                invoice_id=str(draft["id"]),
                issue_date=date(2026, 12, 5),
            )
            create_payment_allocation(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                invoice_id=str(invoice["id"]),
                created_by=operator_id,
                idempotency_key="refund-allocation-001",
                amount=Decimal("60.0000"),
                reason="Apply payment to issued invoice",
            )

            rejected_request = create_refund_approval_request(
                connection, tenant_id=tenant_id, payment_id=payment_id,
                requester_user_id=operator_id, idempotency_key="refund-rejected-approval-001",
                amount=Decimal("5.0000"), refund_channel="bank_transfer",
                external_reference="BANK-REFUND-REJECTED-001",
                reason="Customer requested a refund",
                refunded_at=datetime.now(UTC),
            )
            with pytest.raises(ValueError, match="cannot approve"):
                decide_refund_approval_request(
                    connection, tenant_id=tenant_id,
                    request_id=str(rejected_request["id"]),
                    approver_user_id=operator_id, approve=True,
                    decision_reason="Self approval must fail",
                )
            rejected_request = decide_refund_approval_request(
                connection, tenant_id=tenant_id,
                request_id=str(rejected_request["id"]),
                approver_user_id=approver_id, approve=False,
                decision_reason="Supporting payout evidence is incomplete",
            )
            assert rejected_request["status"] == "rejected"

            refund = approved_record(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                created_by=operator_id,
                idempotency_key="refund-record-001",
                amount=Decimal("30.0000"),
                refund_channel="bank_transfer",
                external_reference="BANK-REFUND-001",
                reason="Refund unallocated customer credit",
                refunded_at=datetime.now(UTC),
            )
            replay = approved_record(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                created_by=operator_id,
                idempotency_key="refund-record-001",
                amount=Decimal("30.0000"),
                refund_channel="bank_transfer",
                external_reference="BANK-REFUND-001",
                reason="Refund unallocated customer credit",
                refunded_at=refund["refunded_at"],
            )
            assert str(replay["id"]) == str(refund["id"])
            with pytest.raises(ValueError, match="different refund"):
                approved_record(
                    connection,
                    tenant_id=tenant_id,
                    payment_id=payment_id,
                    created_by=operator_id,
                    idempotency_key="refund-record-001",
                    amount=Decimal("31.0000"),
                    refund_channel="bank_transfer",
                    external_reference="BANK-REFUND-CHANGED",
                    reason="Changed refund request",
                    refunded_at=refund["refunded_at"],
                )
            with pytest.raises(ValueError, match="available unallocated"):
                approved_record(
                    connection,
                    tenant_id=tenant_id,
                    payment_id=payment_id,
                    created_by=operator_id,
                    idempotency_key="refund-over-credit-001",
                    amount=Decimal("11.0000"),
                    refund_channel="bank_transfer",
                    external_reference="BANK-REFUND-OVER-001",
                    reason="Attempt to refund allocated amount",
                    refunded_at=datetime.now(UTC),
                )
            balance = get_payment_credit_balance(
                connection, tenant_id=tenant_id, payment_id=payment_id
            )
            assert balance["allocated_amount"] == Decimal("60.0000")
            assert balance["refunded_amount"] == Decimal("30.0000")
            assert balance["available_credit"] == Decimal("10.0000")
            second_draft = create_invoice_draft(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="refund-invoice-second-001",
                due_date=date(2026, 12, 20),
                lines=(
                    InvoiceLineInput(
                        description="Second billing period",
                        quantity=Decimal("1.0000"),
                        unit_price=Decimal("60.0000"),
                        service_plan_id=plan_id,
                    ),
                ),
            )
            second_invoice = issue_invoice(
                connection,
                tenant_id=tenant_id,
                invoice_id=str(second_draft["id"]),
                issue_date=date(2026, 12, 5),
            )
            with pytest.raises(ValueError, match="after refunds"):
                create_payment_allocation(
                    connection,
                    tenant_id=tenant_id,
                    payment_id=payment_id,
                    invoice_id=str(second_invoice["id"]),
                    created_by=operator_id,
                    idempotency_key="refund-allocation-after-refund",
                    amount=Decimal("11.0000"),
                    reason="Attempt to reallocate refunded customer credit",
                )
            history = list_payment_refunds(
                connection, tenant_id=tenant_id, payment_id=payment_id
            )
            assert history["total"] == 1
            assert history["items"][0]["amount"] == Decimal("30.0000")

            second_payment = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="refund-payment-race-001",
                amount=Decimal("100.0000"),
                currency="BDT",
                channel="bank_transfer",
                reference="REFUND-BANK-RACE-001",
                reason="Payment for concurrent refund test",
                received_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            second_payment_id = str(second_payment["id"])
            third_payment = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="refund-payment-allocation-race-001",
                amount=Decimal("100.0000"),
                currency="BDT",
                channel="bank_transfer",
                reference="REFUND-BANK-ALLOC-RACE-001",
                reason="Payment for refund versus allocation test",
                received_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            third_payment_id = str(third_payment["id"])

        barrier = Barrier(2)

        def refund_race(key: str, reference: str):
            worker = psycopg.connect(DATABASE_URL)
            try:
                barrier.wait(timeout=10)
                with worker.transaction():
                    return approved_record(
                        worker,
                        tenant_id=tenant_id,
                        payment_id=second_payment_id,
                        created_by=operator_id,
                        idempotency_key=key,
                        amount=Decimal("60.0000"),
                        refund_channel="bank_transfer",
                        external_reference=reference,
                        reason="Concurrent refund attempt",
                        refunded_at=datetime.now(UTC),
                    )
            except ValueError:
                return None
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(
                lambda args: refund_race(*args),
                [
                    ("refund-race-key-001", "BANK-REFUND-RACE-001"),
                    ("refund-race-key-002", "BANK-REFUND-RACE-002"),
                ],
            ))
        assert sum(result is not None for result in results) == 1

        cross_operation_barrier = Barrier(2)

        def refund_or_allocate(kind: str):
            worker = psycopg.connect(DATABASE_URL)
            try:
                cross_operation_barrier.wait(timeout=10)
                with worker.transaction():
                    if kind == "refund":
                        return approved_record(
                            worker,
                            tenant_id=tenant_id,
                            payment_id=third_payment_id,
                            created_by=operator_id,
                            idempotency_key="refund-allocation-race-refund",
                            amount=Decimal("60.0000"),
                            refund_channel="bank_transfer",
                            external_reference="BANK-REFUND-ALLOC-RACE",
                            reason="Race refund against invoice allocation",
                            refunded_at=datetime.now(UTC),
                        )
                    return create_payment_allocation(
                        worker,
                        tenant_id=tenant_id,
                        payment_id=third_payment_id,
                        invoice_id=str(second_invoice["id"]),
                        created_by=operator_id,
                        idempotency_key="refund-allocation-race-allocation",
                        amount=Decimal("60.0000"),
                        reason="Race invoice allocation against refund",
                    )
            except ValueError:
                return None
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            cross_results = list(executor.map(
                refund_or_allocate, ["refund", "allocation"]
            ))
        assert sum(result is not None for result in cross_results) == 1

        final_history = list_payment_refunds(
            connection, tenant_id=tenant_id, payment_id=second_payment_id
        )
        assert final_history["total"] == 1
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE payment_refunds SET amount = 1 WHERE tenant_id = %s AND id = %s",
                (tenant_id, refund["id"]),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "DELETE FROM payment_refunds WHERE tenant_id = %s AND id = %s",
                (tenant_id, refund["id"]),
            )
        with pytest.raises(LookupError, match="not found"):
            list_payment_refunds(
                connection, tenant_id=str(uuid4()), payment_id=payment_id
            )
    finally:
        connection.close()



def test_credit_notes_reduce_invoice_outstanding_and_serialize_with_allocations():
    from concurrent.futures import ThreadPoolExecutor
    from decimal import Decimal
    from threading import Barrier

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.billing.allocations import (
        create_payment_allocation,
        get_invoice_outstanding_balance,
        get_payment_credit_balance,
        reverse_payment_allocation,
    )
    from isp_radius.billing.credit_notes import (
        issue_credit_note,
        list_invoice_credit_notes,
    )
    from isp_radius.billing.debit_notes import (
        issue_debit_note,
        list_invoice_debit_notes,
    )
    from isp_radius.billing.invoices import (
        InvoiceLineInput,
        create_invoice_draft,
        issue_invoice,
    )
    from isp_radius.billing.payments import record_manual_payment
    from isp_radius.billing.reports import get_ar_aging_report

    connection = psycopg.connect(DATABASE_URL)
    tenant_id, operator_id = str(uuid4()), str(uuid4())
    plan_id, subscriber_id = str(uuid4()), str(uuid4())
    cash_id, credit_id, receivable_id, revenue_id = (
        str(uuid4()), str(uuid4()), str(uuid4()), str(uuid4())
    )

    def create_invoice(
        *, key: str, amount: Decimal, use_plan: bool = False
    ) -> str:
        draft = create_invoice_draft(
            connection,
            tenant_id=tenant_id,
            subscriber_id=subscriber_id,
            created_by=operator_id,
            idempotency_key=key,
            due_date=date(2026, 12, 20),
            lines=(
                InvoiceLineInput(
                    description="Monthly broadband",
                    quantity=Decimal("1.0000"),
                    unit_price=amount,
                    service_plan_id=plan_id if use_plan else None,
                ),
            ),
        )
        issued = issue_invoice(
            connection,
            tenant_id=tenant_id,
            invoice_id=str(draft["id"]),
            issue_date=date(2026, 12, 5),
        )
        return str(issued["id"])

    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'Credit Note Integration Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"credit-note-{tenant_id[:8]}"),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (
                    operator_id, f"credit-note-{operator_id[:8]}@example.test",
                    hash_subscriber_password("credit-note-integration-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )
            connection.execute(
                """
                INSERT INTO service_plans (
                    id, tenant_id, code, name, price, currency,
                    billing_period_days, download_bps, upload_bps
                ) VALUES (%s, %s, 'CN-BASIC', 'Credit Note Basic', 100, 'BDT',
                          30, 50000000, 10000000)
                """,
                (plan_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO subscribers (
                    id, tenant_id, username, full_name, status, service_plan_id
                ) VALUES (%s, %s, 'credit-note-user', 'Credit Note Customer', 'active', %s)
                """,
                (subscriber_id, tenant_id, plan_id),
            )
            connection.execute(
                """
                INSERT INTO chart_of_accounts (
                    id, tenant_id, code, name, account_type, currency
                ) VALUES
                    (%s, %s, '1000-CASH', 'Bank Clearing', 'asset', 'BDT'),
                    (%s, %s, '2100-ADV', 'Customer Advances', 'liability', 'BDT'),
                    (%s, %s, '1100-AR', 'Accounts Receivable', 'asset', 'BDT'),
                    (%s, %s, '4000-REV', 'Service Revenue', 'revenue', 'BDT')
                """,
                (
                    cash_id, tenant_id, credit_id, tenant_id,
                    receivable_id, tenant_id, revenue_id, tenant_id,
                ),
            )
            connection.execute(
                """
                INSERT INTO payment_posting_profiles (
                    tenant_id, currency, channel,
                    settlement_account_id, customer_credit_account_id
                ) VALUES (%s, 'BDT', 'bank_transfer', %s, %s)
                """,
                (tenant_id, cash_id, credit_id),
            )
            connection.execute(
                """
                INSERT INTO invoice_posting_profiles (
                    tenant_id, currency, receivable_account_id, service_revenue_account_id
                ) VALUES (%s, 'BDT', %s, %s)
                """,
                (tenant_id, receivable_id, revenue_id),
            )
            payment = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="credit-note-payment-main-001",
                amount=Decimal("200.0000"),
                currency="BDT",
                channel="bank_transfer",
                reference="CN-BANK-MAIN-001",
                reason="Customer bank transfer for credit note tests",
                received_at=datetime.now(UTC) - timedelta(minutes=2),
            )
            payment_id = str(payment["id"])

            first_invoice_id = create_invoice(
                key="credit-note-invoice-first-001",
                amount=Decimal("100.0000"),
                use_plan=True,
            )
            create_payment_allocation(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                invoice_id=first_invoice_id,
                created_by=operator_id,
                idempotency_key="credit-note-allocation-first-001",
                amount=Decimal("40.0000"),
                reason="Partial payment allocation",
            )
            credit_note = issue_credit_note(
                connection,
                tenant_id=tenant_id,
                invoice_id=first_invoice_id,
                created_by=operator_id,
                idempotency_key="credit-note-first-001",
                amount=Decimal("30.0000"),
                reason="Service interruption adjustment",
            )
            assert credit_note["credit_note_number"].startswith("CN-")
            assert credit_note["amount"] == Decimal("30.0000")
            journal = connection.execute(
                "SELECT status, reference FROM journal_entries WHERE tenant_id = %s AND id = %s",
                (tenant_id, credit_note["journal_entry_id"]),
            ).fetchone()
            assert journal == ("posted", f"CN-{credit_note['id']}")
            journal_lines = connection.execute(
                """
                SELECT side, amount, currency FROM journal_lines
                 WHERE tenant_id = %s AND journal_entry_id = %s ORDER BY line_number
                """,
                (tenant_id, credit_note["journal_entry_id"]),
            ).fetchall()
            assert journal_lines == [
                ("debit", Decimal("30.0000"), "BDT"),
                ("credit", Decimal("30.0000"), "BDT"),
            ]
            replay = issue_credit_note(
                connection,
                tenant_id=tenant_id,
                invoice_id=first_invoice_id,
                created_by=operator_id,
                idempotency_key="credit-note-first-001",
                amount=Decimal("30.0000"),
                reason="Service interruption adjustment",
            )
            assert str(replay["id"]) == str(credit_note["id"])
            with pytest.raises(ValueError, match="different credit note"):
                issue_credit_note(
                    connection,
                    tenant_id=tenant_id,
                    invoice_id=first_invoice_id,
                    created_by=operator_id,
                    idempotency_key="credit-note-first-001",
                    amount=Decimal("29.0000"),
                    reason="Changed credit note request",
                )
            first_balance = get_invoice_outstanding_balance(
                connection, tenant_id=tenant_id, invoice_id=first_invoice_id
            )
            assert first_balance["allocated_amount"] == Decimal("40.0000")
            assert first_balance["credited_amount"] == Decimal("30.0000")
            assert first_balance["outstanding_amount"] == Decimal("30.0000")
            with pytest.raises(ValueError, match="outstanding amount"):
                issue_credit_note(
                    connection,
                    tenant_id=tenant_id,
                    invoice_id=first_invoice_id,
                    created_by=operator_id,
                    idempotency_key="credit-note-over-001",
                    amount=Decimal("31.0000"),
                    reason="Attempt to over-credit invoice",
                )
            with pytest.raises(ValueError, match="after adjustments"):
                create_payment_allocation(
                    connection,
                    tenant_id=tenant_id,
                    payment_id=payment_id,
                    invoice_id=first_invoice_id,
                    created_by=operator_id,
                    idempotency_key="credit-note-allocation-over-001",
                    amount=Decimal("31.0000"),
                    reason="Attempt to allocate beyond adjusted receivable",
                )

            second_invoice_id = create_invoice(
                key="credit-note-invoice-second-001",
                amount=Decimal("50.0000"),
            )
            second_allocation = create_payment_allocation(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                invoice_id=second_invoice_id,
                created_by=operator_id,
                idempotency_key="credit-note-allocation-second-001",
                amount=Decimal("50.0000"),
                reason="Settle second invoice",
            )
            with pytest.raises(ValueError, match="outstanding amount"):
                issue_credit_note(
                    connection,
                    tenant_id=tenant_id,
                    invoice_id=second_invoice_id,
                    created_by=operator_id,
                    idempotency_key="credit-note-paid-invoice-001",
                    amount=Decimal("1.0000"),
                    reason="Credit note requires released receivable",
                )
            reverse_payment_allocation(
                connection,
                tenant_id=tenant_id,
                allocation_id=str(second_allocation["id"]),
                created_by=operator_id,
                idempotency_key="credit-note-allocation-reversal-001",
                amount=Decimal("20.0000"),
                reason="Release amount for credit note",
            )
            issue_credit_note(
                connection,
                tenant_id=tenant_id,
                invoice_id=second_invoice_id,
                created_by=operator_id,
                idempotency_key="credit-note-second-001",
                amount=Decimal("20.0000"),
                reason="Partial service cancellation",
            )
            second_balance = get_invoice_outstanding_balance(
                connection, tenant_id=tenant_id, invoice_id=second_invoice_id
            )
            assert second_balance["allocated_amount"] == Decimal("30.0000")
            assert second_balance["credited_amount"] == Decimal("20.0000")
            assert second_balance["outstanding_amount"] == Decimal("0.0000")
            debit_note = issue_debit_note(
                connection,
                tenant_id=tenant_id,
                invoice_id=second_invoice_id,
                created_by=operator_id,
                idempotency_key="debit-note-second-001",
                amount=Decimal("15.0000"),
                reason="Additional approved service charge",
            )
            assert debit_note["debit_note_number"].startswith("DN-")
            assert debit_note["amount"] == Decimal("15.0000")
            debit_journal = connection.execute(
                "SELECT status, reference FROM journal_entries WHERE tenant_id = %s AND id = %s",
                (tenant_id, debit_note["journal_entry_id"]),
            ).fetchone()
            assert debit_journal == ("posted", f"DN-{debit_note['id']}")
            debit_replay = issue_debit_note(
                connection,
                tenant_id=tenant_id,
                invoice_id=second_invoice_id,
                created_by=operator_id,
                idempotency_key="debit-note-second-001",
                amount=Decimal("15.0000"),
                reason="Additional approved service charge",
            )
            assert str(debit_replay["id"]) == str(debit_note["id"])
            adjusted_balance = get_invoice_outstanding_balance(
                connection, tenant_id=tenant_id, invoice_id=second_invoice_id
            )
            assert adjusted_balance["debited_amount"] == Decimal("15.0000")
            assert adjusted_balance["outstanding_amount"] == Decimal("15.0000")
            issue_credit_note(
                connection,
                tenant_id=tenant_id,
                invoice_id=second_invoice_id,
                created_by=operator_id,
                idempotency_key="credit-note-offset-debit-001",
                amount=Decimal("5.0000"),
                reason="Offset part of additional charge",
            )
            final_adjusted_balance = get_invoice_outstanding_balance(
                connection, tenant_id=tenant_id, invoice_id=second_invoice_id
            )
            assert final_adjusted_balance["outstanding_amount"] == Decimal("10.0000")
            create_payment_allocation(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                invoice_id=second_invoice_id,
                created_by=operator_id,
                idempotency_key="debit-note-settlement-allocation-001",
                amount=Decimal("10.0000"),
                reason="Settle adjusted invoice receivable",
            )
            assert get_invoice_outstanding_balance(
                connection, tenant_id=tenant_id, invoice_id=second_invoice_id
            )["outstanding_amount"] == Decimal("0.0000")
            historical_aging = get_ar_aging_report(
                connection,
                tenant_id=tenant_id,
                as_of=date(2026, 12, 6),
            )
            assert historical_aging["total"] == 0
            aging_as_of = date.today() + timedelta(days=1)
            aging = get_ar_aging_report(
                connection,
                tenant_id=tenant_id,
                as_of=aging_as_of,
                limit=10,
            )
            assert aging["total"] == 1
            assert str(aging["items"][0]["invoice_id"]) == first_invoice_id
            assert aging["items"][0]["outstanding_amount"] == Decimal("30.0000")
            assert aging["items"][0]["days_overdue"] == (
                aging_as_of - date(2026, 12, 20)
            ).days
            assert aging["items"][0]["aging_bucket"] == "days_1_30"
            assert aging["currency_totals"] == [
                {
                    "currency": "BDT",
                    "invoice_count": 1,
                    "total_outstanding": Decimal("30.0000"),
                    "current": Decimal("0.0000"),
                    "days_1_30": Decimal("30.0000"),
                    "days_31_60": Decimal("0.0000"),
                    "days_61_90": Decimal("0.0000"),
                    "days_91_plus": Decimal("0.0000"),
                }
            ]
            debit_history = list_invoice_debit_notes(
                connection, tenant_id=tenant_id, invoice_id=second_invoice_id
            )
            assert debit_history["total"] == 1
            assert debit_history["items"][0]["amount"] == Decimal("15.0000")
            credit_history = list_invoice_credit_notes(
                connection, tenant_id=tenant_id, invoice_id=first_invoice_id
            )
            assert credit_history["total"] == 1
            assert credit_history["items"][0]["amount"] == Decimal("30.0000")
            payment_balance = get_payment_credit_balance(
                connection, tenant_id=tenant_id, payment_id=payment_id
            )
            assert payment_balance["available_credit"] == Decimal("120.0000")

            race_invoice_id = create_invoice(
                key="credit-note-invoice-race-001",
                amount=Decimal("40.0000"),
            )
            race_payment = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="credit-note-payment-race-001",
                amount=Decimal("40.0000"),
                currency="BDT",
                channel="bank_transfer",
                reference="CN-BANK-RACE-001",
                reason="Payment for concurrent credit note test",
                received_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            race_payment_id = str(race_payment["id"])

        barrier = Barrier(2)

        def race_credit_note_or_allocation(kind: str):
            worker = psycopg.connect(DATABASE_URL)
            try:
                barrier.wait(timeout=10)
                with worker.transaction():
                    if kind == "credit_note":
                        return issue_credit_note(
                            worker,
                            tenant_id=tenant_id,
                            invoice_id=race_invoice_id,
                            created_by=operator_id,
                            idempotency_key="credit-note-race-note-001",
                            amount=Decimal("40.0000"),
                            reason="Race credit note against allocation",
                        )
                    return create_payment_allocation(
                        worker,
                        tenant_id=tenant_id,
                        payment_id=race_payment_id,
                        invoice_id=race_invoice_id,
                        created_by=operator_id,
                        idempotency_key="credit-note-race-allocation-001",
                        amount=Decimal("40.0000"),
                        reason="Race allocation against credit note",
                    )
            except ValueError:
                return None
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            race_results = list(executor.map(
                race_credit_note_or_allocation, ["credit_note", "allocation"]
            ))
        assert sum(result is not None for result in race_results) == 1

        race_balance = get_invoice_outstanding_balance(
            connection, tenant_id=tenant_id, invoice_id=race_invoice_id
        )
        assert race_balance["outstanding_amount"] == Decimal("0.0000")
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE credit_notes SET amount = 1 WHERE tenant_id = %s AND id = %s",
                (tenant_id, credit_note["id"]),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "DELETE FROM credit_notes WHERE tenant_id = %s AND id = %s",
                (tenant_id, credit_note["id"]),
            )
        with pytest.raises(LookupError, match="not found"):
            list_invoice_credit_notes(
                connection, tenant_id=str(uuid4()), invoice_id=first_invoice_id
            )
    finally:
        connection.close()



def test_payment_and_refund_receipts_are_immutable_idempotent_snapshots():
    from concurrent.futures import ThreadPoolExecutor
    from decimal import Decimal
    from threading import Barrier

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.billing.payments import record_manual_payment
    from isp_radius.billing.receipts import (
        get_payment_receipt,
        get_receipt,
        get_refund_receipt,
        issue_payment_receipt,
        issue_refund_receipt,
    )

    connection = psycopg.connect(DATABASE_URL)
    tenant_id, operator_id, approver_id = str(uuid4()), str(uuid4()), str(uuid4())
    plan_id, subscriber_id = str(uuid4()), str(uuid4())
    cash_id, credit_id = str(uuid4()), str(uuid4())

    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'Receipt Integration Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"receipt-{tenant_id[:8]}"),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (
                    operator_id, f"receipt-{operator_id[:8]}@example.test",
                    hash_subscriber_password("receipt-integration-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )
            connection.execute(
                """INSERT INTO operator_users (id,email,password_hash)
                   VALUES (%s,%s,%s)""",
                (approver_id, f"approver-{approver_id[:8]}@example.test",
                 hash_subscriber_password("independent-approver-password")),
            )
            connection.execute(
                """INSERT INTO operator_tenant_memberships (tenant_id,user_id,role)
                   VALUES (%s,%s,'admin')""", (tenant_id,approver_id),
            )
            connection.execute(
                """
                INSERT INTO service_plans (
                    id, tenant_id, code, name, price, currency,
                    billing_period_days, download_bps, upload_bps
                ) VALUES (%s, %s, 'RECEIPT-BASIC', 'Receipt Basic', 100, 'BDT',
                          30, 50000000, 10000000)
                """,
                (plan_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO subscribers (
                    id, tenant_id, username, full_name, status, service_plan_id
                ) VALUES (%s, %s, 'receipt-user', 'Original Customer Name', 'active', %s)
                """,
                (subscriber_id, tenant_id, plan_id),
            )
            connection.execute(
                """
                INSERT INTO chart_of_accounts (
                    id, tenant_id, code, name, account_type, currency
                ) VALUES
                    (%s, %s, '1000-CASH', 'Bank Clearing', 'asset', 'BDT'),
                    (%s, %s, '2100-ADV', 'Customer Advances', 'liability', 'BDT')
                """,
                (cash_id, tenant_id, credit_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO payment_posting_profiles (
                    tenant_id, currency, channel,
                    settlement_account_id, customer_credit_account_id
                ) VALUES (%s, 'BDT', 'bank_transfer', %s, %s)
                """,
                (tenant_id, cash_id, credit_id),
            )
            payment = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="receipt-payment-first-001",
                amount=Decimal("100.0000"),
                currency="BDT",
                channel="bank_transfer",
                reference="RECEIPT-BANK-001",
                reason="Monthly payment received",
                received_at=datetime.now(UTC) - timedelta(minutes=2),
            )
            payment_id = str(payment["id"])
            refund = _record_refund_with_test_approval(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                created_by=operator_id,
                approver_user_id=approver_id,
                idempotency_key="receipt-refund-first-001",
                amount=Decimal("25.0000"),
                refund_channel="bank_transfer",
                external_reference="RECEIPT-REFUND-001",
                reason="Customer refund paid",
                refunded_at=datetime.now(UTC),
            )
            refund_id = str(refund["id"])

            payment_receipt = issue_payment_receipt(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                issued_by=operator_id,
            )
            assert payment_receipt["created"] is True
            assert payment_receipt["source_type"] == "payment"
            assert payment_receipt["amount"] == Decimal("100.0000")
            assert payment_receipt["subscriber_name_snapshot"] == "Original Customer Name"
            replay = issue_payment_receipt(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                issued_by=operator_id,
            )
            assert replay["created"] is False
            assert replay["id"] == payment_receipt["id"]
            assert replay["receipt_number"] == payment_receipt["receipt_number"]

            connection.execute(
                "UPDATE subscribers SET full_name = 'Changed Customer Name' "
                "WHERE tenant_id = %s AND id = %s",
                (tenant_id, subscriber_id),
            )
            refund_receipt = issue_refund_receipt(
                connection,
                tenant_id=tenant_id,
                refund_id=refund_id,
                issued_by=operator_id,
            )
            assert refund_receipt["created"] is True
            assert refund_receipt["source_type"] == "refund"
            assert refund_receipt["amount"] == Decimal("25.0000")
            assert refund_receipt["subscriber_name_snapshot"] == "Original Customer Name"
            refund_replay = issue_refund_receipt(
                connection,
                tenant_id=tenant_id,
                refund_id=refund_id,
                issued_by=operator_id,
            )
            assert refund_replay["created"] is False
            assert refund_replay["id"] == refund_receipt["id"]
            assert get_payment_receipt(
                connection, tenant_id=tenant_id, payment_id=payment_id
            )["id"] == payment_receipt["id"]
            assert get_refund_receipt(
                connection, tenant_id=tenant_id, refund_id=refund_id
            )["id"] == refund_receipt["id"]

            second_payment = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="receipt-payment-race-001",
                amount=Decimal("50.0000"),
                currency="BDT",
                channel="bank_transfer",
                reference="RECEIPT-BANK-RACE-001",
                reason="Payment for receipt race test",
                received_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            second_payment_id = str(second_payment["id"])

        barrier = Barrier(2)

        def issue_racing_receipt():
            worker = psycopg.connect(DATABASE_URL)
            try:
                barrier.wait(timeout=10)
                with worker.transaction():
                    return issue_payment_receipt(
                        worker,
                        tenant_id=tenant_id,
                        payment_id=second_payment_id,
                        issued_by=operator_id,
                    )
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            race_results = list(executor.map(
                lambda _: issue_racing_receipt(), range(2)
            ))
        assert race_results[0]["id"] == race_results[1]["id"]
        assert sum(result["created"] for result in race_results) == 1

        with pytest.raises(LookupError, match="not found"):
            get_receipt(connection, tenant_id=str(uuid4()), receipt_id=str(payment_receipt["id"]))
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE receipts SET amount = 1 WHERE tenant_id = %s AND id = %s",
                (tenant_id, payment_receipt["id"]),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "DELETE FROM receipts WHERE tenant_id = %s AND id = %s",
                (tenant_id, payment_receipt["id"]),
            )
    finally:
        connection.close()



def test_bank_statement_import_auto_manual_match_and_close_are_audited():
    from datetime import date
    from decimal import Decimal

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.billing.payments import record_manual_payment
    from isp_radius.billing.reconciliation import (
        auto_match_statement_batch,
        get_reconciliation_report,
        get_statement_batch,
        import_statement_csv,
        list_statement_lines,
        list_statement_match_events,
        match_statement_line,
        reconcile_statement_batch,
        unmatch_statement_line,
    )

    connection = psycopg.connect(DATABASE_URL)
    tenant_id, operator_id, approver_id = str(uuid4()), str(uuid4()), str(uuid4())
    plan_id, subscriber_id = str(uuid4()), str(uuid4())
    settlement_id, credit_id = str(uuid4()), str(uuid4())

    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'Reconciliation Integration Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"reconcile-{tenant_id[:8]}"),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (
                    operator_id, f"reconcile-{operator_id[:8]}@example.test",
                    hash_subscriber_password("reconciliation-integration-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )
            connection.execute(
                """INSERT INTO operator_users (id,email,password_hash)
                   VALUES (%s,%s,%s)""",
                (approver_id, f"approver-{approver_id[:8]}@example.test",
                 hash_subscriber_password("independent-approver-password")),
            )
            connection.execute(
                """INSERT INTO operator_tenant_memberships (tenant_id,user_id,role)
                   VALUES (%s,%s,'admin')""", (tenant_id,approver_id),
            )
            connection.execute(
                """
                INSERT INTO service_plans (
                    id, tenant_id, code, name, price, currency,
                    billing_period_days, download_bps, upload_bps
                ) VALUES (%s, %s, 'RECON-BASIC', 'Reconciliation Basic', 100, 'BDT',
                          30, 50000000, 10000000)
                """,
                (plan_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO subscribers (
                    id, tenant_id, username, full_name, status, service_plan_id
                ) VALUES (%s, %s, 'reconcile-user', 'Reconciliation Customer', 'active', %s)
                """,
                (subscriber_id, tenant_id, plan_id),
            )
            connection.execute(
                """
                INSERT INTO chart_of_accounts (
                    id, tenant_id, code, name, account_type, currency
                ) VALUES
                    (%s, %s, '1000-BANK', 'Bank Settlement', 'asset', 'BDT'),
                    (%s, %s, '2100-CREDIT', 'Customer Credit', 'liability', 'BDT')
                """,
                (settlement_id, tenant_id, credit_id, tenant_id),
            )
            connection.execute(
                """
                INSERT INTO payment_posting_profiles (
                    tenant_id, currency, channel,
                    settlement_account_id, customer_credit_account_id
                ) VALUES (%s, 'BDT', 'bank_transfer', %s, %s)
                """,
                (tenant_id, settlement_id, credit_id),
            )
            payment = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="reconcile-payment-first-001",
                amount=Decimal("100.0000"),
                currency="BDT",
                channel="bank_transfer",
                reference="BANK-REF-001",
                reason="Bank transfer received",
                received_at=datetime.now(UTC) - timedelta(minutes=3),
            )
            payment_id = str(payment["id"])
            _record_refund_with_test_approval(
                connection,
                tenant_id=tenant_id,
                payment_id=payment_id,
                created_by=operator_id,
                approver_user_id=approver_id,
                idempotency_key="reconcile-refund-first-001",
                amount=Decimal("25.0000"),
                refund_channel="bank_transfer",
                external_reference="BANK-REF-REFUND-001",
                reason="Refund paid by bank",
                refunded_at=datetime.now(UTC) + timedelta(seconds=1),
            )
            second_payment = record_manual_payment(
                connection,
                tenant_id=tenant_id,
                subscriber_id=subscriber_id,
                created_by=operator_id,
                idempotency_key="reconcile-payment-second-001",
                amount=Decimal("50.0000"),
                currency="BDT",
                channel="bank_transfer",
                reference="OTHER-REF-002",
                reason="Second bank transfer received",
                received_at=datetime.now(UTC) - timedelta(minutes=2),
            )
            second_payment_id = str(second_payment["id"])

            statement_csv = (
                "transaction_date,direction,amount,currency,reference,"
                "external_transaction_id,description\n"
                f"{date.today().isoformat()},credit,100.0000,BDT,BANK-REF-001,,Payment received\n"
                f"{date.today().isoformat()},debit,25.0000,BDT,BANK-REF-REFUND-001,,Refund paid\n"
                f"{date.today().isoformat()},credit,50.0000,BDT,"
                "MANUAL-REF-001,,Reviewed manual match\n"
            ).encode()
            batch = import_statement_csv(
                connection,
                tenant_id=tenant_id,
                account_id=settlement_id,
                imported_by=operator_id,
                file_name="../../bank-2026-12-05.csv",
                csv_bytes=statement_csv,
            )
            assert batch["created"] is True
            assert batch["line_count"] == 3
            assert batch["credit_total"] == Decimal("150.0000")
            assert batch["debit_total"] == Decimal("25.0000")
            batch_id = str(batch["id"])

            auto_result = auto_match_statement_batch(
                connection, tenant_id=tenant_id, batch_id=batch_id, actor_id=operator_id
            )
            assert auto_result == {"matched": 2, "ambiguous": 0, "unmatched": 1}
            report = get_reconciliation_report(
                connection, tenant_id=tenant_id, batch_id=batch_id
            )
            assert report["summary"]["matched_count"] == 2
            assert report["summary"]["unmatched_count"] == 1
            assert report["summary"]["matched_credit_total"] == Decimal("100.0000")
            assert report["summary"]["matched_debit_total"] == Decimal("25.0000")
            with pytest.raises(ValueError, match="every statement line"):
                reconcile_statement_batch(
                    connection, tenant_id=tenant_id, batch_id=batch_id,
                    reconciled_by=operator_id,
                )

            lines = list_statement_lines(
                connection, tenant_id=tenant_id, batch_id=batch_id
            )["items"]
            unmatch_statement_line(
                connection,
                tenant_id=tenant_id,
                batch_id=batch_id,
                line_id=str(lines[0]["id"]),
                unmatched_by=operator_id,
                reason="Reviewed source reference before final match",
            )
            match_statement_line(
                connection,
                tenant_id=tenant_id,
                batch_id=batch_id,
                line_id=str(lines[0]["id"]),
                source_type="payment",
                source_id=payment_id,
                matched_by=operator_id,
                method="manual",
                reason="Operator confirmed payment against bank statement",
            )
            match_statement_line(
                connection,
                tenant_id=tenant_id,
                batch_id=batch_id,
                line_id=str(lines[2]["id"]),
                source_type="payment",
                source_id=second_payment_id,
                matched_by=operator_id,
                method="manual",
                reason="Operator reviewed the bank transaction and payment",
            )
            final_report = get_reconciliation_report(
                connection, tenant_id=tenant_id, batch_id=batch_id
            )
            assert final_report["summary"]["matched_count"] == 3
            assert final_report["summary"]["unmatched_count"] == 0
            assert final_report["summary"]["unmatched_credit_total"] == Decimal("0.0000")
            closed = reconcile_statement_batch(
                connection, tenant_id=tenant_id, batch_id=batch_id,
                reconciled_by=operator_id,
            )
            assert closed["status"] == "reconciled"
            duplicate = import_statement_csv(
                connection,
                tenant_id=tenant_id,
                account_id=settlement_id,
                imported_by=operator_id,
                file_name="renamed-statement.csv",
                csv_bytes=statement_csv,
            )
            assert duplicate["created"] is False
            assert str(duplicate["id"]) == batch_id
            assert get_statement_batch(
                connection, tenant_id=tenant_id, batch_id=batch_id
            )["status"] == "reconciled"
            event_counts = connection.execute(
                """
                SELECT event_type, COUNT(*) FROM bank_statement_match_events
                 WHERE tenant_id = %s GROUP BY event_type
                """,
                (tenant_id,),
            ).fetchall()
            assert dict(event_counts) == {"matched": 4, "unmatched": 1}
            event_history = list_statement_match_events(
                connection, tenant_id=tenant_id, batch_id=batch_id
            )
            assert event_history["total"] == 5
            assert {item["event_type"] for item in event_history["items"]} == {
                "matched", "unmatched"
            }

            with pytest.raises(LookupError, match="not found"):
                get_statement_batch(
                    connection, tenant_id=str(uuid4()), batch_id=batch_id
                )
            with pytest.raises(ValueError, match="reconciled"):
                unmatch_statement_line(
                    connection,
                    tenant_id=tenant_id,
                    batch_id=batch_id,
                    line_id=str(lines[0]["id"]),
                    unmatched_by=operator_id,
                    reason="Attempt after close",
                )
            with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
                connection.execute(
                    "UPDATE bank_statement_lines SET amount = 1 WHERE tenant_id = %s AND id = %s",
                    (tenant_id, lines[0]["id"]),
                )
            with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
                connection.execute(
                    "UPDATE bank_statement_batches SET source_file_name = 'changed.csv' "
                    "WHERE tenant_id = %s AND id = %s",
                    (tenant_id, batch_id),
                )
    finally:
        connection.close()


def test_accounting_reports_preserve_reversed_journal_history_and_currency_totals():
    from decimal import Decimal

    from isp_radius.billing.reports import (
        get_balance_sheet,
        get_general_ledger,
        get_income_statement,
        get_trial_balance,
    )

    connection = psycopg.connect(DATABASE_URL)
    tenant_id = str(uuid4())
    account_ids = {
        "cash": str(uuid4()),
        "receivable": str(uuid4()),
        "revenue": str(uuid4()),
        "expense": str(uuid4()),
    }
    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'Accounting Reports Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"acct-reports-{tenant_id[:8]}"),
            )
            account_rows = [
                (account_ids["cash"], tenant_id, "1000-CASH", "Cash", "asset", "BDT"),
                (account_ids["receivable"], tenant_id, "1100-AR", "Receivables", "asset", "BDT"),
                (
                    account_ids["revenue"], tenant_id, "4000-REV",
                    "Service Revenue", "revenue", "BDT",
                ),
                (
                    account_ids["expense"], tenant_id, "5000-EXP",
                    "Operating Expense", "expense", "BDT",
                ),
            ]
            for account_row in account_rows:
                connection.execute(
                    """
                    INSERT INTO chart_of_accounts
                        (id, tenant_id, code, name, account_type, currency)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    account_row,
                )

            def insert_journal(reference, effective_at, lines, *, reversal_of=None):
                journal_id = str(uuid4())
                connection.execute(
                    """
                    INSERT INTO journal_entries (
                        id, tenant_id, reference, description, effective_at,
                        status, reversal_of
                    ) VALUES (%s, %s, %s, %s, %s, 'draft', %s)
                    """,
                    (
                        journal_id, tenant_id, reference, reference,
                        effective_at, reversal_of,
                    ),
                )
                for index, (account, side, amount) in enumerate(lines, start=1):
                    connection.execute(
                        """
                        INSERT INTO journal_lines (
                            id, tenant_id, journal_entry_id, account_id,
                            line_number, side, amount, currency
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'BDT')
                        """,
                        (
                            str(uuid4()), tenant_id, journal_id, account_ids[account],
                            index, side, amount,
                        ),
                    )
                return journal_id

            def post_journal(reference, effective_at, lines):
                journal_id = insert_journal(reference, effective_at, lines)
                connection.execute(
                    """
                    UPDATE journal_entries SET status = 'posted'
                     WHERE tenant_id = %s AND id = %s
                    """,
                    (tenant_id, journal_id),
                )
                return journal_id

            post_journal(
                "REPORT-INVOICE-001",
                datetime(2026, 1, 10, 2, 0, tzinfo=UTC),
                [("receivable", "debit", 100), ("revenue", "credit", 100)],
            )
            post_journal(
                "REPORT-PAYMENT-001",
                datetime(2026, 1, 15, 2, 0, tzinfo=UTC),
                [("cash", "debit", 100), ("receivable", "credit", 100)],
            )
            post_journal(
                "REPORT-EXPENSE-001",
                datetime(2026, 2, 5, 2, 0, tzinfo=UTC),
                [("expense", "debit", 20), ("cash", "credit", 20)],
            )
            original_id = post_journal(
                "REPORT-ACCRUAL-001",
                datetime(2026, 2, 20, 2, 0, tzinfo=UTC),
                [("cash", "debit", 10), ("revenue", "credit", 10)],
            )
            reversal_id = insert_journal(
                "REPORT-ACCRUAL-REVERSAL-001",
                datetime(2026, 2, 21, 2, 0, tzinfo=UTC),
                [("revenue", "debit", 10), ("cash", "credit", 10)],
                reversal_of=original_id,
            )
            connection.execute(
                """
                UPDATE journal_entries SET status = 'reversed'
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, original_id),
            )
            connection.execute(
                """
                UPDATE journal_entries SET status = 'posted'
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, reversal_id),
            )

            trial = get_trial_balance(
                connection, tenant_id=tenant_id, as_of=date(2026, 2, 28)
            )
            bdt = next(item for item in trial["currency_totals"] if item["currency"] == "BDT")
            assert bdt["debit_total"] == Decimal("240.0000")
            assert bdt["credit_total"] == Decimal("240.0000")
            assert bdt["difference"] == Decimal("0.0000")
            cash = next(
                item for item in trial["accounts"]
                if str(item["account_id"]) == account_ids["cash"]
            )
            assert cash["normal_balance"] == Decimal("80.0000")

            income = get_income_statement(
                connection,
                tenant_id=tenant_id,
                date_from=date(2026, 1, 1),
                date_to=date(2026, 2, 28),
            )
            income_bdt = next(
                item for item in income["currency_totals"] if item["currency"] == "BDT"
            )
            assert income_bdt == {
                "currency": "BDT",
                "revenue": Decimal("100.0000"),
                "expense": Decimal("20.0000"),
                "net_income": Decimal("80.0000"),
            }

            balance_sheet = get_balance_sheet(
                connection, tenant_id=tenant_id, as_of=date(2026, 2, 28)
            )
            assert balance_sheet["is_balanced"] is True
            balance_bdt = next(
                item for item in balance_sheet["currency_totals"]
                if item["currency"] == "BDT"
            )
            assert balance_bdt == {
                "currency": "BDT",
                "assets": Decimal("80.0000"),
                "liabilities": Decimal("0.0000"),
                "equity_accounts": Decimal("0.0000"),
                "unclosed_accumulated_earnings": Decimal("80.0000"),
                "total_equity": Decimal("80.0000"),
                "total_liabilities_and_equity": Decimal("80.0000"),
                "balance_difference": Decimal("0.0000"),
                "is_balanced": True,
            }

            ledger = get_general_ledger(
                connection,
                tenant_id=tenant_id,
                account_id=account_ids["cash"],
                date_from=date(2026, 1, 1),
                date_to=date(2026, 2, 28),
                limit=2,
                offset=0,
            )
            assert ledger["opening_balance"] == Decimal("0.0000")
            assert ledger["closing_balance"] == Decimal("80.0000")
            assert ledger["total"] == 4
            assert [item["running_balance"] for item in ledger["items"]] == [
                Decimal("100.0000"), Decimal("80.0000")
            ]
            next_page = get_general_ledger(
                connection,
                tenant_id=tenant_id,
                account_id=account_ids["cash"],
                date_from=date(2026, 1, 1),
                date_to=date(2026, 2, 28),
                limit=2,
                offset=2,
            )
            assert [item["running_balance"] for item in next_page["items"]] == [
                Decimal("90.0000"), Decimal("80.0000")
            ]
            assert next_page["closing_balance"] == ledger["closing_balance"]

            with pytest.raises(LookupError, match="not found"):
                get_general_ledger(
                    connection,
                    tenant_id=str(uuid4()),
                    account_id=account_ids["cash"],
                    date_from=date(2026, 1, 1),
                    date_to=date(2026, 2, 28),
                )
    finally:
        connection.close()


def test_accounting_configuration_manages_accounts_and_validates_posting_profiles():
    from isp_radius.billing.accounting_configuration import (
        configure_invoice_posting_profile,
        configure_payment_posting_profile,
        create_chart_account,
        list_chart_accounts,
        list_posting_profiles,
        update_chart_account,
    )

    connection = psycopg.connect(DATABASE_URL)
    tenant_id = str(uuid4())
    other_tenant_id = str(uuid4())
    try:
        with connection.transaction():
            for current_tenant, label in (
                (tenant_id, "Accounting Configuration Tenant"),
                (other_tenant_id, "Other Configuration Tenant"),
            ):
                connection.execute(
                    """
                    INSERT INTO tenants (id, name, slug, default_currency, timezone)
                    VALUES (%s, %s, %s, 'BDT', 'Asia/Dhaka')
                    """,
                    (current_tenant, label, f"acct-config-{current_tenant[:8]}"),
                )

            def account(code, name, account_type, currency="BDT", tenant=tenant_id):
                return create_chart_account(
                    connection,
                    tenant_id=tenant,
                    code=code,
                    name=name,
                    account_type=account_type,
                    currency=currency,
                )

            receivable = account("1100-AR", "Accounts Receivable", "asset")
            cash = account("1000-CASH", "Bank Settlement", "asset")
            revenue = account("4000-REV", "Service Revenue", "revenue")
            tax = account("2100-TAX", "Tax Payable", "liability")
            credit = account("2200-CREDIT", "Customer Credit", "liability")
            unused = account("5100-EXP", "Operating Expense", "expense")
            usd_asset = account("1010-USD", "USD Cash", "asset", "USD")
            foreign_account = account(
                "1100-OTHER", "Other Tenant Receivable", "asset", tenant=other_tenant_id
            )

            invoice_profile = configure_invoice_posting_profile(
                connection,
                tenant_id=tenant_id,
                currency="BDT",
                receivable_account_id=str(receivable["id"]),
                service_revenue_account_id=str(revenue["id"]),
                tax_payable_account_id=str(tax["id"]),
            )
            assert invoice_profile["receivable_account_id"] == receivable["id"]
            assert invoice_profile["tax_payable_account_id"] == tax["id"]

            payment_profile = configure_payment_posting_profile(
                connection,
                tenant_id=tenant_id,
                currency="BDT",
                channel="bank_transfer",
                settlement_account_id=str(cash["id"]),
                customer_credit_account_id=str(credit["id"]),
            )
            assert payment_profile["settlement_account_id"] == cash["id"]
            assert payment_profile["customer_credit_account_id"] == credit["id"]

            profiles = list_posting_profiles(connection, tenant_id=tenant_id)
            assert len(profiles["invoice_profiles"]) == 1
            assert len(profiles["payment_profiles"]) == 1
            assert profiles["invoice_profiles"][0]["service_revenue_account"]["id"] == revenue["id"]

            accounts = list_chart_accounts(
                connection, tenant_id=tenant_id, currency="BDT", limit=3, offset=0
            )
            assert accounts["total"] == 6
            assert len(accounts["items"]) == 3

            renamed = update_chart_account(
                connection,
                tenant_id=tenant_id,
                account_id=str(unused["id"]),
                name="Network Operations Expense",
            )
            assert renamed["name"] == "Network Operations Expense"
            deactivated = update_chart_account(
                connection,
                tenant_id=tenant_id,
                account_id=str(unused["id"]),
                is_active=False,
            )
            assert deactivated["is_active"] is False

            with pytest.raises(ValueError, match="posting profile"):
                update_chart_account(
                    connection,
                    tenant_id=tenant_id,
                    account_id=str(cash["id"]),
                    is_active=False,
                )
            with pytest.raises(ValueError, match="account_type asset"):
                configure_invoice_posting_profile(
                    connection,
                    tenant_id=tenant_id,
                    currency="BDT",
                    receivable_account_id=str(revenue["id"]),
                    service_revenue_account_id=str(receivable["id"]),
                    tax_payable_account_id=None,
                )
            with pytest.raises(ValueError, match="currency"):
                configure_payment_posting_profile(
                    connection,
                    tenant_id=tenant_id,
                    currency="BDT",
                    channel="bank_transfer",
                    settlement_account_id=str(usd_asset["id"]),
                    customer_credit_account_id=str(credit["id"]),
                )
            with pytest.raises(LookupError, match="active tenant"):
                configure_invoice_posting_profile(
                    connection,
                    tenant_id=tenant_id,
                    currency="BDT",
                    receivable_account_id=str(foreign_account["id"]),
                    service_revenue_account_id=str(revenue["id"]),
                    tax_payable_account_id=None,
                )
            with pytest.raises(ValueError, match="unsupported payment channel"):
                configure_payment_posting_profile(
                    connection,
                    tenant_id=tenant_id,
                    currency="BDT",
                    channel="crypto",
                    settlement_account_id=str(cash["id"]),
                    customer_credit_account_id=str(credit["id"]),
                )
    finally:
        connection.close()


def test_fiscal_period_close_snapshots_trial_balance_and_blocks_late_journals():
    from datetime import datetime, timedelta
    from decimal import Decimal

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.finance.periods import (
        close_fiscal_period,
        get_fiscal_period_trial_balance,
        get_live_trial_balance,
    )

    connection = psycopg.connect(DATABASE_URL)
    tenant_id, operator_id = str(uuid4()), str(uuid4())
    cash_id, liability_id = str(uuid4()), str(uuid4())
    original_id, reversal_id = str(uuid4()), str(uuid4())

    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'Fiscal Close Integration Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"fiscal-close-{tenant_id[:8]}"),
            )
            operator_password = hash_subscriber_password(
                "fiscal-close-integration-password"
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (operator_id, f"fiscal-{operator_id[:8]}@example.test", operator_password),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )
            connection.execute(
                """
                INSERT INTO chart_of_accounts (
                    id, tenant_id, code, name, account_type, currency
                ) VALUES
                    (%s, %s, '1000-CASH', 'Cash Settlement', 'asset', 'BDT'),
                    (%s, %s, '2100-CREDIT', 'Customer Credit', 'liability', 'BDT')
                """,
                (cash_id, tenant_id, liability_id, tenant_id),
            )

            tenant_today = connection.execute(
                "SELECT (clock_timestamp() AT TIME ZONE 'Asia/Dhaka')::date"
            ).fetchone()[0]
            period_end = tenant_today.replace(day=1) - timedelta(days=1)
            period_start = period_end.replace(day=1)
            entry_date = period_start + timedelta(days=10)
            entry_time = datetime(
                entry_date.year, entry_date.month, entry_date.day, 12, tzinfo=UTC
            )

            # A draft in the target period blocks close, even before it has lines.
            with pytest.raises(ValueError, match="Draft journal"), connection.transaction():
                    connection.execute(
                        """
                        INSERT INTO journal_entries (
                            id, tenant_id, reference, description, effective_at
                        ) VALUES (%s, %s, 'FISCAL-DRAFT-BLOCK', 'Draft blocks close', %s)
                        """,
                        (str(uuid4()), tenant_id, entry_time),
                    )
                    close_fiscal_period(
                        connection,
                        tenant_id=tenant_id,
                        closed_by=operator_id,
                        period_start=period_start,
                        period_end=period_end,
                        reason="Attempted close with a draft journal",
                    )

            # An open statement batch overlapping the period also blocks close.
            with pytest.raises(ValueError, match="bank statement batches"), connection.transaction():
                    connection.execute(
                        """
                        INSERT INTO bank_statement_batches (
                            id, tenant_id, account_id, source_file_name, file_digest,
                            currency, period_start, period_end, line_count,
                            credit_total, debit_total, imported_by
                        ) VALUES (%s, %s, %s, 'pending.csv', %s, 'BDT',
                                  %s, %s, 1, 1, 0, %s)
                        """,
                        (
                            str(uuid4()), tenant_id, cash_id, "a" * 64,
                            period_start, period_end, operator_id,
                        ),
                    )
                    close_fiscal_period(
                        connection,
                        tenant_id=tenant_id,
                        closed_by=operator_id,
                        period_start=period_start,
                        period_end=period_end,
                        reason="Attempted close with an open statement batch",
                    )

            connection.execute(
                """
                INSERT INTO journal_entries (
                    id, tenant_id, reference, description, effective_at
                ) VALUES (%s, %s, 'FISCAL-POSTED-001', 'Period opening balance', %s)
                """,
                (original_id, tenant_id, entry_time),
            )
            connection.execute(
                """
                INSERT INTO journal_lines (
                    id, tenant_id, journal_entry_id, account_id,
                    line_number, side, amount, currency
                ) VALUES
                    (%s, %s, %s, %s, 1, 'debit', 100, 'BDT'),
                    (%s, %s, %s, %s, 2, 'credit', 100, 'BDT')
                """,
                (
                    str(uuid4()), tenant_id, original_id, cash_id,
                    str(uuid4()), tenant_id, original_id, liability_id,
                ),
            )
            connection.execute(
                "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
                (tenant_id, original_id),
            )

            closure = close_fiscal_period(
                connection,
                tenant_id=tenant_id,
                closed_by=operator_id,
                period_start=period_start,
                period_end=period_end,
                reason="Completed prior-month accounting period reviewed and closed",
            )
            assert closure["created"] is True
            closure_id = str(closure["id"])
            snapshot = get_fiscal_period_trial_balance(
                connection, tenant_id=tenant_id, closure_id=closure_id
            )
            assert snapshot["balanced"] is True
            assert snapshot["totals_by_currency"]["BDT"]["debit_balance"] == Decimal("100.0000")
            assert snapshot["totals_by_currency"]["BDT"]["credit_balance"] == Decimal("100.0000")
            cash_snapshot = next(
                item for item in snapshot["items"] if str(item["account_id"]) == cash_id
            )
            liability_snapshot = next(
                item for item in snapshot["items"] if str(item["account_id"]) == liability_id
            )
            assert cash_snapshot["debit_balance"] == Decimal("100.0000")
            assert liability_snapshot["credit_balance"] == Decimal("100.0000")

            duplicate_close = close_fiscal_period(
                connection,
                tenant_id=tenant_id,
                closed_by=operator_id,
                period_start=period_start,
                period_end=period_end,
                reason="Duplicate close request",
            )
            assert duplicate_close["created"] is False
            with pytest.raises(ValueError, match="overlap"):
                close_fiscal_period(
                    connection,
                    tenant_id=tenant_id,
                    closed_by=operator_id,
                    period_start=period_start + timedelta(days=1),
                    period_end=period_end,
                    reason="Overlapping period close",
                )
            with pytest.raises(ValueError, match="completed"):
                close_fiscal_period(
                    connection,
                    tenant_id=tenant_id,
                    closed_by=operator_id,
                    period_start=tenant_today,
                    period_end=tenant_today,
                    reason="Cannot close the current day",
                )

            # New drafts and changes into a closed period fail at the database boundary.
            with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
                connection.execute(
                    """
                    INSERT INTO journal_entries (
                        id, tenant_id, reference, description, effective_at
                    ) VALUES (%s, %s, 'FISCAL-LATE-001', 'Late closed-period draft', %s)
                    """,
                    (
                        str(uuid4()), tenant_id,
                        datetime(entry_date.year, entry_date.month, entry_date.day, 13, tzinfo=UTC),
                    ),
                )
            with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
                connection.execute(
                    """
                    INSERT INTO bank_statement_batches (
                        id, tenant_id, account_id, source_file_name, file_digest,
                        currency, period_start, period_end, line_count,
                        credit_total, debit_total, imported_by
                    ) VALUES (%s, %s, %s, 'late-statement.csv', %s, 'BDT',
                              %s, %s, 1, 1, 0, %s)
                    """,
                    (
                        str(uuid4()), tenant_id, cash_id, "b" * 64,
                        period_start, period_end, operator_id,
                    ),
                )
            outside_draft_id = str(uuid4())
            connection.execute(
                """
                INSERT INTO journal_entries (
                    id, tenant_id, reference, description, effective_at
                ) VALUES (%s, %s, 'FISCAL-OUTSIDE-DRAFT', 'Draft outside closed period', %s)
                """,
                (
                    outside_draft_id, tenant_id,
                    datetime.combine(tenant_today, datetime.min.time(), tzinfo=UTC),
                ),
            )
            with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
                connection.execute(
                    "UPDATE journal_entries SET effective_at = %s WHERE tenant_id = %s AND id = %s",
                    (entry_time, tenant_id, outside_draft_id),
                )

            # A reversal in the next open period may reverse a closed-period journal.
            reversal_time = datetime(
                tenant_today.year, tenant_today.month, tenant_today.day, 12, tzinfo=UTC
            )
            connection.execute(
                """
                INSERT INTO journal_entries (
                    id, tenant_id, reference, description, effective_at, reversal_of
                ) VALUES (%s, %s, 'FISCAL-REVERSAL-001', 'Reversal after period close', %s, %s)
                """,
                (reversal_id, tenant_id, reversal_time, original_id),
            )
            connection.execute(
                """
                INSERT INTO journal_lines (
                    id, tenant_id, journal_entry_id, account_id,
                    line_number, side, amount, currency
                ) VALUES
                    (%s, %s, %s, %s, 1, 'debit', 100, 'BDT'),
                    (%s, %s, %s, %s, 2, 'credit', 100, 'BDT')
                """,
                (
                    str(uuid4()), tenant_id, reversal_id, liability_id,
                    str(uuid4()), tenant_id, reversal_id, cash_id,
                ),
            )
            connection.execute(
                "UPDATE journal_entries SET status = 'reversed' WHERE tenant_id = %s AND id = %s",
                (tenant_id, original_id),
            )
            connection.execute(
                "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
                (tenant_id, reversal_id),
            )

            historical = get_live_trial_balance(
                connection, tenant_id=tenant_id, as_of=period_end
            )
            current = get_live_trial_balance(
                connection, tenant_id=tenant_id, as_of=tenant_today
            )
            assert historical["balanced"] is True
            assert current["balanced"] is True
            current_cash = next(
                item for item in current["items"] if str(item["account_id"]) == cash_id
            )
            assert current_cash["debit_balance"] == Decimal("0.0000")
            assert current_cash["credit_balance"] == Decimal("0.0000")
            snapshot_after_reversal = get_fiscal_period_trial_balance(
                connection, tenant_id=tenant_id, closure_id=closure_id
            )
            snapshot_cash_after = next(
                item for item in snapshot_after_reversal["items"]
                if str(item["account_id"]) == cash_id
            )
            assert snapshot_cash_after["debit_balance"] == Decimal("100.0000")
            with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
                connection.execute(
                    "UPDATE fiscal_period_closures SET close_reason = 'reopened' "
                    "WHERE tenant_id = %s AND id = %s",
                    (tenant_id, closure_id),
                )
            with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
                connection.execute(
                    "UPDATE fiscal_period_close_balances SET debit_balance = 0 "
                    "WHERE tenant_id = %s AND closure_id = %s AND account_id = %s",
                    (tenant_id, closure_id, cash_id),
                )
    finally:
        connection.close()


def test_fiscal_period_closing_entries_zero_pnl_and_roll_forward_per_currency():
    from decimal import Decimal

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.billing.reports import get_balance_sheet, get_income_statement
    from isp_radius.finance.periods import (
        close_fiscal_period,
        configure_fiscal_period_closing_profile,
        get_fiscal_period_trial_balance,
    )

    connection = psycopg.connect(DATABASE_URL)
    tenant_id, operator_id = str(uuid4()), str(uuid4())
    accounts = {}
    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'Closing Entries Integration Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"closing-entries-{tenant_id[:8]}"),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (
                    operator_id,
                    f"closing-{operator_id[:8]}@example.test",
                    hash_subscriber_password("closing-entries-integration-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )
            for currency in ("BDT", "USD"):
                for code, name, account_type in (
                    ("1000-CASH", "Cash", "asset"),
                    ("4000-REVENUE", "Service Revenue", "revenue"),
                    ("5000-EXPENSE", "Operating Expense", "expense"),
                    ("3000-RETAINED", "Retained Earnings", "equity"),
                ):
                    account_id = str(uuid4())
                    accounts[(currency, account_type)] = account_id
                    connection.execute(
                        """
                        INSERT INTO chart_of_accounts (
                            id, tenant_id, code, name, account_type, currency
                        ) VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            account_id, tenant_id, f"{currency}-{code}",
                            f"{currency} {name}", account_type, currency,
                        ),
                    )
            tenant_today = connection.execute(
                "SELECT (clock_timestamp() AT TIME ZONE 'Asia/Dhaka')::date"
            ).fetchone()[0]
            period_end = tenant_today.replace(day=1) - timedelta(days=1)
            period_start = period_end.replace(day=1)
            entry_date = period_start + timedelta(days=10)
            entry_time = datetime(
                entry_date.year, entry_date.month, entry_date.day, 12, tzinfo=UTC
            )

            def post_journal(reference, currency, debit_account, credit_account, amount):
                journal_id = str(uuid4())
                connection.execute(
                    """
                    INSERT INTO journal_entries (
                        id, tenant_id, reference, description, effective_at
                    ) VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        journal_id, tenant_id, reference,
                        f"Integration posting {reference}", entry_time,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO journal_lines (
                        id, tenant_id, journal_entry_id, account_id,
                        line_number, side, amount, currency
                    ) VALUES
                        (%s, %s, %s, %s, 1, 'debit', %s, %s),
                        (%s, %s, %s, %s, 2, 'credit', %s, %s)
                    """,
                    (
                        str(uuid4()), tenant_id, journal_id, debit_account, amount, currency,
                        str(uuid4()), tenant_id, journal_id, credit_account, amount, currency,
                    ),
                )
                connection.execute(
                    "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
                    (tenant_id, journal_id),
                )

            post_journal(
                "CLOSE-BDT-REVENUE", "BDT",
                accounts[("BDT", "asset")], accounts[("BDT", "revenue")], 100,
            )
            post_journal(
                "CLOSE-BDT-EXPENSE", "BDT",
                accounts[("BDT", "expense")], accounts[("BDT", "asset")], 30,
            )
            post_journal(
                "CLOSE-USD-REVENUE", "USD",
                accounts[("USD", "asset")], accounts[("USD", "revenue")], 50,
            )
            post_journal(
                "CLOSE-USD-EXPENSE", "USD",
                accounts[("USD", "expense")], accounts[("USD", "asset")], 10,
            )

            configure_fiscal_period_closing_profile(
                connection,
                tenant_id=tenant_id,
                currency="BDT",
                retained_earnings_account_id=accounts[("BDT", "equity")],
                updated_by=operator_id,
            )
            with pytest.raises(
                ValueError,
                match="configure an active retained-earnings equity account for USD",
            ):
                close_fiscal_period(
                    connection,
                    tenant_id=tenant_id,
                    closed_by=operator_id,
                    period_start=period_start,
                    period_end=period_end,
                    reason="Missing USD retained-earnings profile must abort the close",
                    close_income_statement=True,
                )
            assert connection.execute(
                """
                SELECT COUNT(*) FROM journal_entries
                 WHERE tenant_id = %s AND reference LIKE 'FISCAL-CLOSE-%%'
                """,
                (tenant_id,),
            ).fetchone()[0] == 0

            configure_fiscal_period_closing_profile(
                connection,
                tenant_id=tenant_id,
                currency="USD",
                retained_earnings_account_id=accounts[("USD", "equity")],
                updated_by=operator_id,
            )

            closure = close_fiscal_period(
                connection,
                tenant_id=tenant_id,
                closed_by=operator_id,
                period_start=period_start,
                period_end=period_end,
                reason="Reviewed period and transfer operating result into retained earnings",
                close_income_statement=True,
            )
            assert closure["created"] is True
            assert closure["income_statement_closed"] is True
            assert len(closure["closing_entries"]) == 2
            assert {
                item["currency"]: item["net_income"]
                for item in closure["closing_entries"]
            } == {"BDT": Decimal("70.0000"), "USD": Decimal("40.0000")}

            snapshot = get_fiscal_period_trial_balance(
                connection, tenant_id=tenant_id, closure_id=str(closure["id"])
            )
            assert snapshot["balanced"] is True
            for currency, net_income in (("BDT", Decimal("70.0000")), ("USD", Decimal("40.0000"))):
                revenue = next(
                    item for item in snapshot["items"]
                    if str(item["account_id"]) == accounts[(currency, "revenue")]
                )
                expense = next(
                    item for item in snapshot["items"]
                    if str(item["account_id"]) == accounts[(currency, "expense")]
                )
                retained = next(
                    item for item in snapshot["items"]
                    if str(item["account_id"]) == accounts[(currency, "equity")]
                )
                assert revenue["debit_balance"] == Decimal("0.0000")
                assert revenue["credit_balance"] == Decimal("0.0000")
                assert expense["debit_balance"] == Decimal("0.0000")
                assert expense["credit_balance"] == Decimal("0.0000")
                assert retained["credit_balance"] == net_income

            income_statement = get_income_statement(
                connection, tenant_id=tenant_id, date_from=period_start, date_to=period_end
            )
            assert {
                item["currency"]: item["net_income"]
                for item in income_statement["currency_totals"]
            } == {"BDT": Decimal("70.0000"), "USD": Decimal("40.0000")}

            balance_sheet = get_balance_sheet(connection, tenant_id=tenant_id, as_of=period_end)
            assert balance_sheet["is_balanced"] is True
            assert {
                item["currency"]: item["unclosed_accumulated_earnings"]
                for item in balance_sheet["currency_totals"]
            } == {"BDT": Decimal("0.0000"), "USD": Decimal("0.0000")}
            assert {
                item["currency"]: item["total_equity"]
                for item in balance_sheet["currency_totals"]
            } == {"BDT": Decimal("70.0000"), "USD": Decimal("40.0000")}

            duplicate = close_fiscal_period(
                connection,
                tenant_id=tenant_id,
                closed_by=operator_id,
                period_start=period_start,
                period_end=period_end,
                reason="Repeated idempotent close request",
                close_income_statement=True,
            )
            assert duplicate["created"] is False
            assert [
                item["journal_entry_id"] for item in duplicate["closing_entries"]
            ] == [
                item["journal_entry_id"] for item in closure["closing_entries"]
            ]
            with pytest.raises(ValueError, match="different income-statement closing setting"):
                close_fiscal_period(
                    connection,
                    tenant_id=tenant_id,
                    closed_by=operator_id,
                    period_start=period_start,
                    period_end=period_end,
                    reason="Conflicting duplicate close request",
                    close_income_statement=False,
                )
    finally:
        connection.close()


def test_cash_flow_statement_reconciles_direct_flows_per_currency_and_profile_date():
    from decimal import Decimal

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.billing.accounting_configuration import (
        configure_cash_flow_account_profile,
        list_cash_flow_account_profiles,
    )
    from isp_radius.billing.reports import get_cash_flow_statement

    connection = psycopg.connect(DATABASE_URL)
    tenant_id, operator_id = str(uuid4()), str(uuid4())
    accounts = {}
    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'Cash Flow Integration Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"cash-flow-{tenant_id[:8]}"),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (
                    operator_id,
                    f"cash-flow-{operator_id[:8]}@example.test",
                    hash_subscriber_password("cash-flow-integration-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )

            definitions = {
                "BDT": (
                    ("cash", "1000-CASH", "Cash", "asset"),
                    ("bank", "1010-BANK", "Bank", "asset"),
                    ("revenue", "4000-REVENUE", "Service Revenue", "revenue"),
                    ("expense", "5000-EXPENSE", "Operating Expense", "expense"),
                    ("equipment", "1500-EQUIPMENT", "Equipment", "asset"),
                    ("loan", "2500-LOAN", "Loan Payable", "liability"),
                    ("suspense", "1990-SUSPENSE", "Unclassified Suspense", "asset"),
                    ("equity", "3000-EQUITY", "Opening Equity", "equity"),
                ),
                "USD": (
                    ("cash", "1000-CASH", "Cash", "asset"),
                    ("revenue", "4000-REVENUE", "Service Revenue", "revenue"),
                    ("equity", "3000-EQUITY", "Opening Equity", "equity"),
                ),
            }
            for currency, definitions_for_currency in definitions.items():
                for key, code, name, account_type in definitions_for_currency:
                    account_id = str(uuid4())
                    accounts[(currency, key)] = account_id
                    connection.execute(
                        """
                        INSERT INTO chart_of_accounts (
                            id, tenant_id, code, name, account_type, currency
                        ) VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            account_id, tenant_id, f"{currency}-{code}",
                            f"{currency} {name}", account_type, currency,
                        ),
                    )

            tenant_today = connection.execute(
                "SELECT (clock_timestamp() AT TIME ZONE 'Asia/Dhaka')::date"
            ).fetchone()[0]
            date_from = tenant_today
            date_to = date_from + timedelta(days=40)
            before_period = date_from - timedelta(days=2)
            operating_day = date_from + timedelta(days=10)
            reclassified_day = date_from + timedelta(days=25)
            before_time = datetime(
                before_period.year, before_period.month, before_period.day, 12, tzinfo=UTC
            )
            operating_time = datetime(
                operating_day.year, operating_day.month, operating_day.day, 12, tzinfo=UTC
            )
            reclassified_time = datetime(
                reclassified_day.year, reclassified_day.month, reclassified_day.day, 12,
                tzinfo=UTC,
            )

            def post_journal(reference, effective_at, currency, lines):
                journal_id = str(uuid4())
                connection.execute(
                    """
                    INSERT INTO journal_entries (
                        id, tenant_id, reference, description, effective_at
                    ) VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        journal_id, tenant_id, reference,
                        f"Cash-flow integration {reference}", effective_at,
                    ),
                )
                for line_number, (account_key, side, amount) in enumerate(lines, start=1):
                    connection.execute(
                        """
                        INSERT INTO journal_lines (
                            id, tenant_id, journal_entry_id, account_id,
                            line_number, side, amount, currency
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            str(uuid4()), tenant_id, journal_id,
                            accounts[(currency, account_key)], line_number,
                            side, amount, currency,
                        ),
                    )
                connection.execute(
                    "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
                    (tenant_id, journal_id),
                )

            post_journal(
                "CF-OPEN-BDT", before_time, "BDT",
                [("cash", "debit", 100), ("equity", "credit", 100)],
            )
            post_journal(
                "CF-OPEN-USD", before_time, "USD",
                [("cash", "debit", 200), ("equity", "credit", 200)],
            )
            post_journal(
                "CF-BDT-OPERATING-INFLOW", operating_time, "BDT",
                [("cash", "debit", 50), ("revenue", "credit", 50)],
            )
            post_journal(
                "CF-BDT-OPERATING-OUTFLOW", operating_time, "BDT",
                [("expense", "debit", 20), ("cash", "credit", 20)],
            )
            post_journal(
                "CF-BDT-INVESTING-OUTFLOW", operating_time, "BDT",
                [("equipment", "debit", 30), ("cash", "credit", 30)],
            )
            post_journal(
                "CF-BDT-FINANCING-INFLOW", operating_time, "BDT",
                [("cash", "debit", 40), ("loan", "credit", 40)],
            )
            post_journal(
                "CF-BDT-UNCLASSIFIED-INFLOW", operating_time, "BDT",
                [("cash", "debit", 5), ("suspense", "credit", 5)],
            )
            post_journal(
                "CF-BDT-UNCLASSIFIED-OUTFLOW", operating_time, "BDT",
                [("suspense", "debit", 5), ("cash", "credit", 5)],
            )
            post_journal(
                "CF-BDT-INTERNAL-TRANSFER", operating_time, "BDT",
                [("bank", "debit", 10), ("cash", "credit", 10)],
            )
            post_journal(
                "CF-BDT-POST-RECLASSIFICATION", reclassified_time, "BDT",
                [("equipment", "debit", 10), ("cash", "credit", 10)],
            )
            post_journal(
                "CF-USD-OPERATING-INFLOW", operating_time, "USD",
                [("cash", "debit", 25), ("revenue", "credit", 25)],
            )

            for currency, key in (
                ("BDT", "cash"), ("BDT", "bank"), ("USD", "cash")
            ):
                configure_cash_flow_account_profile(
                    connection,
                    tenant_id=tenant_id,
                    account_id=accounts[(currency, key)],
                    classification="cash_equivalent",
                    effective_from=date_from,
                    reason="Identify bank or cash account for direct-method reporting",
                    configured_by=operator_id,
                )
            with pytest.raises(
                ValueError, match="cash-equivalent accounts must have account_type asset"
            ):
                configure_cash_flow_account_profile(
                    connection,
                    tenant_id=tenant_id,
                    account_id=accounts[("BDT", "revenue")],
                    classification="cash_equivalent",
                    effective_from=date_from,
                    reason="Revenue account cannot be a cash-equivalent account",
                    configured_by=operator_id,
                )

            for currency, key, classification in (
                ("BDT", "revenue", "operating"),
                ("BDT", "expense", "operating"),
                ("BDT", "equipment", "investing"),
                ("BDT", "loan", "financing"),
                ("USD", "revenue", "operating"),
            ):
                configure_cash_flow_account_profile(
                    connection,
                    tenant_id=tenant_id,
                    account_id=accounts[(currency, key)],
                    classification=classification,
                    effective_from=date_from,
                    reason=f"Classify {key} cash-flow activity",
                    configured_by=operator_id,
                )
            configure_cash_flow_account_profile(
                connection,
                tenant_id=tenant_id,
                account_id=accounts[("BDT", "equipment")],
                classification="operating",
                effective_from=date_from + timedelta(days=20),
                reason="Reclassify later equipment-related cash movement prospectively",
                configured_by=operator_id,
            )
            profile_history = list_cash_flow_account_profiles(
                connection, tenant_id=tenant_id
            )["items"]
            equipment_history = [
                item for item in profile_history
                if str(item["account_id"]) == accounts[("BDT", "equipment")]
            ]
            assert len(equipment_history) == 2
            assert equipment_history[0]["effective_to"] == date_from + timedelta(days=20)
            assert equipment_history[1]["effective_from"] == date_from + timedelta(days=20)

            with pytest.raises(ValueError, match="cash-equivalent designation is permanent"):
                configure_cash_flow_account_profile(
                    connection,
                    tenant_id=tenant_id,
                    account_id=accounts[("BDT", "cash")],
                    classification="operating",
                    effective_from=date_from + timedelta(days=20),
                    reason="Cash designation must remain permanent",
                    configured_by=operator_id,
                )

            report = get_cash_flow_statement(
                connection,
                tenant_id=tenant_id,
                date_from=date_from,
                date_to=date_to,
            )
            assert report["method"] == "direct"
            assert report["is_reconciled"] is True
            assert report["classification_complete"] is False
            totals = {item["currency"]: item for item in report["currency_totals"]}
            assert totals["BDT"] == {
                "currency": "BDT",
                "opening_cash": Decimal("100.0000"),
                "operating_cash_flow": Decimal("20.0000"),
                "investing_cash_flow": Decimal("-30.0000"),
                "financing_cash_flow": Decimal("40.0000"),
                "unclassified_cash_flow": Decimal("0.0000"),
                "unclassified_cash_movement": Decimal("10.0000"),
                "net_change_in_cash": Decimal("30.0000"),
                "closing_cash": Decimal("130.0000"),
                "ledger_closing_cash": Decimal("130.0000"),
                "reconciliation_difference": Decimal("0.0000"),
                "is_reconciled": True,
                "classification_complete": False,
            }
            assert totals["USD"]["opening_cash"] == Decimal("200.0000")
            assert totals["USD"]["operating_cash_flow"] == Decimal("25.0000")
            assert totals["USD"]["net_change_in_cash"] == Decimal("25.0000")
            assert totals["USD"]["closing_cash"] == Decimal("225.0000")
            assert totals["USD"]["ledger_closing_cash"] == Decimal("225.0000")
            assert totals["USD"]["is_reconciled"] is True
            assert totals["USD"]["unclassified_cash_movement"] == Decimal("0.0000")
            assert totals["USD"]["classification_complete"] is True
    finally:
        connection.close()



def test_read_only_journal_list_and_detail_are_tenant_scoped():
    from decimal import Decimal

    from isp_radius.billing.reports import get_journal_entries, get_journal_entry

    connection = psycopg.connect(DATABASE_URL)
    tenant_id = str(uuid4())
    other_tenant_id = str(uuid4())
    account_id = str(uuid4())
    try:
        with connection.transaction():
            for current_tenant, label in (
                (tenant_id, "Journal API Tenant"),
                (other_tenant_id, "Other Journal Tenant"),
            ):
                connection.execute(
                    """
                    INSERT INTO tenants (id, name, slug, default_currency, timezone)
                    VALUES (%s, %s, %s, 'BDT', 'Asia/Dhaka')
                    """,
                    (current_tenant, label, f"journal-{current_tenant[:8]}"),
                )
            connection.execute(
                """
                INSERT INTO chart_of_accounts
                    (id, tenant_id, code, name, account_type, currency)
                VALUES (%s, %s, '1000-CASH', 'Cash', 'asset', 'BDT')
                """,
                (account_id, tenant_id),
            )

            def insert_entry(reference, effective_at, sides, *, reversal_of=None):
                journal_id = str(uuid4())
                connection.execute(
                    """
                    INSERT INTO journal_entries
                        (id, tenant_id, reference, description, effective_at, reversal_of)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (journal_id, tenant_id, reference, reference, effective_at, reversal_of),
                )
                for index, side in enumerate(sides, start=1):
                    connection.execute(
                        """
                        INSERT INTO journal_lines
                            (id, tenant_id, journal_entry_id, account_id,
                             line_number, side, amount, currency, memo)
                        VALUES (%s, %s, %s, %s, %s, %s, 25, 'BDT', %s)
                        """,
                        (
                            str(uuid4()), tenant_id, journal_id, account_id,
                            index, side, f"{reference} {side}",
                        ),
                    )
                return journal_id

            standalone_id = insert_entry(
                "JOURNAL-API-POSTED",
                datetime(2026, 12, 1, 4, tzinfo=UTC),
                ("debit", "credit"),
            )
            connection.execute(
                "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
                (tenant_id, standalone_id),
            )

            original_id = insert_entry(
                "JOURNAL-API-ORIGINAL",
                datetime(2026, 12, 2, 4, tzinfo=UTC),
                ("debit", "credit"),
            )
            connection.execute(
                "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
                (tenant_id, original_id),
            )
            reversal_id = insert_entry(
                "JOURNAL-API-REVERSAL",
                datetime(2026, 12, 2, 5, tzinfo=UTC),
                ("credit", "debit"),
                reversal_of=original_id,
            )
            connection.execute(
                "UPDATE journal_entries SET status = 'reversed' WHERE tenant_id = %s AND id = %s",
                (tenant_id, original_id),
            )
            connection.execute(
                "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
                (tenant_id, reversal_id),
            )

            draft_id = insert_entry(
                "JOURNAL-API-DRAFT",
                datetime(2026, 12, 3, 4, tzinfo=UTC),
                ("debit", "credit"),
            )

            listing = get_journal_entries(
                connection, tenant_id=tenant_id, limit=1, offset=0
            )
            assert listing["total"] == 3
            assert len(listing["items"]) == 1
            assert listing["items"][0]["reference"] == "JOURNAL-API-REVERSAL"
            assert listing["items"][0]["debit_total"] == Decimal("25.0000")
            assert listing["items"][0]["credit_total"] == Decimal("25.0000")

            filtered = get_journal_entries(
                connection,
                tenant_id=tenant_id,
                date_from=date(2026, 12, 1),
                date_to=date(2026, 12, 1),
                status="posted",
                currency="BDT",
                reference="POSTED",
            )
            assert filtered["total"] == 1
            assert filtered["items"][0]["reference"] == "JOURNAL-API-POSTED"

            detail = get_journal_entry(
                connection, tenant_id=tenant_id, journal_id=standalone_id
            )
            assert detail["is_balanced"] is True
            assert detail["debit_total"] == Decimal("25.0000")
            assert len(detail["lines"]) == 2
            assert detail["lines"][0]["account_code"] == "1000-CASH"

            with pytest.raises(LookupError, match="not found"):
                get_journal_entry(
                    connection, tenant_id=other_tenant_id, journal_id=standalone_id
                )
            with pytest.raises(LookupError, match="not found"):
                get_journal_entry(
                    connection, tenant_id=tenant_id, journal_id=draft_id
                )
    finally:
        connection.close()



def test_payment_reconciliation_postgres_provider_isolation_and_lease_fencing():
    from decimal import Decimal

    from psycopg_pool import ConnectionPool

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.billing.bkash import BkashToken
    from isp_radius.billing.gateways import VerifiedGatewayEvent
    from isp_radius.billing.payments import record_gateway_risk_review
    from isp_radius.billing.sslcommerz import (
        SSLCommerzTransactionQuery,
        SSLCommerzValidation,
    )
    from isp_radius.persistence.payment_reconciliation_repository import (
        enqueue_payment_reconciliation,
        finish_payment_reconciliation_job,
        lease_payment_reconciliation_jobs,
        recover_expired_payment_reconciliation_leases,
    )
    from isp_radius.security.payment_gateway_credentials import encrypt_gateway_credentials
    from isp_radius.worker.bkash_reconciliation import create_bkash_reconciler
    from isp_radius.worker.payment_reconciliation_dispatcher import (
        PaymentReconciliationWorker,
        ReconciliationWorkerConfig,
    )
    from isp_radius.worker.sslcommerz_reconciliation import create_sslcommerz_reconciler
    from isp_radius.worker.stripe_reconciliation import create_stripe_reconciler

    suffix = uuid4().hex
    tenant_id = str(uuid4())
    operator_id = str(uuid4())
    plan_id = str(uuid4())
    subscriber_id = str(uuid4())
    ssl_account_key = "sslmerchant_" + suffix[:12]
    stripe_account_key = "stripemerch_" + suffix[:12]
    bkash_account_key = "bkashmerch_" + suffix[:12]
    ssl_intent_ids = [str(uuid4()), str(uuid4()), str(uuid4())]
    stripe_intent_id = str(uuid4())
    bkash_intent_id = str(uuid4())
    connection = psycopg.connect(DATABASE_URL)
    first_worker = psycopg.connect(DATABASE_URL)
    second_worker = psycopg.connect(DATABASE_URL)

    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, %s, %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, "Reconciliation Integration", f"recon-{suffix[:16]}"),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (
                    operator_id, f"recon-{suffix}@example.test",
                    hash_subscriber_password("reconciliation-integration-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )
            connection.execute(
                """
                INSERT INTO service_plans (
                    id, tenant_id, code, name, price, currency,
                    billing_period_days, download_bps, upload_bps
                ) VALUES (%s, %s, %s, 'Reconciliation Plan', 500, 'BDT', 30, 50000000, 10000000)
                """,
                (plan_id, tenant_id, f"RECON-{suffix[:12]}"),
            )
            connection.execute(
                """
                INSERT INTO subscribers (id, tenant_id, username, full_name, status, service_plan_id)
                VALUES (%s, %s, %s, 'Reconciliation Subscriber', 'active', %s)
                """,
                (subscriber_id, tenant_id, f"recon-{suffix[:12]}", plan_id),
            )
            connection.execute(
                """
                INSERT INTO subscriber_contact_profiles (
                    tenant_id, subscriber_id, contact_version, ciphertext, nonce,
                    wrapped_data_key, kms_key_version, created_by, updated_by
                ) VALUES (%s, %s, 1, %s, %s, %s, 'integration-contact-kms-v1', %s, %s)
                """,
                (
                    tenant_id, subscriber_id, b"p" * 32, b"n" * 12,
                    b"wrapped-contact-key", operator_id, operator_id,
                ),
            )
            connection.execute("SET LOCAL isp_radius.contact_verification = 'verified'")
            connection.execute(
                """
                UPDATE subscriber_contact_profiles
                   SET email_verified_at = now(), phone_verified_at = now()
                 WHERE tenant_id = %s AND subscriber_id = %s
                """,
                (tenant_id, subscriber_id),
            )

            class _PaymentCredentialKeyProvider:
                def generate_data_key(self):
                    return b"k" * 32, b"wrapped-integration-key", "integration-kms-v1"

                def decrypt_data_key(self, *, wrapped_key, key_version):
                    assert wrapped_key == b"wrapped-integration-key"
                    assert key_version == "integration-kms-v1"
                    return b"k" * 32

            credential_key_provider = _PaymentCredentialKeyProvider()

            def create_gateway_account(provider, account_key):
                connection.execute(
                    """
                    INSERT INTO payment_gateway_accounts (
                        tenant_id, provider, account_key, active_credential_version,
                        status, created_by, updated_by
                    ) VALUES (%s, %s, %s, NULL, 'disabled', %s, %s)
                    """,
                    (tenant_id, provider, account_key, operator_id, operator_id),
                )
                if provider == "sslcommerz":
                    credential_values = {
                        "store_id": "integration-store",
                        "store_passwd": "integration-store-password",
                        "environment": "sandbox",
                    }
                elif provider == "stripe":
                    credential_values = {
                        "secret_key": "sk_test_" + "s" * 24,
                        "webhook_signing_secret": "whsec_" + "w" * 24,
                        "environment": "sandbox",
                    }
                elif provider == "bkash":
                    credential_values = {
                        "app_key": "integration-bkash-app-key",
                        "app_secret": "integration-bkash-app-secret",
                        "username": "integration-bkash-user",
                        "password": "integration-bkash-password",
                        "environment": "sandbox",
                    }
                else:
                    raise AssertionError("unexpected gateway provider")
                encrypted = encrypt_gateway_credentials(
                    credential_values,
                    tenant_id=tenant_id,
                    provider=provider,
                    account_key=account_key,
                    credential_version=1,
                    key_provider=credential_key_provider,
                )
                ciphertext = encrypted.ciphertext
                nonce = encrypted.nonce
                wrapped_key = encrypted.wrapped_data_key
                kms_key_version = encrypted.key_version
                connection.execute(
                    """
                    INSERT INTO payment_gateway_credential_versions (
                        tenant_id, provider, account_key, credential_version,
                        ciphertext, nonce, wrapped_data_key, kms_key_version, created_by
                    ) VALUES (%s, %s, %s, 1, %s, %s, %s, %s, %s)
                    """,
                    (
                        tenant_id, provider, account_key,
                        ciphertext, nonce, wrapped_key, kms_key_version, operator_id,
                    ),
                )
                connection.execute(
                    """
                    UPDATE payment_gateway_accounts
                       SET active_credential_version = 1, status = 'active', updated_at = now()
                     WHERE tenant_id = %s AND provider = %s AND account_key = %s
                    """,
                    (tenant_id, provider, account_key),
                )

            create_gateway_account("sslcommerz", ssl_account_key)
            create_gateway_account("stripe", stripe_account_key)
            create_gateway_account("bkash", bkash_account_key)

            settlement_account_id = str(uuid4())
            customer_credit_account_id = str(uuid4())
            connection.execute(
                """
                INSERT INTO chart_of_accounts (
                    id, tenant_id, code, name, account_type, currency
                ) VALUES
                    (%s, %s, %s, 'Gateway Settlement', 'asset', 'BDT'),
                    (%s, %s, %s, 'Customer Advances', 'liability', 'BDT')
                """,
                (
                    settlement_account_id, tenant_id, f"GW-CLEAR-{suffix[:8]}",
                    customer_credit_account_id, tenant_id, f"GW-CREDIT-{suffix[:8]}",
                ),
            )
            connection.execute(
                """
                INSERT INTO payment_posting_profiles (
                    tenant_id, currency, channel,
                    settlement_account_id, customer_credit_account_id
                ) VALUES (%s, 'BDT', 'gateway', %s, %s)
                """,
                (tenant_id, settlement_account_id, customer_credit_account_id),
            )

            def create_intent(intent_id, provider, account_key, order_reference):
                connection.execute(
                    """
                    INSERT INTO payment_intents (
                        id, tenant_id, subscriber_id, provider, provider_order_reference,
                        amount, currency, status, expires_at, idempotency_key,
                        request_digest, created_by, gateway_account_key
                    ) VALUES (
                        %s, %s, %s, %s, %s, 500.00, 'BDT', 'pending',
                        now() + interval '1 hour', %s, %s, %s, %s
                    )
                    """,
                    (
                        intent_id, tenant_id, subscriber_id, provider, order_reference,
                        f"intent-{intent_id}", "a" * 64, operator_id, account_key,
                    ),
                )

            create_intent(
                ssl_intent_ids[0], "sslcommerz", ssl_account_key, f"SSL-{suffix[:20]}-A",
            )
            create_intent(
                ssl_intent_ids[1], "sslcommerz", ssl_account_key, f"SSL-{suffix[:20]}-B",
            )
            create_intent(
                ssl_intent_ids[2], "sslcommerz", ssl_account_key, f"SSL-{suffix[:20]}-C",
            )
            create_intent(
                stripe_intent_id, "stripe", stripe_account_key, f"STRIPE-{suffix}",
            )
            create_intent(
                bkash_intent_id, "bkash", bkash_account_key, f"BKASH-{suffix[:20]}",
            )
            stripe_session_id = str(uuid4())
            stripe_provider_session_id = "cs_test_" + suffix[:24]
            connection.execute(
                """
                INSERT INTO stripe_checkout_sessions (
                    id, tenant_id, payment_intent_id, gateway_account_key,
                    credential_version, subscriber_contact_version,
                    customer_data_digest, status, provider_session_id,
                    checkout_url, created_by, completed_at
                ) VALUES (
                    %s, %s, %s, %s, 1, 1, %s, 'created', %s, %s, %s, now()
                )
                """,
                (
                    stripe_session_id, tenant_id, stripe_intent_id, stripe_account_key,
                    "c" * 64, stripe_provider_session_id,
                    f"https://checkout.stripe.com/c/pay/{stripe_provider_session_id}",
                    operator_id,
                ),
            )
            bkash_session_id = str(uuid4())
            bkash_provider_payment_id = "PAYMENT-" + suffix[:20]
            connection.execute(
                """
                INSERT INTO bkash_checkout_sessions (
                    id, tenant_id, payment_intent_id, provider,
                    gateway_account_key, credential_version,
                    subscriber_contact_version, customer_data_digest,
                    status, provider_payment_id, checkout_url,
                    created_by, terminal_at
                ) VALUES (
                    %s, %s, %s, 'bkash', %s, 1, 1, %s, 'created', %s, %s, %s, now()
                )
                """,
                (
                    bkash_session_id, tenant_id, bkash_intent_id, bkash_account_key,
                    "d" * 64, bkash_provider_payment_id,
                    f"https://merchantdemo.sandbox.bka.sh/checkout?paymentID={bkash_provider_payment_id}",
                    operator_id,
                ),
            )

            ssl_job_a = enqueue_payment_reconciliation(
                connection, tenant_id=tenant_id, intent_id=ssl_intent_ids[0],
                request_key=f"operator:{suffix}:ssl-a", reason="operator_requested",
            )
            duplicate_ssl_job_a = enqueue_payment_reconciliation(
                connection, tenant_id=tenant_id, intent_id=ssl_intent_ids[0],
                request_key=f"operator:{suffix}:ssl-a", reason="operator_requested",
            )
            ssl_job_b = enqueue_payment_reconciliation(
                connection, tenant_id=tenant_id, intent_id=ssl_intent_ids[1],
                request_key=f"operator:{suffix}:ssl-b", reason="operator_requested",
            )
            stripe_job = enqueue_payment_reconciliation(
                connection, tenant_id=tenant_id, intent_id=stripe_intent_id,
                request_key=f"operator:{suffix}:stripe", reason="operator_requested",
            )
            bkash_job = enqueue_payment_reconciliation(
                connection, tenant_id=tenant_id, intent_id=bkash_intent_id,
                request_key=f"operator:{suffix}:bkash", reason="operator_requested",
            )
            duplicate_bkash_job = enqueue_payment_reconciliation(
                connection, tenant_id=tenant_id, intent_id=bkash_intent_id,
                request_key=f"operator:{suffix}:bkash", reason="operator_requested",
            )
            assert ssl_job_a["id"] == duplicate_ssl_job_a["id"]
            assert bkash_job["id"] == duplicate_bkash_job["id"]

            with pytest.raises(LookupError, match="not found"):
                enqueue_payment_reconciliation(
                    connection, tenant_id=str(uuid4()), intent_id=ssl_intent_ids[0],
                    request_key=f"cross-tenant:{suffix}", reason="operator_requested",
                )

        with first_worker.transaction():
            first_batch = lease_payment_reconciliation_jobs(
                first_worker, worker_id=str(uuid4()), providers=("sslcommerz",),
                limit=1, lease_seconds=60,
            )
            assert len(first_batch) == 1
            with second_worker.transaction():
                second_batch = lease_payment_reconciliation_jobs(
                    second_worker, worker_id=str(uuid4()), providers=("sslcommerz",),
                    limit=1, lease_seconds=60,
                )
                assert len(second_batch) == 1

        assert first_batch[0]["id"] != second_batch[0]["id"]
        assert {first_batch[0]["provider"], second_batch[0]["provider"]} == {"sslcommerz"}
        assert {first_batch[0]["id"], second_batch[0]["id"]} == {
            ssl_job_a["id"], ssl_job_b["id"],
        }

        with connection.transaction():
            stripe_status = connection.execute(
                """
                SELECT status FROM payment_gateway_reconciliation_jobs
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, stripe_job["id"]),
            ).fetchone()
            assert stripe_status[0] == "queued"
            bkash_status = connection.execute(
                """
                SELECT status FROM payment_gateway_reconciliation_jobs
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, bkash_job["id"]),
            ).fetchone()
            assert bkash_status[0] == "queued"
            connection.execute(
                """
                UPDATE payment_gateway_reconciliation_jobs
                   SET lease_expires_at = now() - interval '1 second'
                 WHERE tenant_id = %s AND id IN (%s, %s)
                """,
                (tenant_id, first_batch[0]["id"], second_batch[0]["id"]),
            )
            assert recover_expired_payment_reconciliation_leases(
                connection, providers=("sslcommerz",),
            ) == 2
            statuses = connection.execute(
                """
                SELECT status FROM payment_gateway_reconciliation_jobs
                 WHERE tenant_id = %s AND id IN (%s, %s)
                """,
                (tenant_id, first_batch[0]["id"], second_batch[0]["id"]),
            ).fetchall()
            assert {row[0] for row in statuses} == {"retry_wait"}

        with first_worker.transaction():
            stripe_batch = lease_payment_reconciliation_jobs(
                first_worker, worker_id=str(uuid4()), providers=("stripe",),
                limit=1, lease_seconds=60,
            )
        assert len(stripe_batch) == 1
        assert stripe_batch[0]["id"] == stripe_job["id"]

        with connection.transaction():
            connection.execute(
                """
                UPDATE payment_gateway_reconciliation_jobs
                   SET lease_expires_at = now() - interval '1 second'
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, stripe_job["id"]),
            )
            assert recover_expired_payment_reconciliation_leases(
                connection, providers=("sslcommerz",),
            ) == 0
            stripe_state = connection.execute(
                """
                SELECT status FROM payment_gateway_reconciliation_jobs
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, stripe_job["id"]),
            ).fetchone()
            assert stripe_state[0] == "leased"
            assert recover_expired_payment_reconciliation_leases(
                connection, providers=("stripe",),
            ) == 1
            connection.execute(
                """
                UPDATE payment_gateway_reconciliation_jobs
                   SET available_at = now()
                 WHERE tenant_id = %s AND id = %s AND status = 'retry_wait'
                """,
                (tenant_id, stripe_job["id"]),
            )

        with first_worker.transaction():
            reclaimed_stripe = lease_payment_reconciliation_jobs(
                first_worker, worker_id=str(uuid4()), providers=("stripe",),
                limit=1, lease_seconds=60,
            )
        assert len(reclaimed_stripe) == 1
        assert reclaimed_stripe[0]["lease_generation"] == stripe_batch[0]["lease_generation"] + 1

        with connection.transaction():
            assert finish_payment_reconciliation_job(
                connection, job=stripe_batch[0], outcome="confirmed",
            ) is False

        with first_worker.transaction():
            bkash_batch = lease_payment_reconciliation_jobs(
                first_worker, worker_id=str(uuid4()), providers=("bkash",),
                limit=1, lease_seconds=60,
            )
        assert len(bkash_batch) == 1
        assert bkash_batch[0]["id"] == bkash_job["id"]
        with connection.transaction():
            connection.execute(
                """
                UPDATE payment_gateway_reconciliation_jobs
                   SET lease_expires_at = now() - interval '1 second'
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, bkash_job["id"]),
            )
            assert recover_expired_payment_reconciliation_leases(
                connection, providers=("stripe",),
            ) == 0
            assert recover_expired_payment_reconciliation_leases(
                connection, providers=("bkash",),
            ) == 1
            connection.execute(
                """
                UPDATE payment_gateway_reconciliation_jobs
                   SET available_at = now()
                 WHERE tenant_id = %s AND id = %s AND status = 'retry_wait'
                """,
                (tenant_id, bkash_job["id"]),
            )
        with first_worker.transaction():
            reclaimed_bkash = lease_payment_reconciliation_jobs(
                first_worker, worker_id=str(uuid4()), providers=("bkash",),
                limit=1, lease_seconds=60,
            )
        assert len(reclaimed_bkash) == 1
        assert reclaimed_bkash[0]["lease_generation"] == bkash_batch[0]["lease_generation"] + 1
        with connection.transaction():
            assert finish_payment_reconciliation_job(
                connection, job=bkash_batch[0], outcome="confirmed",
            ) is False

        occurred_at = datetime.now(UTC)
        validation_id = f"validation-{suffix}"
        transaction_id = f"bank-transaction-{suffix}"
        evidence_digest = "b" * 64
        risk_evidence = {
            "tenant_id": tenant_id,
            "provider": "sslcommerz",
            "gateway_account_key": ssl_account_key,
            "provider_order_reference": f"SSL-{suffix[:20]}-A",
            "provider_validation_id": validation_id,
            "external_transaction_id": transaction_id,
            "amount": Decimal("500.00"),
            "currency": "BDT",
            "occurred_at": occurred_at,
            "payload_digest": evidence_digest,
        }
        with connection.transaction():
            first_review = record_gateway_risk_review(connection, **risk_evidence)
        with connection.transaction():
            duplicate_review = record_gateway_risk_review(connection, **risk_evidence)
        assert first_review["duplicate"] is False
        assert duplicate_review["duplicate"] is True
        assert duplicate_review["risk_review_id"] == first_review["risk_review_id"]

        with pytest.raises(ValueError, match="different evidence"), connection.transaction():
            record_gateway_risk_review(
                connection, **{**risk_evidence, "payload_digest": "c" * 64},
            )

        with connection.transaction():
            review = connection.execute(
                """
                SELECT status, payload_digest
                  FROM payment_gateway_risk_reviews
                 WHERE tenant_id = %s AND provider = 'sslcommerz'
                   AND gateway_account_key = %s AND provider_validation_id = %s
                """,
                (tenant_id, ssl_account_key, validation_id),
            ).fetchone()
            assert review == ("pending", evidence_digest)
            payment_count = connection.execute(
                """
                SELECT count(*) FROM payments
                 WHERE tenant_id = %s AND payment_intent_id = %s
                """,
                (tenant_id, ssl_intent_ids[0]),
            ).fetchone()[0]
            intent_status = connection.execute(
                """
                SELECT status FROM payment_intents
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, ssl_intent_ids[0]),
            ).fetchone()[0]
            assert payment_count == 0
            assert intent_status == "pending"

        pool = ConnectionPool(
            conninfo=DATABASE_URL, min_size=1, max_size=2, timeout=5, open=False,
        )
        pool.open(wait=True, timeout=10)
        try:
            def make_sslcommerz_client(
                order_reference, validation_id, bank_transaction_id, risk_level,
            ):
                transaction_at = datetime.now(UTC).isoformat()

                class _SSLCommerzIntegrationClient:
                    def query_transaction(self, *, transaction_id):
                        assert transaction_id == order_reference
                        return [
                            SSLCommerzTransactionQuery(
                                transaction_id=transaction_id,
                                status="VALID",
                                validation_id=validation_id,
                            )
                        ]

                    def validate_notification(self, *, notification):
                        assert notification["tran_id"] == order_reference
                        assert notification["val_id"] == validation_id
                        return SSLCommerzValidation(
                            validation_id=validation_id,
                            transaction_id=order_reference,
                            bank_transaction_id=bank_transaction_id,
                            status="VALID",
                            amount=Decimal("500.00"),
                            currency="BDT",
                            risk_level=risk_level,
                            transaction_at=transaction_at,
                        )

                return _SSLCommerzIntegrationClient()

            def make_reconciler(client):
                return create_sslcommerz_reconciler(
                    pool=pool,
                    credential_key_provider_factory=lambda: credential_key_provider,
                    client_factory=lambda credentials: client,
                )

            stripe_event = VerifiedGatewayEvent(
                event_id=f"stripe-reconciliation-{suffix}",
                order_reference=f"STRIPE-{suffix}",
                external_transaction_id=f"pi_{suffix[:24]}",
                status="confirmed",
                amount=Decimal("500.00"),
                currency="BDT",
                occurred_at=datetime.now(UTC),
                payload_digest="e" * 64,
            )

            class _StripeReconciliationClient:
                def reconcile_checkout_session(self, *, session_id, intent):
                    assert session_id == stripe_provider_session_id
                    assert intent.intent_id == stripe_intent_id
                    return stripe_event

            stripe_reconciler = create_stripe_reconciler(
                pool=pool,
                credential_key_provider_factory=lambda: credential_key_provider,
                client_factory=lambda credentials: _StripeReconciliationClient(),
            )
            stripe_reconciliation_job = {
                "provider": "stripe",
                "tenant_id": tenant_id,
                "intent_id": stripe_intent_id,
                "account_key": stripe_account_key,
            }
            stripe_reconciliation_result = stripe_reconciler(stripe_reconciliation_job)
            stripe_duplicate_result = stripe_reconciler(stripe_reconciliation_job)
            assert stripe_reconciliation_result["outcome"] == "confirmed"
            assert stripe_duplicate_result["outcome"] == "confirmed"

            bkash_event = VerifiedGatewayEvent(
                event_id=f"bkash-reconciliation-{suffix}",
                order_reference=f"BKASH-{suffix[:20]}",
                external_transaction_id=f"TRX-{suffix[:24]}",
                status="confirmed",
                amount=Decimal("500.00"),
                currency="BDT",
                occurred_at=datetime.now(UTC),
                payload_digest="f" * 64,
            )

            class _BkashReconciliationClient:
                def grant_token(self):
                    now = datetime.now(UTC)
                    return BkashToken(
                        id_token="integration-bkash-access-token-12345",
                        refresh_token="integration-bkash-refresh-token-12345",
                        expires_at=now + timedelta(hours=1),
                        refresh_expires_at=now + timedelta(days=28),
                    )

                def query_payment(self, *, token, payment_id):
                    assert token.id_token == "integration-bkash-access-token-12345"
                    assert payment_id == bkash_provider_payment_id
                    return {"transactionStatus": "Completed"}

                def reconcile_completed_payment(
                    self, *, payment_id, provider_status, intent,
                ):
                    assert payment_id == bkash_provider_payment_id
                    assert provider_status["transactionStatus"] == "Completed"
                    assert intent.intent_id == bkash_intent_id
                    return bkash_event

            bkash_client = _BkashReconciliationClient()
            bkash_reconciler = create_bkash_reconciler(
                pool=pool,
                credential_key_provider_factory=lambda: credential_key_provider,
                client_factory=lambda credentials: bkash_client,
            )
            bkash_reconciliation_job = {
                "provider": "bkash",
                "tenant_id": tenant_id,
                "intent_id": bkash_intent_id,
                "account_key": bkash_account_key,
            }
            bkash_reconciliation_result = bkash_reconciler(bkash_reconciliation_job)
            bkash_duplicate_result = bkash_reconciler(bkash_reconciliation_job)
            assert bkash_reconciliation_result["outcome"] == "confirmed"
            assert bkash_duplicate_result["outcome"] == "confirmed"

            with pool.connection() as pooled_connection:
                for provider, intent_id in (
                    ("stripe", stripe_intent_id),
                    ("bkash", bkash_intent_id),
                ):
                    posted_count = pooled_connection.execute(
                        """
                        SELECT count(*)
                          FROM payments
                         WHERE tenant_id = %s AND provider = %s AND payment_intent_id = %s
                        """,
                        (tenant_id, provider, intent_id),
                    ).fetchone()[0]
                    assert posted_count == 1
                    intent_state = pooled_connection.execute(
                        """
                        SELECT status, payment_id FROM payment_intents
                         WHERE tenant_id = %s AND id = %s
                        """,
                        (tenant_id, intent_id),
                    ).fetchone()
                    assert intent_state[0] == "confirmed"
                    assert intent_state[1] is not None
                completed_bkash_session = pooled_connection.execute(
                    """
                    SELECT status FROM bkash_checkout_sessions
                     WHERE tenant_id = %s AND id = %s
                    """,
                    (tenant_id, bkash_session_id),
                ).fetchone()
                assert completed_bkash_session == ("completed",)

            adapter_validation_id = f"adapter-validation-{suffix}"
            adapter_transaction_id = f"adapter-bank-transaction-{suffix}"
            risk_client = make_sslcommerz_client(
                f"SSL-{suffix[:20]}-B",
                adapter_validation_id,
                adapter_transaction_id,
                1,
            )
            risk_reconciler = make_reconciler(risk_client)
            risk_job = {
                "tenant_id": tenant_id,
                "intent_id": ssl_intent_ids[1],
                "provider": "sslcommerz",
                "account_key": ssl_account_key,
            }
            first_adapter_result = risk_reconciler(risk_job)
            duplicate_adapter_result = risk_reconciler(risk_job)
            assert first_adapter_result["outcome"] == "review_required"
            assert first_adapter_result["error_code"] == "provider_risk_review_required"
            assert duplicate_adapter_result["outcome"] == "review_required"

            payment_validation_id = f"adapter-payment-validation-{suffix}"
            payment_transaction_id = f"adapter-payment-transaction-{suffix}"
            payment_client = make_sslcommerz_client(
                f"SSL-{suffix[:20]}-C",
                payment_validation_id,
                payment_transaction_id,
                0,
            )
            payment_reconciler = make_reconciler(payment_client)
            payment_job = {
                "tenant_id": tenant_id,
                "intent_id": ssl_intent_ids[2],
                "provider": "sslcommerz",
                "account_key": ssl_account_key,
            }
            payment_result = payment_reconciler(payment_job)
            duplicate_payment_result = payment_reconciler(payment_job)
            assert payment_result["outcome"] == "confirmed"
            assert duplicate_payment_result["outcome"] == "confirmed"

            with pool.connection() as pooled_connection:
                adapter_review = pooled_connection.execute(
                    """
                    SELECT status, payload_digest
                      FROM payment_gateway_risk_reviews
                     WHERE tenant_id = %s AND provider = 'sslcommerz'
                       AND gateway_account_key = %s AND provider_validation_id = %s
                    """,
                    (tenant_id, ssl_account_key, adapter_validation_id),
                ).fetchone()
                assert adapter_review is not None
                assert adapter_review[0] == "pending"
                adapter_risk_payment_count = pooled_connection.execute(
                    """
                    SELECT count(*) FROM payments
                     WHERE tenant_id = %s AND payment_intent_id = %s
                    """,
                    (tenant_id, ssl_intent_ids[1]),
                ).fetchone()[0]
                assert adapter_risk_payment_count == 0

                payment_rows = pooled_connection.execute(
                    """
                    SELECT id, journal_entry_id FROM payments
                     WHERE tenant_id = %s AND payment_intent_id = %s
                    """,
                    (tenant_id, ssl_intent_ids[2]),
                ).fetchall()
                assert len(payment_rows) == 1
                journal_status = pooled_connection.execute(
                    """
                    SELECT status FROM journal_entries
                     WHERE tenant_id = %s AND id = %s
                    """,
                    (tenant_id, payment_rows[0][1]),
                ).fetchone()
                assert journal_status == ("posted",)
                confirmed_intent = pooled_connection.execute(
                    """
                    SELECT status, payment_id FROM payment_intents
                     WHERE tenant_id = %s AND id = %s
                    """,
                    (tenant_id, ssl_intent_ids[2]),
                ).fetchone()
                assert confirmed_intent == ("confirmed", payment_rows[0][0])

            with pool.connection() as pooled_connection, pooled_connection.transaction():
                pooled_connection.execute(
                    """
                    UPDATE payment_gateway_reconciliation_jobs
                       SET available_at = now()
                     WHERE tenant_id = %s AND id IN (%s, %s)
                       AND status = 'retry_wait'
                    """,
                    (tenant_id, ssl_job_a["id"], ssl_job_b["id"]),
                )
                pooled_connection.execute(
                    """
                    UPDATE payment_gateway_reconciliation_jobs
                       SET lease_expires_at = now() - interval '1 second'
                     WHERE tenant_id = %s AND id = %s AND status = 'leased'
                    """,
                    (tenant_id, stripe_job["id"]),
                )

            dispatched_providers = []

            def pending_sslcommerz_adapter(job):
                dispatched_providers.append(job["provider"])
                return {"outcome": "pending", "error_code": "integration_pending"}

            worker = PaymentReconciliationWorker(
                pool=pool,
                config=ReconciliationWorkerConfig(
                    database_url=DATABASE_URL,
                    batch_size=10,
                    lease_seconds=60,
                ),
                reconcilers={"sslcommerz": pending_sslcommerz_adapter},
            )
            assert worker.run_cycle() == 2
            assert dispatched_providers == ["sslcommerz", "sslcommerz"]

            with pool.connection() as pooled_connection:
                worker_ssl_states = pooled_connection.execute(
                    """
                    SELECT status FROM payment_gateway_reconciliation_jobs
                     WHERE tenant_id = %s AND id IN (%s, %s)
                    """,
                    (tenant_id, ssl_job_a["id"], ssl_job_b["id"]),
                ).fetchall()
                assert {row[0] for row in worker_ssl_states} == {"retry_wait"}
                untouched_stripe_state = pooled_connection.execute(
                    """
                    SELECT status, lease_generation
                      FROM payment_gateway_reconciliation_jobs
                     WHERE tenant_id = %s AND id = %s
                    """,
                    (tenant_id, stripe_job["id"]),
                ).fetchone()
                assert untouched_stripe_state == ("leased", reclaimed_stripe[0]["lease_generation"])
                untouched_bkash_state = pooled_connection.execute(
                    """
                    SELECT status, lease_generation
                      FROM payment_gateway_reconciliation_jobs
                     WHERE tenant_id = %s AND id = %s
                    """,
                    (tenant_id, bkash_job["id"]),
                ).fetchone()
                assert untouched_bkash_state == ("leased", reclaimed_bkash[0]["lease_generation"])
        finally:
            pool.close()
    finally:
        second_worker.close()
        first_worker.close()
        connection.close()


def test_bkash_token_refresh_is_serialized_across_postgres_sessions():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from isp_radius.aaa.authentication import hash_subscriber_password
    from isp_radius.billing.bkash import BkashToken
    from isp_radius.persistence.bkash_checkout_repository import get_bkash_access_token
    from isp_radius.persistence.payment_gateway_credentials_repository import (
        create_or_rotate_payment_gateway_credentials,
        get_next_payment_gateway_credential_version,
    )
    from isp_radius.security.payment_gateway_credentials import encrypt_gateway_credentials

    class _KeyProvider:
        def generate_data_key(self):
            return b"z" * 32, b"wrapped-bkash-concurrency-key", "test-bkash-concurrency-kms"

        def decrypt_data_key(self, *, wrapped_key, key_version):
            assert wrapped_key == b"wrapped-bkash-concurrency-key"
            assert key_version == "test-bkash-concurrency-kms"
            return b"z" * 32

    class _SeedTokenClient:
        def grant_token(self):
            now = datetime.now(UTC)
            return BkashToken(
                id_token="seed-access-token-0123456789",
                refresh_token="seed-refresh-token-0123456789",
                expires_at=now + timedelta(hours=1),
                refresh_expires_at=now + timedelta(days=28),
            )

        def refresh_token(self, _refresh_token):
            raise AssertionError("initial token setup must use grant")

    class _BlockingRefreshClient:
        def __init__(self):
            self.refreshes = 0

        def refresh_token(self, _refresh_token):
            self.refreshes += 1
            refresh_started.set()
            if not allow_refresh.wait(timeout=15):
                raise TimeoutError("test did not release bKash token refresh")
            now = datetime.now(UTC)
            return BkashToken(
                id_token="concurrent-access-token-0123456789",
                refresh_token="concurrent-refresh-token-0123456789",
                expires_at=now + timedelta(hours=1),
                refresh_expires_at=now + timedelta(days=28),
            )

        def grant_token(self):
            raise AssertionError("concurrent refresh must not fall back to grant")

    class _NoRefreshExpectedClient:
        def refresh_token(self, _refresh_token):
            raise AssertionError("second worker must reuse the first worker's token")

        def grant_token(self):
            raise AssertionError("second worker must reuse the first worker's token")

    tenant_id = str(uuid4())
    operator_id = str(uuid4())
    account_key = f"bkash-{uuid4().hex[:12]}"
    key_provider = _KeyProvider()
    connection = psycopg.connect(DATABASE_URL)
    second_connection = None
    try:
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO tenants (id, name, slug, default_currency, timezone)
                VALUES (%s, 'bKash Concurrency Tenant', %s, 'BDT', 'Asia/Dhaka')
                """,
                (tenant_id, f"bkash-concurrency-{tenant_id[:8]}"),
            )
            connection.execute(
                """
                INSERT INTO operator_users (id, email, password_hash)
                VALUES (%s, %s, %s)
                """,
                (
                    operator_id, f"bkash-concurrency-{operator_id[:8]}@example.test",
                    hash_subscriber_password("bkash-concurrency-password"),
                ),
            )
            connection.execute(
                """
                INSERT INTO operator_tenant_memberships (tenant_id, user_id, role)
                VALUES (%s, %s, 'billing')
                """,
                (tenant_id, operator_id),
            )
            version = get_next_payment_gateway_credential_version(
                connection, tenant_id=tenant_id, provider="bkash", account_key=account_key,
            )
            encrypted = encrypt_gateway_credentials(
                {
                    "app_key": "bkash-concurrency-app-key",
                    "app_secret": "bkash-concurrency-app-secret",
                    "username": "bkash-concurrency-user",
                    "password": "bkash-concurrency-password",
                    "environment": "sandbox",
                },
                tenant_id=tenant_id, provider="bkash", account_key=account_key,
                credential_version=version, key_provider=key_provider,
            )
            create_or_rotate_payment_gateway_credentials(
                connection, tenant_id=tenant_id, actor_user_id=operator_id,
                provider="bkash", account_key=account_key,
                credential_version=version, encrypted=encrypted,
            )

        account = {
            "tenant_id": tenant_id,
            "account_key": account_key,
            "credential_version": version,
        }
        with connection.transaction():
            connection.execute(
                """
                INSERT INTO bkash_token_cache (
                    tenant_id, gateway_account_key, credential_version,
                    lease_id, lease_expires_at
                ) VALUES (%s, %s, %s, %s, now() + interval '1 minute')
                """,
                (tenant_id, account_key, version, str(uuid4())),
            )
        get_bkash_access_token(
            connection, account=account, credentials=object(),
            client=_SeedTokenClient(), key_provider=key_provider,
        )
        with connection.transaction():
            connection.execute(
                """
                UPDATE bkash_token_cache
                   SET access_expires_at = now() - interval '2 minutes'
                 WHERE tenant_id = %s AND gateway_account_key = %s
                   AND credential_version = %s
                """,
                (tenant_id, account_key, version),
            )

        second_connection = psycopg.connect(DATABASE_URL)
        refresh_started = Event()
        allow_refresh = Event()
        blocking_client = _BlockingRefreshClient()
        lock_key = f"bkash-token:{tenant_id}:{account_key}:{version}"
        with ThreadPoolExecutor(max_workers=2) as executor:
            first_future = executor.submit(
                get_bkash_access_token,
                connection,
                account=account,
                credentials=object(),
                client=blocking_client,
                key_provider=key_provider,
            )
            assert refresh_started.wait(timeout=10)
            with second_connection.transaction():
                lock_available = second_connection.execute(
                    "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))",
                    (lock_key,),
                ).fetchone()[0]
            assert lock_available is False
            second_future = executor.submit(
                get_bkash_access_token,
                second_connection,
                account=account,
                credentials=object(),
                client=_NoRefreshExpectedClient(),
                key_provider=key_provider,
            )
            allow_refresh.set()
            first_token = first_future.result(timeout=25)
            second_token = second_future.result(timeout=25)
        assert blocking_client.refreshes == 1
        assert first_token.id_token == second_token.id_token
        assert first_token.id_token == "concurrent-access-token-0123456789"
    finally:
        if second_connection is not None:
            second_connection.close()
        connection.close()
