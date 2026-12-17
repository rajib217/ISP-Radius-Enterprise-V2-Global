"""Envelope encryption for tenant-scoped payment gateway credentials.

The caller supplies a KMS-backed data-key provider. Plaintext credential bundles and
plaintext data keys are never persisted by this module.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_KEY_BYTES = 32
_NONCE_BYTES = 12
_MAX_CREDENTIAL_FIELDS = 32
_MAX_CREDENTIAL_VALUE = 4096
_MAX_CREDENTIAL_BUNDLE = 16_384
_PROVIDER_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,63}")
_ACCOUNT_RE = re.compile(r"[a-z0-9][a-z0-9_-]{7,63}")
_FIELD_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")


class PaymentCredentialKeyProvider(Protocol):
    """KMS adapter for fresh AES-256 data keys and their wrapped representations."""

    def generate_data_key(self) -> tuple[bytes, bytes, str]:
        """Return plaintext key, KMS-wrapped key, and immutable KMS key version."""

    def decrypt_data_key(self, *, wrapped_key: bytes, key_version: str) -> bytes:
        """Unwrap a data key using the recorded KMS key version."""


@dataclass(frozen=True, slots=True)
class EncryptedGatewayCredentials:
    ciphertext: bytes
    nonce: bytes
    wrapped_data_key: bytes
    key_version: str


def _identity(
    *, tenant_id: str, provider: str, account_key: str, credential_version: int
) -> tuple[str, str, str, int]:
    tenant = str(UUID(tenant_id))
    if not isinstance(provider, str) or not _PROVIDER_RE.fullmatch(provider):
        raise ValueError("invalid payment provider")
    if not isinstance(account_key, str) or not _ACCOUNT_RE.fullmatch(account_key):
        raise ValueError("invalid payment account key")
    if (
        isinstance(credential_version, bool)
        or not isinstance(credential_version, int)
        or credential_version < 1
        or credential_version > 2_147_483_647
    ):
        raise ValueError("invalid payment credential version")
    return tenant, provider, account_key, credential_version


def _aad(*, tenant_id: str, provider: str, account_key: str, credential_version: int) -> bytes:
    tenant, provider_key, account, version = _identity(
        tenant_id=tenant_id,
        provider=provider,
        account_key=account_key,
        credential_version=credential_version,
    )
    return (
        f"isp-radius:payment-gateway-credentials:v1:{tenant}:"
        f"{provider_key}:{account}:{version}"
    ).encode("ascii")


def _canonical_credentials(credentials: object) -> bytes:
    if not isinstance(credentials, dict) or not 1 <= len(credentials) <= _MAX_CREDENTIAL_FIELDS:
        raise ValueError("payment credentials must be a non-empty bounded object")
    normalized: dict[str, str] = {}
    for key, value in credentials.items():
        if not isinstance(key, str) or not _FIELD_RE.fullmatch(key):
            raise ValueError("payment credential field name is invalid")
        if (
            not isinstance(value, str)
            or not value
            or len(value) > _MAX_CREDENTIAL_VALUE
            or value != value.strip()
        ):
            raise ValueError("payment credential field value is invalid")
        normalized[key] = value
    encoded = json.dumps(
        normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    if len(encoded) > _MAX_CREDENTIAL_BUNDLE:
        raise ValueError("payment credential bundle is too large")
    return encoded


def encrypt_gateway_credentials(
    credentials: object,
    *,
    tenant_id: str,
    provider: str,
    account_key: str,
    credential_version: int,
    key_provider: PaymentCredentialKeyProvider,
) -> EncryptedGatewayCredentials:
    """Encrypt one validated credential version with AES-256-GCM and KMS envelope key."""
    plaintext = _canonical_credentials(credentials)
    aad = _aad(
        tenant_id=tenant_id,
        provider=provider,
        account_key=account_key,
        credential_version=credential_version,
    )
    data_key, wrapped_key, key_version = key_provider.generate_data_key()
    if not isinstance(data_key, bytes) or len(data_key) != _KEY_BYTES:
        raise ValueError("KMS data key must be 256 bits")
    if not isinstance(wrapped_key, bytes) or not 1 <= len(wrapped_key) <= 4096:
        raise ValueError("KMS wrapped data key is invalid")
    if not isinstance(key_version, str) or not 1 <= len(key_version) <= 128:
        raise ValueError("KMS key version is invalid")
    import secrets

    nonce = secrets.token_bytes(_NONCE_BYTES)
    ciphertext = AESGCM(data_key).encrypt(nonce, plaintext, aad)
    return EncryptedGatewayCredentials(
        ciphertext=ciphertext,
        nonce=nonce,
        wrapped_data_key=wrapped_key,
        key_version=key_version,
    )


def decrypt_gateway_credentials(
    encrypted: EncryptedGatewayCredentials,
    *,
    tenant_id: str,
    provider: str,
    account_key: str,
    credential_version: int,
    key_provider: PaymentCredentialKeyProvider,
) -> dict[str, str]:
    """Decrypt only for the exact tenant/provider/account/version authenticated at write time."""
    _aad(
        tenant_id=tenant_id,
        provider=provider,
        account_key=account_key,
        credential_version=credential_version,
    )
    if (
        not isinstance(encrypted.nonce, bytes)
        or len(encrypted.nonce) != _NONCE_BYTES
        or not isinstance(encrypted.ciphertext, bytes)
        or len(encrypted.ciphertext) < 17
        or not isinstance(encrypted.wrapped_data_key, bytes)
        or not 1 <= len(encrypted.wrapped_data_key) <= 4096
        or not isinstance(encrypted.key_version, str)
        or not 1 <= len(encrypted.key_version) <= 128
    ):
        raise ValueError("encrypted payment credential record is invalid")
    data_key = key_provider.decrypt_data_key(
        wrapped_key=encrypted.wrapped_data_key,
        key_version=encrypted.key_version,
    )
    if not isinstance(data_key, bytes) or len(data_key) != _KEY_BYTES:
        raise ValueError("KMS data key must be 256 bits")
    try:
        plaintext = AESGCM(data_key).decrypt(
            encrypted.nonce,
            encrypted.ciphertext,
            _aad(
                tenant_id=tenant_id,
                provider=provider,
                account_key=account_key,
                credential_version=credential_version,
            ),
        )
    except InvalidTag:
        raise ValueError("payment credential authentication failed") from None
    try:
        credentials = json.loads(plaintext)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("decrypted payment credential bundle is invalid") from None
    _canonical_credentials(credentials)
    return credentials
