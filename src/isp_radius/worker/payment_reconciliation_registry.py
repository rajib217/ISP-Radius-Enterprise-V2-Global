"""Explicit server-owned payment reconciliation provider composition.

Provider selection is code-owned and cannot import arbitrary modules or resolve
adapters from tenant/database values. Each provider is registered only through an
explicit server-side enablement flag.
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
    stripe_enabled: bool = False,
    bkash_enabled: bool = False,
    credential_key_provider_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[object], object] | None = None,
    stripe_client_factory: Callable[[object], object] | None = None,
    bkash_client_factory: Callable[[object], object] | None = None,
) -> Mapping[str, Reconciler]:
    """Build an immutable registry from explicit, server-owned enablement flags."""
    flags = {
        "sslcommerz_enabled": sslcommerz_enabled,
        "stripe_enabled": stripe_enabled,
        "bkash_enabled": bkash_enabled,
    }
    if any(type(enabled) is not bool for enabled in flags.values()):
        raise TypeError("payment reconciliation provider flags must be booleans")

    registry: dict[str, Reconciler] = {}
    if sslcommerz_enabled:
        from isp_radius.worker.sslcommerz_reconciliation import create_sslcommerz_reconciler

        registry["sslcommerz"] = create_sslcommerz_reconciler(
            pool=pool,
            credential_key_provider_factory=credential_key_provider_factory,
            client_factory=client_factory,
        )
    if stripe_enabled:
        from isp_radius.worker.stripe_reconciliation import create_stripe_reconciler

        registry["stripe"] = create_stripe_reconciler(
            pool=pool,
            credential_key_provider_factory=credential_key_provider_factory,
            client_factory=stripe_client_factory,
        )
    if bkash_enabled:
        from isp_radius.worker.bkash_reconciliation import create_bkash_reconciler

        registry["bkash"] = create_bkash_reconciler(
            pool=pool,
            credential_key_provider_factory=credential_key_provider_factory,
            client_factory=bkash_client_factory,
        )
    return MappingProxyType(registry)
