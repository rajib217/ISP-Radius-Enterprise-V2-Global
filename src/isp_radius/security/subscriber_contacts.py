"""KMS envelope encryption for tenant-scoped subscriber contact profiles."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_KEY_BYTES = 32
_NONCE_BYTES = 12


class SubscriberContactKeyProvider(Protocol):
    def generate_data_key(self) -> tuple[bytes, bytes, str]:
        """Return plaintext AES key, wrapped key and immutable KMS key version."""

    def decrypt_data_key(self, *, wrapped_key: bytes, key_version: str) -> bytes:
        """Unwrap a previously generated AES key."""


@dataclass(frozen=True, slots=True)
class EncryptedSubscriberContactProfile:
    ciphertext: bytes
    nonce: bytes
    wrapped_data_key: bytes
    key_version: str


def normalize_email(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("subscriber email must be a string")
    email = value.strip().lower()
    if (
        len(email) > 254
        or email.count("@") != 1
        or any(ch.isspace() for ch in email)
        or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
    ):
        raise ValueError("subscriber email is invalid")
    return email


def normalize_phone(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("subscriber phone must be a string")
    if len(value) > 32:
        raise ValueError("subscriber phone is invalid")
    phone = re.sub(r"[ ()-]", "", value.strip())
    if not re.fullmatch(r"\+?[0-9]{7,19}", phone):
        raise ValueError("subscriber phone is invalid")
    return phone


def _aad(*, tenant_id: str, subscriber_id: str, contact_version: int) -> bytes:
    tenant = str(UUID(tenant_id))
    subscriber = str(UUID(subscriber_id))
    if (
        isinstance(contact_version, bool)
        or not isinstance(contact_version, int)
        or not 1 <= contact_version <= 2_147_483_647
    ):
        raise ValueError("subscriber contact version is invalid")
    return (
        f"isp-radius:subscriber-contact-profile:v1:{tenant}:{subscriber}:{contact_version}"
    ).encode("ascii")


def encrypt_subscriber_contact_profile(
    profile: object,
    *,
    tenant_id: str,
    subscriber_id: str,
    contact_version: int,
    key_provider: SubscriberContactKeyProvider,
) -> EncryptedSubscriberContactProfile:
    if not isinstance(profile, dict) or set(profile) != {"email", "phone"}:
        raise ValueError("subscriber contact profile must contain email and phone")
    normalized = {
        "email": normalize_email(profile["email"]),
        "phone": normalize_phone(profile["phone"]),
    }
    plaintext = json.dumps(
        normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    ).encode("utf-8")
    data_key, wrapped_key, key_version = key_provider.generate_data_key()
    if not isinstance(data_key, bytes):
        raise TypeError("KMS data key must be bytes")
    if len(data_key) != _KEY_BYTES:
        raise ValueError("KMS data key must be 256 bits")
    if not isinstance(wrapped_key, bytes) or not 1 <= len(wrapped_key) <= 4096:
        raise ValueError("KMS wrapped data key is invalid")
    if not isinstance(key_version, str) or not 1 <= len(key_version) <= 128:
        raise ValueError("KMS key version is invalid")
    nonce = secrets.token_bytes(_NONCE_BYTES)
    ciphertext = AESGCM(data_key).encrypt(
        nonce, plaintext,
        _aad(tenant_id=tenant_id, subscriber_id=subscriber_id, contact_version=contact_version),
    )
    return EncryptedSubscriberContactProfile(
        ciphertext=ciphertext, nonce=nonce,
        wrapped_data_key=wrapped_key, key_version=key_version,
    )


def decrypt_subscriber_contact_profile(
    encrypted: EncryptedSubscriberContactProfile,
    *,
    tenant_id: str,
    subscriber_id: str,
    contact_version: int,
    key_provider: SubscriberContactKeyProvider,
) -> dict[str, str]:
    aad = _aad(
        tenant_id=tenant_id, subscriber_id=subscriber_id, contact_version=contact_version,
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
        raise ValueError("encrypted subscriber contact profile is invalid")
    data_key = key_provider.decrypt_data_key(
        wrapped_key=encrypted.wrapped_data_key, key_version=encrypted.key_version,
    )
    if not isinstance(data_key, bytes) or len(data_key) != _KEY_BYTES:
        raise ValueError("KMS data key must be 256 bits")
    try:
        plaintext = AESGCM(data_key).decrypt(encrypted.nonce, encrypted.ciphertext, aad)
    except InvalidTag:
        raise ValueError("subscriber contact profile authentication failed") from None
    try:
        profile = json.loads(plaintext)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("decrypted subscriber contact profile is invalid") from None
    if not isinstance(profile, dict) or set(profile) != {"email", "phone"}:
        raise ValueError("decrypted subscriber contact profile is invalid")
    if normalize_email(profile["email"]) != profile["email"]:
        raise ValueError("decrypted subscriber email is not normalized")
    if normalize_phone(profile["phone"]) != profile["phone"]:
        raise ValueError("decrypted subscriber phone is not normalized")
    return profile


def mask_email(value: str) -> str:
    local, domain = value.split("@", 1)
    return f"{local[:1]}***@{domain}"


def mask_phone(value: str) -> str:
    return f"***{value[-4:]}"

@dataclass(frozen=True, slots=True)
class EncryptedContactVerificationCode:
    ciphertext: bytes
    nonce: bytes
    wrapped_data_key: bytes
    key_version: str


def _verification_aad(
    *, tenant_id: str, subscriber_id: str, challenge_id: str,
    channel: str, contact_version: int,
) -> bytes:
    if channel not in {"email", "phone"}:
        raise ValueError("subscriber contact verification channel is invalid")
    profile_aad = _aad(
        tenant_id=tenant_id, subscriber_id=subscriber_id,
        contact_version=contact_version,
    ).decode("ascii")
    challenge = str(UUID(challenge_id))
    return f"{profile_aad}:verification:{challenge}:{channel}".encode("ascii")


def hash_contact_verification_code(
    code: object,
    *,
    pepper: bytes,
    tenant_id: str,
    subscriber_id: str,
    challenge_id: str,
    channel: str,
    contact_version: int,
) -> str:
    if not isinstance(code, str):
        raise TypeError("subscriber contact verification code must be a string")
    if not re.fullmatch(r"[0-9]{8}", code):
        raise ValueError("subscriber contact verification code must be eight digits")
    if not isinstance(pepper, bytes):
        raise TypeError("subscriber contact verification pepper must be bytes")
    if len(pepper) < 32:
        raise ValueError("subscriber contact verification pepper must be at least 32 bytes")
    message = _verification_aad(
        tenant_id=tenant_id, subscriber_id=subscriber_id, challenge_id=challenge_id,
        channel=channel, contact_version=contact_version,
    ) + b":" + code.encode("ascii")
    return hmac.new(pepper, message, hashlib.sha256).hexdigest()


def verify_contact_verification_code(
    code: object,
    *,
    expected_digest: str,
    pepper: bytes,
    tenant_id: str,
    subscriber_id: str,
    challenge_id: str,
    channel: str,
    contact_version: int,
) -> bool:
    try:
        supplied = hash_contact_verification_code(
            code, pepper=pepper, tenant_id=tenant_id, subscriber_id=subscriber_id,
            challenge_id=challenge_id, channel=channel, contact_version=contact_version,
        )
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(supplied, expected_digest)


def encrypt_contact_verification_code(
    code: str,
    *,
    tenant_id: str,
    subscriber_id: str,
    challenge_id: str,
    channel: str,
    contact_version: int,
    key_provider: SubscriberContactKeyProvider,
) -> EncryptedContactVerificationCode:
    if not re.fullmatch(r"[0-9]{8}", code):
        raise ValueError("subscriber contact verification code must be eight digits")
    data_key, wrapped_key, key_version = key_provider.generate_data_key()
    if not isinstance(data_key, bytes) or len(data_key) != _KEY_BYTES:
        raise ValueError("KMS data key must be 256 bits")
    if not isinstance(wrapped_key, bytes) or not 1 <= len(wrapped_key) <= 4096:
        raise ValueError("KMS wrapped data key is invalid")
    if not isinstance(key_version, str) or not 1 <= len(key_version) <= 128:
        raise ValueError("KMS key version is invalid")
    nonce = secrets.token_bytes(_NONCE_BYTES)
    ciphertext = AESGCM(data_key).encrypt(
        nonce, code.encode("ascii"),
        _verification_aad(
            tenant_id=tenant_id, subscriber_id=subscriber_id, challenge_id=challenge_id,
            channel=channel, contact_version=contact_version,
        ),
    )
    return EncryptedContactVerificationCode(
        ciphertext=ciphertext, nonce=nonce,
        wrapped_data_key=wrapped_key, key_version=key_version,
    )


def decrypt_contact_verification_code(
    encrypted: EncryptedContactVerificationCode,
    *,
    tenant_id: str,
    subscriber_id: str,
    challenge_id: str,
    channel: str,
    contact_version: int,
    key_provider: SubscriberContactKeyProvider,
) -> str:
    aad = _verification_aad(
        tenant_id=tenant_id, subscriber_id=subscriber_id, challenge_id=challenge_id,
        channel=channel, contact_version=contact_version,
    )
    data_key = key_provider.decrypt_data_key(
        wrapped_key=encrypted.wrapped_data_key, key_version=encrypted.key_version,
    )
    if not isinstance(data_key, bytes) or len(data_key) != _KEY_BYTES:
        raise ValueError("KMS data key must be 256 bits")
    try:
        plaintext = AESGCM(data_key).decrypt(encrypted.nonce, encrypted.ciphertext, aad)
    except InvalidTag:
        raise ValueError("subscriber contact verification code authentication failed") from None
    try:
        code = plaintext.decode("ascii")
    except UnicodeDecodeError:
        raise ValueError("decrypted subscriber contact verification code is invalid") from None
    if not re.fullmatch(r"[0-9]{8}", code):
        raise ValueError("decrypted subscriber contact verification code is invalid")
    return code

