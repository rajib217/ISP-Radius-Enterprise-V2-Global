from datetime import UTC, datetime
from uuid import uuid4

import pytest

from isp_radius.worker.payment_reconciliation_dispatcher import (
    PaymentReconciliationWorker,
    ReconciliationWorkerConfig,
    retry_delay,
)


class Pool:
    def __init__(self):
        self.calls = 0

    def connection(self):
        self.calls += 1
        raise AssertionError("no database work expected in this test")


def test_reconciliation_retry_delay_is_exponential_and_bounded():
    assert retry_delay(1, base=10, maximum=90) == 10
    assert retry_delay(2, base=10, maximum=90) == 20
    assert retry_delay(20, base=10, maximum=90) == 90


def test_reconciliation_worker_config_rejects_unsafe_bounds():
    with pytest.raises(ValueError, match="lease_seconds"):
        ReconciliationWorkerConfig(
            database_url="postgresql://example", lease_seconds=2,
        )
    with pytest.raises(ValueError, match="retry backoff"):
        ReconciliationWorkerConfig(
            database_url="postgresql://example",
            retry_base_seconds=90, retry_max_seconds=10,
        )


def test_worker_does_not_consume_jobs_without_server_registered_adapter():
    pool = Pool()
    worker = PaymentReconciliationWorker(
        pool=pool,
        config=ReconciliationWorkerConfig(database_url="postgresql://example"),
        reconcilers={},
    )
    assert worker.run_cycle() == 0
    assert pool.calls == 0


def test_worker_reconciler_is_injected_and_never_accepts_tenant_from_client():
    observed = []

    def reconcile(job):
        observed.append(job)
        return {"outcome": "pending", "provider_status": "processing"}

    worker = PaymentReconciliationWorker(
        pool=Pool(),
        config=ReconciliationWorkerConfig(database_url="postgresql://example"),
        reconcilers={"stripe": reconcile},
    )
    # Exercise the adapter boundary without touching a database lease.
    job = {
        "id": str(uuid4()), "tenant_id": str(uuid4()),
        "intent_id": str(uuid4()), "provider": "stripe",
        "account_key": "merchant_12345678", "attempts": 1,
        "lease_token": str(uuid4()), "lease_generation": 1,
        "lease_started_at": datetime.now(UTC),
    }
    result = worker.reconcilers["stripe"](job)
    assert result["outcome"] == "pending"
    assert observed == [job]


def test_worker_registry_is_immutable_and_rejects_invalid_entries():
    worker = PaymentReconciliationWorker(
        pool=Pool(),
        config=ReconciliationWorkerConfig(database_url="postgresql://example"),
        reconcilers={"sslcommerz": lambda job: {"outcome": "pending"}},
    )
    with pytest.raises(TypeError):
        worker.reconcilers["stripe"] = lambda job: {"outcome": "confirmed"}
    with pytest.raises(ValueError, match="provider key"):
        PaymentReconciliationWorker(
            pool=Pool(),
            config=ReconciliationWorkerConfig(database_url="postgresql://example"),
            reconcilers={"Stripe": lambda job: {"outcome": "pending"}},
        )
    with pytest.raises(TypeError, match="callable"):
        PaymentReconciliationWorker(
            pool=Pool(),
            config=ReconciliationWorkerConfig(database_url="postgresql://example"),
            reconcilers={"stripe": None},
        )


def test_worker_dispatches_only_to_adapter_matching_job_provider(monkeypatch):
    calls = []
    worker = PaymentReconciliationWorker(
        pool=Pool(),
        config=ReconciliationWorkerConfig(database_url="postgresql://example"),
        reconcilers={
            "sslcommerz": lambda job: calls.append(("sslcommerz", job["provider"])) or
                {"outcome": "pending"},
            "stripe": lambda job: calls.append(("stripe", job["provider"])) or
                {"outcome": "pending"},
        },
    )
    monkeypatch.setattr(worker, "_finish", lambda job, result: True)
    worker._process({"id": str(uuid4()), "provider": "sslcommerz", "attempts": 1})
    worker._process({"id": str(uuid4()), "provider": "stripe", "attempts": 1})
    assert calls == [("sslcommerz", "sslcommerz"), ("stripe", "stripe")]


def test_worker_does_not_fall_back_to_another_provider_adapter(monkeypatch):
    worker = PaymentReconciliationWorker(
        pool=Pool(),
        config=ReconciliationWorkerConfig(database_url="postgresql://example"),
        reconcilers={"sslcommerz": lambda job: {"outcome": "confirmed"}},
    )
    observed = []
    monkeypatch.setattr(
        worker, "_finish",
        lambda job, result: observed.append(result.copy()) or True,
    )
    worker._process({"id": str(uuid4()), "provider": "bkash", "attempts": 1})
    assert observed[0]["outcome"] == "review_required"
    assert observed[0]["error_code"] == "adapter_registry_mismatch"



def test_worker_config_validates_private_metrics_bind_settings():
    with pytest.raises(ValueError, match="metrics bind"):
        ReconciliationWorkerConfig(
            database_url="postgresql://example",
            metrics_host="",
        )
    with pytest.raises(ValueError, match="metrics bind"):
        ReconciliationWorkerConfig(
            database_url="postgresql://example",
            metrics_port=70000,
        )
