"""AWS KMS envelope-encryption adapter for operator TOTP secrets."""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Any, ClassVar


class AwsKmsDataKeyProvider:
    """Generate and unwrap AES-256 data keys using an AWS KMS customer key."""

    _ENCRYPTION_CONTEXT: ClassVar[dict[str, str]] = {
        "application": "isp-radius-enterprise",
        "purpose": "operator-totp",
        "schema": "v1",
    }

    def __init__(self, client: Any, *, key_id: str) -> None:
        if not key_id or len(key_id) > 2048:
            raise ValueError("A valid AWS KMS key ID or ARN is required")
        self._client = client
        self._key_id = key_id

    @classmethod
    def from_environment(cls) -> AwsKmsDataKeyProvider:
        key_id = os.environ.get("OPERATOR_TOTP_KMS_KEY_ID", "").strip()
        if not key_id:
            raise RuntimeError("OPERATOR_TOTP_KMS_KEY_ID is not configured")
        try:
            import boto3
        except ImportError as exc:
            raise RuntimeError("Install the aws-kms optional dependency to enable TOTP") from exc
        from botocore.exceptions import BotoCoreError

        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        try:
            client = boto3.client("kms", region_name=region)
        except BotoCoreError as exc:
            raise RuntimeError("Unable to initialize AWS KMS client") from exc
        return cls(client, key_id=key_id)

    def generate_data_key(self) -> tuple[bytes, bytes, str]:
        response = self._client.generate_data_key(
            KeyId=self._key_id,
            KeySpec="AES_256",
            EncryptionContext=self._ENCRYPTION_CONTEXT,
        )
        plaintext = bytes(response["Plaintext"])
        wrapped = bytes(response["CiphertextBlob"])
        key_version = str(response["KeyId"])
        if len(plaintext) != 32 or not wrapped or not key_version:
            raise RuntimeError("AWS KMS returned invalid data-key material")
        return plaintext, wrapped, key_version

    def decrypt_data_key(self, *, wrapped_key: bytes, key_version: str) -> bytes:
        response = self._client.decrypt(
            KeyId=key_version,
            CiphertextBlob=wrapped_key,
            EncryptionContext=self._ENCRYPTION_CONTEXT,
        )
        plaintext = bytes(response["Plaintext"])
        if len(plaintext) != 32:
            raise RuntimeError("AWS KMS returned an invalid AES-256 data key")
        return plaintext


class AwsKmsPaymentCredentialKeyProvider:
    """AWS KMS envelope-key adapter isolated from the operator TOTP context."""

    _ENCRYPTION_CONTEXT: ClassVar[dict[str, str]] = {
        "application": "isp-radius-enterprise",
        "purpose": "payment-gateway-credentials",
        "schema": "v1",
    }

    def __init__(self, client: Any, *, key_id: str) -> None:
        if not key_id or len(key_id) > 2048:
            raise ValueError("A valid payment credential KMS key ID or ARN is required")
        self._client = client
        self._key_id = key_id

    @classmethod
    def from_environment(cls) -> AwsKmsPaymentCredentialKeyProvider:
        key_id = os.environ.get("PAYMENT_GATEWAY_KMS_KEY_ID", "").strip()
        if not key_id:
            raise RuntimeError("PAYMENT_GATEWAY_KMS_KEY_ID is not configured")
        try:
            import boto3
        except ImportError as exc:
            raise RuntimeError(
                "Install the aws-kms optional dependency to enable payment credentials"
            ) from exc
        from botocore.exceptions import BotoCoreError

        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        try:
            client = boto3.client("kms", region_name=region)
        except BotoCoreError as exc:
            raise RuntimeError("Unable to initialize payment credential KMS client") from exc
        return cls(client, key_id=key_id)

    def generate_data_key(self) -> tuple[bytes, bytes, str]:
        response = self._client.generate_data_key(
            KeyId=self._key_id,
            KeySpec="AES_256",
            EncryptionContext=self._ENCRYPTION_CONTEXT,
        )
        plaintext = bytes(response["Plaintext"])
        wrapped = bytes(response["CiphertextBlob"])
        key_version = str(response["KeyId"])
        if len(plaintext) != 32 or not wrapped or not key_version:
            raise RuntimeError("AWS KMS returned invalid payment credential key material")
        return plaintext, wrapped, key_version

    def decrypt_data_key(self, *, wrapped_key: bytes, key_version: str) -> bytes:
        response = self._client.decrypt(
            KeyId=key_version,
            CiphertextBlob=wrapped_key,
            EncryptionContext=self._ENCRYPTION_CONTEXT,
        )
        plaintext = bytes(response["Plaintext"])
        if len(plaintext) != 32:
            raise RuntimeError("AWS KMS returned an invalid payment credential data key")
        return plaintext


@lru_cache(maxsize=1)
def payment_gateway_credential_key_provider() -> AwsKmsPaymentCredentialKeyProvider:
    """Reuse one configured KMS client per API process."""
    return AwsKmsPaymentCredentialKeyProvider.from_environment()


class AwsKmsSubscriberContactKeyProvider:
    """AWS KMS envelope-key adapter dedicated to subscriber contact PII."""

    _ENCRYPTION_CONTEXT: ClassVar[dict[str, str]] = {
        "application": "isp-radius-enterprise",
        "purpose": "subscriber-contact-profiles",
        "schema": "v1",
    }

    def __init__(self, client: Any, *, key_id: str) -> None:
        if not key_id or len(key_id) > 2048:
            raise ValueError("A valid subscriber contact KMS key ID or ARN is required")
        self._client = client
        self._key_id = key_id

    @classmethod
    def from_environment(cls) -> AwsKmsSubscriberContactKeyProvider:
        key_id = os.environ.get("SUBSCRIBER_CONTACT_KMS_KEY_ID", "").strip()
        if not key_id:
            raise RuntimeError("SUBSCRIBER_CONTACT_KMS_KEY_ID is not configured")
        try:
            import boto3
        except ImportError as exc:
            raise RuntimeError(
                "Install the aws-kms optional dependency to encrypt subscriber contacts"
            ) from exc
        from botocore.exceptions import BotoCoreError

        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        try:
            client = boto3.client("kms", region_name=region)
        except BotoCoreError as exc:
            raise RuntimeError("Unable to initialize subscriber contact KMS client") from exc
        return cls(client, key_id=key_id)

    def generate_data_key(self) -> tuple[bytes, bytes, str]:
        response = self._client.generate_data_key(
            KeyId=self._key_id,
            KeySpec="AES_256",
            EncryptionContext=self._ENCRYPTION_CONTEXT,
        )
        plaintext = bytes(response["Plaintext"])
        wrapped = bytes(response["CiphertextBlob"])
        key_version = str(response["KeyId"])
        if len(plaintext) != 32 or not wrapped or not key_version:
            raise RuntimeError("AWS KMS returned invalid subscriber contact key material")
        return plaintext, wrapped, key_version

    def decrypt_data_key(self, *, wrapped_key: bytes, key_version: str) -> bytes:
        response = self._client.decrypt(
            KeyId=key_version,
            CiphertextBlob=wrapped_key,
            EncryptionContext=self._ENCRYPTION_CONTEXT,
        )
        plaintext = bytes(response["Plaintext"])
        if len(plaintext) != 32:
            raise RuntimeError("AWS KMS returned an invalid subscriber contact data key")
        return plaintext


@lru_cache(maxsize=1)
def subscriber_contact_key_provider() -> AwsKmsSubscriberContactKeyProvider:
    """Reuse one configured KMS client per API process."""
    return AwsKmsSubscriberContactKeyProvider.from_environment()

