"""Pluggable subscriber authentication methods with a PAP-only default registry."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Protocol

from isp_radius.aaa.authentication import AuthenticatedSubscriber, authenticate_subscriber
from isp_radius.persistence.accounting_repository import Connection


class AuthenticationMethod(StrEnum):
    """Authentication methods understood by the AAA dispatcher."""

    PAP = "pap"
    CHAP = "chap"
    MSCHAP = "mschap"
    EAP = "eap"


class UnsupportedAuthenticationMethod(ValueError):
    """Raised when a request selects a method without a registered verifier."""

    def __init__(self, method: AuthenticationMethod | str) -> None:
        method_name = method.value if isinstance(method, AuthenticationMethod) else str(method)
        super().__init__(f"{method_name} authentication is not supported")


class AuthenticationVerifier(Protocol):
    """Contract implemented by one protocol-specific subscriber verifier."""

    def verify(
        self,
        connection: Connection,
        *,
        nas_ip: str,
        username: str,
        credentials: Mapping[str, object],
    ) -> AuthenticatedSubscriber | None:
        """Verify credentials and return the authenticated subscriber, if valid."""


@dataclass(frozen=True, slots=True)
class PAPAuthenticationVerifier:
    """Verify PAP credentials using the existing Argon2id subscriber password hash."""

    def verify(
        self,
        connection: Connection,
        *,
        nas_ip: str,
        username: str,
        credentials: Mapping[str, object],
    ) -> AuthenticatedSubscriber | None:
        if set(credentials) != {"password"}:
            return None
        password = credentials["password"]
        if not isinstance(password, str):
            return None
        return authenticate_subscriber(
            connection,
            nas_ip=nas_ip,
            username=username,
            password=password,
        )


class AuthenticationDispatcher:
    """Dispatch authentication to explicitly registered protocol verifiers.

    The default application registry contains only PAP. Adding a verifier to a
    custom dispatcher does not enable that protocol in FreeRADIUS deployment
    configuration or claim production support.
    """

    def __init__(
        self,
        verifiers: Mapping[AuthenticationMethod, AuthenticationVerifier],
    ) -> None:
        if not verifiers:
            raise ValueError("at least one authentication verifier must be registered")
        if any(not isinstance(method, AuthenticationMethod) for method in verifiers):
            raise ValueError("verifier keys must be AuthenticationMethod values")
        if any(not callable(getattr(verifier, "verify", None)) for verifier in verifiers.values()):
            raise ValueError("each authentication verifier must implement verify()")
        self._verifiers = MappingProxyType(dict(verifiers))

    @property
    def supported_methods(self) -> frozenset[AuthenticationMethod]:
        """Return the methods registered in this dispatcher."""
        return frozenset(self._verifiers)

    def authenticate(
        self,
        method: AuthenticationMethod,
        connection: Connection,
        *,
        nas_ip: str,
        username: str,
        credentials: Mapping[str, object],
    ) -> AuthenticatedSubscriber | None:
        """Run only the verifier registered for the explicitly selected method."""
        if not isinstance(method, AuthenticationMethod):
            raise UnsupportedAuthenticationMethod(str(method))
        verifier = self._verifiers.get(method)
        if verifier is None:
            raise UnsupportedAuthenticationMethod(method)
        return verifier.verify(
            connection,
            nas_ip=nas_ip,
            username=username,
            credentials=credentials,
        )


DEFAULT_AUTHENTICATION_DISPATCHER = AuthenticationDispatcher(
    {AuthenticationMethod.PAP: PAPAuthenticationVerifier()}
)
