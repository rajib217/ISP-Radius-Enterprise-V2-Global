from uuid import uuid4

import pytest
from cryptography.exceptions import InvalidTag

from isp_radius.security.subscriber_contacts import (
    decrypt_subscriber_contact_profile,
    encrypt_subscriber_contact_profile,
    mask_email,
    mask_phone,
    normalize_email,
    normalize_phone,
)


class FakeContactKeyProvider:
    def generate_data_key(self):
        return b"k" * 32, b"wrapped-contact-key", "contact-kms-v1"

    def decrypt_data_key(self, *, wrapped_key, key_version):
        assert wrapped_key == b"wrapped-contact-key"
        assert key_version == "contact-kms-v1"
        return b"k" * 32


def test_subscriber_contact_profile_encrypts_and_decrypts_with_tenant_binding():
    tenant_id = str(uuid4())
    subscriber_id = str(uuid4())
    provider = FakeContactKeyProvider()
    encrypted = encrypt_subscriber_contact_profile(
        {"email": " Customer@Example.com ", "phone": "+880 1700-000-000"},
        tenant_id=tenant_id,
        subscriber_id=subscriber_id,
        contact_version=1,
        key_provider=provider,
    )

    assert b"customer@example.com" not in encrypted.ciphertext
    assert b"+880170000000" not in encrypted.ciphertext
    assert decrypt_subscriber_contact_profile(
        encrypted,
        tenant_id=tenant_id,
        subscriber_id=subscriber_id,
        contact_version=1,
        key_provider=provider,
    ) == {"email": "customer@example.com", "phone": "+880170000000"}

    with pytest.raises(ValueError, match="authentication failed"):
        decrypt_subscriber_contact_profile(
            encrypted,
            tenant_id=str(uuid4()),
            subscriber_id=subscriber_id,
            contact_version=1,
            key_provider=provider,
        )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (" USER@Example.COM ", "user@example.com"),
        ("user+tag@example.co.uk", "user+tag@example.co.uk"),
    ],
)
def test_subscriber_email_normalization(value, expected):
    assert normalize_email(value) == expected


@pytest.mark.parametrize("value", ["missing-at.example.com", "user@localhost", "two@@example.com"])
def test_subscriber_email_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        normalize_email(value)


def test_subscriber_phone_normalization_and_masking():
    assert normalize_phone("+880 1700-000-000") == "+880170000000"
    assert mask_email("customer@example.com") == "c***@example.com"
    assert mask_phone("+8801700000000") == "***0000"


def test_subscriber_phone_rejects_invalid_values():
    with pytest.raises(ValueError):
        normalize_phone("call-me")
