"""Cryptographic primitives for administrator-issued first-factor invitations."""
from __future__ import annotations

import hashlib
import secrets
import string

_TOKEN_BYTES = 32
_HEX = frozenset(string.hexdigits.lower())


def generate_provisioning_token() -> str:
    """Return a 256-bit URL-safe bearer token. Callers must display it only once."""
    return secrets.token_urlsafe(_TOKEN_BYTES)


def hash_provisioning_token(token: str) -> str:
    """Validate a provisioning token and return its storage-safe SHA-256 digest."""
    if not isinstance(token, str) or not 40 <= len(token) <= 128:
        raise ValueError("invalid provisioning token")
    if any(character.isspace() for character in token):
        raise ValueError("invalid provisioning token")
    return hashlib.sha256(token.encode("ascii", errors="strict")).hexdigest()


def validate_provisioning_digest(digest: str) -> bool:
    """Check a lowercase SHA-256 hex digest before passing it to persistence."""
    return (
        isinstance(digest, str)
        and len(digest) == 64
        and all(character in _HEX for character in digest)
        and digest == digest.lower()
    )
