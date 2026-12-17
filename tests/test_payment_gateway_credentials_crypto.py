from __future__ import annotations

import pytest

from isp_radius.security.payment_gateway_credentials import (
    EncryptedGatewayCredentials,
    decrypt_gateway_credentials,
    encrypt_gateway_credentials,
)


class _KeyProvider:
    def __init__(self):
        self.key = b"k" * 32
        self.wrapped = b"wrapped-test-key"

    def generate_data_key(self):
        return self.key, self.wrapped, "kms-key-version-1"

    def decrypt_data_key(self, *, wrapped_key: bytes, key_version: str):
        assert wrapped_key == self.wrapped
        assert key_version == "kms-key-version-1"
        return self.key


TENANT = "00000000-0000-4000-8000-000000000001"
PROVIDER = "testgateway"
ACCOUNT = "tenant-a-merchant"


def _encrypt():
    provider = _KeyProvider()
    encrypted = encrypt_gateway_credentials(
        {"merchant_id": "merchant-123", "secret_key": "secret-value"},
        tenant_id=TENANT,
        provider=PROVIDER,
        account_key=ACCOUNT,
        credential_version=1,
        key_provider=provider,
    )
    return provider, encrypted


def test_gateway_credentials_round_trip_with_identity_bound_aad():
    provider, encrypted = _encrypt()
    assert decrypt_gateway_credentials(
        encrypted,
        tenant_id=TENANT,
        provider=PROVIDER,
        account_key=ACCOUNT,
        credential_version=1,
        key_provider=provider,
    ) == {"merchant_id": "merchant-123", "secret_key": "secret-value"}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tenant_id", "00000000-0000-4000-8000-000000000002"),
        ("provider", "othergateway"),
        ("account_key", "tenant-b-merchant"),
        ("credential_version", 2),
    ],
)
def test_gateway_credentials_cannot_be_decrypted_under_another_identity(field, value):
    provider, encrypted = _encrypt()
    identity = {
        "tenant_id": TENANT,
        "provider": PROVIDER,
        "account_key": ACCOUNT,
        "credential_version": 1,
    }
    identity[field] = value
    with pytest.raises(ValueError, match="authentication failed"):
        decrypt_gateway_credentials(encrypted, **identity, key_provider=provider)


def test_gateway_credentials_rejects_ciphertext_tampering():
    provider, encrypted = _encrypt()
    tampered = EncryptedGatewayCredentials(
        ciphertext=encrypted.ciphertext[:-1] + bytes([encrypted.ciphertext[-1] ^ 1]),
        nonce=encrypted.nonce,
        wrapped_data_key=encrypted.wrapped_data_key,
        key_version=encrypted.key_version,
    )
    with pytest.raises(ValueError, match="authentication failed"):
        decrypt_gateway_credentials(
            tampered,
            tenant_id=TENANT,
            provider=PROVIDER,
            account_key=ACCOUNT,
            credential_version=1,
            key_provider=provider,
        )


@pytest.mark.parametrize(
    "credentials",
    [
        None,
        {},
        {"bad-name": "secret"},
        {"secret_key": ""},
        {"secret_key": " secret-with-padding "},
        {"secret_key": 123},
        {"secret_key": "x" * 4097},
    ],
)
def test_gateway_credentials_rejects_invalid_bundles(credentials):
    with pytest.raises(ValueError):
        encrypt_gateway_credentials(
            credentials,
            tenant_id=TENANT,
            provider=PROVIDER,
            account_key=ACCOUNT,
            credential_version=1,
            key_provider=_KeyProvider(),
        )


def test_gateway_credentials_rejects_invalid_identity():
    with pytest.raises(ValueError, match="payment account key"):
        encrypt_gateway_credentials(
            {"secret_key": "secret"},
            tenant_id=TENANT,
            provider=PROVIDER,
            account_key="short",
            credential_version=1,
            key_provider=_KeyProvider(),
        )
    with pytest.raises(ValueError, match="credential version"):
        encrypt_gateway_credentials(
            {"secret_key": "secret"},
            tenant_id=TENANT,
            provider=PROVIDER,
            account_key=ACCOUNT,
            credential_version=True,
            key_provider=_KeyProvider(),
        )


def test_payment_credential_kms_provider_uses_separate_encryption_context():
    from isp_radius.security.aws_kms import AwsKmsPaymentCredentialKeyProvider

    class _KmsClient:
        def __init__(self):
            self.generate_args = None
            self.decrypt_args = None

        def generate_data_key(self, **kwargs):
            self.generate_args = kwargs
            return {
                "Plaintext": b"k" * 32,
                "CiphertextBlob": b"wrapped",
                "KeyId": "arn:aws:kms:region:account:key/payment",
            }

        def decrypt(self, **kwargs):
            self.decrypt_args = kwargs
            return {"Plaintext": b"k" * 32}

    client = _KmsClient()
    kms = AwsKmsPaymentCredentialKeyProvider(client, key_id="payment-key")
    plaintext, wrapped, key_version = kms.generate_data_key()
    assert (plaintext, wrapped) == (b"k" * 32, b"wrapped")
    assert client.generate_args["EncryptionContext"] == {
        "application": "isp-radius-enterprise",
        "purpose": "payment-gateway-credentials",
        "schema": "v1",
    }
    assert kms.decrypt_data_key(
        wrapped_key=wrapped, key_version=key_version
    ) == b"k" * 32
    assert client.decrypt_args["EncryptionContext"]["purpose"] == "payment-gateway-credentials"
