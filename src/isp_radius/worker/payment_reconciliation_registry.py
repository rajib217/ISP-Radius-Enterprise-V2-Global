"""Explicit server-owned payment reconciliation provider composition.

Provider selection is code-owned and cannot import arbitrary modules or resolve
adapters from tenant/database values. This first deployment composition supports
SSLCommerz only; other providers require their own reviewed factories.
"""
from __future__ import annotations

from types import MappingProxyType
from collections.abc import Callable, Mapping

from psycopg_pool import ConnectionPool

from isp_radius.billing.sslcommerz import SSLCommerzV4Client
from isp_radius.security.payment_gateway_credentials import PaymentCredentialKeyProvider
from isp_radius.worker.sslcommerz_reconciliation import create_sslcommerz_reconciler


Reconciler = Callable[[dict[str, object]], dict[str, str]]


def create_server_owned_reconciliation_registry(
    *,
    pool: ConnectionPool,
    sslcommerz_enabled: bool,
    credential_key_provider_factory: Callable[[], PaymentCredentialKeyProvider] | None = None,
    client_factory: Callable[[object], SSLCommerzV4Client] | None = None,
) -> Mapping[str, Reconciler]:
    """Build an immutable registry from explicit, server-owned enablement flags."""
    if type(sslcommerz_enabled) is not bool:
        raise TypeError("sslcommerz_enabled must be a boolean")
    if not sslcommerz_enabled:
        return MappingProxyType({})

    adapter = create_sslcommerz_reconciler(
        pool=pool,
        credential_key_provider_factory=credential_key_provider_factory,
        client_factory=client_factory,
    )
    return MappingProxyType({"sslcommerz": adapter})
