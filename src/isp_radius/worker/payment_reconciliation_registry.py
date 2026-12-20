"""Explicit server-owned payment reconciliation provider composition.

Provider selection is code-owned and cannot import arbitrary modules or resolve
adapters from tenant/database values. This first deployment composition supports
SSLCommerz only; other providers require their own reviewed factories.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

Reconciler = Callable[[dict[str, object]], dict[str, str]]


def create_server_owned_reconciliation_registry(
    *,
    pool: Any,
    sslcommerz_enabled: bool,
    credential_key_provider_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[object], object] | None = None,
) -> Mapping[str, Reconciler]:
    """Build an immutable registry from explicit, server-owned enablement flags."""
    if type(sslcommerz_enabled) is not bool:
        raise TypeError("sslcommerz_enabled must be a boolean")
    if not sslcommerz_enabled:
        return MappingProxyType({})

    # Keep provider implementation imports inside the explicit registration path.
    from isp_radius.worker.sslcommerz_reconciliation import create_sslcommerz_reconciler

    adapter = create_sslcommerz_reconciler(
        pool=pool,
        credential_key_provider_factory=credential_key_provider_factory,
        client_factory=client_factory,
    )
    return MappingProxyType({"sslcommerz": adapter})
