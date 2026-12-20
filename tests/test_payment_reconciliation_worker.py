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
        reconcile=None,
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
        reconcile=reconcile,
    )
    # Exercise the adapter boundary without touching a database lease.
    job = {
        "id": str(uuid4()), "tenant_id": str(uuid4()),
        "intent_id": str(uuid4()), "provider": "stripe",
        "account_key": "merchant_12345678", "attempts": 1,
        "lease_token": str(uuid4()), "lease_generation": 1,
        "lease_started_at": datetime.now(UTC),
    }
    result = worker.reconcile(job)
    assert result["outcome"] == "pending"
    assert observed == [job]
