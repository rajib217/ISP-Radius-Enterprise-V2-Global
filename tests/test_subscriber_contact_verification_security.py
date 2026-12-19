from uuid import uuid4

import pytest

from isp_radius.security.subscriber_contacts import (
    decrypt_contact_verification_code,
    encrypt_contact_verification_code,
    hash_contact_verification_code,
    verify_contact_verification_code,
)


class FakeContactKeyProvider:
    def generate_data_key(self):
        return b"v" * 32, b"wrapped-verification-key", "verification-kms-v1"

    def decrypt_data_key(self, *, wrapped_key, key_version):
        assert wrapped_key == b"wrapped-verification-key"
        assert key_version == "verification-kms-v1"
        return b"v" * 32


def test_verification_code_is_encrypted_and_bound_to_challenge_identity():
    tenant_id = str(uuid4())
    subscriber_id = str(uuid4())
    challenge_id = str(uuid4())
    provider = FakeContactKeyProvider()
    encrypted = encrypt_contact_verification_code(
        "12345678", tenant_id=tenant_id, subscriber_id=subscriber_id,
        challenge_id=challenge_id, channel="email", contact_version=2,
        key_provider=provider,
    )
    assert b"12345678" not in encrypted.ciphertext
    assert decrypt_contact_verification_code(
        encrypted, tenant_id=tenant_id, subscriber_id=subscriber_id,
        challenge_id=challenge_id, channel="email", contact_version=2,
        key_provider=provider,
    ) == "12345678"

    with pytest.raises(ValueError, match="authentication failed"):
        decrypt_contact_verification_code(
            encrypted, tenant_id=tenant_id, subscriber_id=subscriber_id,
            challenge_id=str(uuid4()), channel="email", contact_version=2,
            key_provider=provider,
        )


def test_verification_code_digest_is_peppered_and_bound_to_channel_and_version():
    tenant_id = str(uuid4())
    subscriber_id = str(uuid4())
    challenge_id = str(uuid4())
    pepper = b"p" * 32
    digest = hash_contact_verification_code(
        "12345678", pepper=pepper, tenant_id=tenant_id,
        subscriber_id=subscriber_id, challenge_id=challenge_id,
        channel="phone", contact_version=7,
    )
    assert verify_contact_verification_code(
        "12345678", expected_digest=digest, pepper=pepper,
        tenant_id=tenant_id, subscriber_id=subscriber_id,
        challenge_id=challenge_id, channel="phone", contact_version=7,
    )
    assert not verify_contact_verification_code(
        "12345678", expected_digest=digest, pepper=pepper,
        tenant_id=tenant_id, subscriber_id=subscriber_id,
        challenge_id=challenge_id, channel="email", contact_version=7,
    )
    assert not verify_contact_verification_code(
        "00000000", expected_digest=digest, pepper=pepper,
        tenant_id=tenant_id, subscriber_id=subscriber_id,
        challenge_id=challenge_id, channel="phone", contact_version=7,
    )


def test_verification_code_requires_eight_digits_and_strong_pepper():
    tenant_id = str(uuid4())
    subscriber_id = str(uuid4())
    challenge_id = str(uuid4())
    with pytest.raises(ValueError, match="eight digits"):
        hash_contact_verification_code(
            "1234", pepper=b"p" * 32, tenant_id=tenant_id,
            subscriber_id=subscriber_id, challenge_id=challenge_id,
            channel="email", contact_version=1,
        )
    with pytest.raises(ValueError, match="at least 32 bytes"):
        hash_contact_verification_code(
            "12345678", pepper=b"weak", tenant_id=tenant_id,
            subscriber_id=subscriber_id, challenge_id=challenge_id,
            channel="email", contact_version=1,
        )
