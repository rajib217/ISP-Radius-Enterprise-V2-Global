import pytest

from isp_radius.worker import bkash_reconciliation, sslcommerz_reconciliation, stripe_reconciliation
from isp_radius.worker import payment_reconciliation_registry as registry


class Pool:
    pass


def test_disabled_provider_registry_is_empty_and_immutable():
    result = registry.create_server_owned_reconciliation_registry(
        pool=Pool(),
        sslcommerz_enabled=False,
    )
    assert dict(result) == {}
    with pytest.raises(TypeError):
        result["stripe"] = lambda job: {"outcome": "confirmed"}


def test_enabled_registry_registers_only_server_owned_sslcommerz(monkeypatch):
    observed = []

    def adapter(job):
        return {"outcome": "pending"}

    monkeypatch.setattr(
        sslcommerz_reconciliation,
        "create_sslcommerz_reconciler",
        lambda **kwargs: observed.append(kwargs) or adapter,
    )
    def key_provider_factory():
        return object()

    def client_factory(credentials):
        return object()

    result = registry.create_server_owned_reconciliation_registry(
        pool=Pool(),
        sslcommerz_enabled=True,
        credential_key_provider_factory=key_provider_factory,
        client_factory=client_factory,
    )

    assert tuple(result) == ("sslcommerz",)
    assert result["sslcommerz"] is adapter
    assert observed[0]["credential_key_provider_factory"] is key_provider_factory
    assert observed[0]["client_factory"] is client_factory


@pytest.mark.parametrize("enabled", [None, 1, "true", [], {}])
def test_provider_registry_requires_an_explicit_boolean(enabled):
    with pytest.raises(TypeError, match="boolean"):
        registry.create_server_owned_reconciliation_registry(
            pool=Pool(),
            sslcommerz_enabled=enabled,
        )



def test_registry_registers_only_explicitly_enabled_stripe(monkeypatch):
    observed = []

    def adapter(job):
        return {"outcome": "pending"}

    monkeypatch.setattr(
        stripe_reconciliation,
        "create_stripe_reconciler",
        lambda **kwargs: observed.append(kwargs) or adapter,
    )
    def key_provider_factory():
        return object()

    def stripe_client_factory(credentials):
        return object()

    result = registry.create_server_owned_reconciliation_registry(
        pool=Pool(),
        sslcommerz_enabled=False,
        stripe_enabled=True,
        credential_key_provider_factory=key_provider_factory,
        stripe_client_factory=stripe_client_factory,
    )

    assert tuple(result) == ("stripe",)
    assert result["stripe"] is adapter
    assert observed[0]["credential_key_provider_factory"] is key_provider_factory
    assert observed[0]["client_factory"] is stripe_client_factory


def test_registry_registers_multiple_explicit_providers_without_fallback(monkeypatch):
    monkeypatch.setattr(
        sslcommerz_reconciliation,
        "create_sslcommerz_reconciler",
        lambda **_kwargs: lambda job: {"outcome": "sslcommerz"},
    )
    monkeypatch.setattr(
        stripe_reconciliation,
        "create_stripe_reconciler",
        lambda **_kwargs: lambda job: {"outcome": "stripe"},
    )
    result = registry.create_server_owned_reconciliation_registry(
        pool=Pool(),
        sslcommerz_enabled=True,
        stripe_enabled=True,
    )
    assert tuple(result) == ("sslcommerz", "stripe")
    assert result["sslcommerz"]({"provider": "sslcommerz"})["outcome"] == "sslcommerz"
    assert result["stripe"]({"provider": "stripe"})["outcome"] == "stripe"


@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("sslcommerz_enabled", None),
        ("stripe_enabled", 1),
        ("bkash_enabled", "true"),
    ],
)
def test_registry_rejects_non_boolean_provider_flags(flag, value):
    kwargs = {
        "sslcommerz_enabled": False,
        "stripe_enabled": False,
        "bkash_enabled": False,
    }
    kwargs[flag] = value
    with pytest.raises(TypeError, match="booleans"):
        registry.create_server_owned_reconciliation_registry(pool=Pool(), **kwargs)



def test_registry_registers_bkash_only_when_explicitly_enabled(monkeypatch):
    observed = []

    def adapter(job):
        return {"outcome": "pending"}

    monkeypatch.setattr(
        bkash_reconciliation,
        "create_bkash_reconciler",
        lambda **kwargs: observed.append(kwargs) or adapter,
    )
    result = registry.create_server_owned_reconciliation_registry(
        pool=Pool(),
        sslcommerz_enabled=False,
        bkash_enabled=True,
    )
    assert tuple(result) == ("bkash",)
    assert result["bkash"] is adapter
    assert observed[0]["pool"].__class__ is Pool


def test_registry_registers_all_three_providers_only_when_enabled(monkeypatch):
    monkeypatch.setattr(
        bkash_reconciliation,
        "create_bkash_reconciler",
        lambda **_kwargs: lambda job: {"outcome": "bkash"},
    )
    monkeypatch.setattr(
        sslcommerz_reconciliation,
        "create_sslcommerz_reconciler",
        lambda **_kwargs: lambda job: {"outcome": "sslcommerz"},
    )
    monkeypatch.setattr(
        stripe_reconciliation,
        "create_stripe_reconciler",
        lambda **_kwargs: lambda job: {"outcome": "stripe"},
    )
    result = registry.create_server_owned_reconciliation_registry(
        pool=Pool(),
        sslcommerz_enabled=True,
        stripe_enabled=True,
        bkash_enabled=True,
    )
    assert tuple(result) == ("sslcommerz", "stripe", "bkash")
    assert result["bkash"]({"provider": "bkash"})["outcome"] == "bkash"
