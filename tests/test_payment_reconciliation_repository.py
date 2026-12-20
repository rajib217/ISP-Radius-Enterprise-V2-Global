from datetime import UTC, datetime
from uuid import uuid4

import pytest

from isp_radius.persistence.payment_reconciliation_repository import (
    enqueue_payment_reconciliation,
    finish_payment_reconciliation_job,
    lease_payment_reconciliation_jobs,
    recover_expired_payment_reconciliation_leases,
    recover_expired_payment_reconciliation_leases,
)


class Result:
    def __init__(self, row=None, rows=None, rowcount=1):
        self._row = row
        self._rows = rows or []
        self.rowcount = rowcount

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class FakeConnection:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def execute(self, query, params=()):
        self.calls.append((query, params))
        return self.results.pop(0)


def test_enqueue_binds_active_tenant_intent_and_is_idempotent():
    job_id = uuid4()
    intent_id = str(uuid4())
    connection = FakeConnection([
        Result(("stripe", "merchant_12345678", "pending", "active")),
        Result((job_id, "queued", 0, datetime.now(UTC), intent_id)),
    ])
    result = enqueue_payment_reconciliation(
        connection, tenant_id=str(uuid4()), intent_id=intent_id,
        request_key="operator:" + "a" * 64, reason="operator_requested",
    )
    assert result["id"] == str(job_id)
    assert result["status"] == "queued"
    assert "ON CONFLICT (tenant_id, request_key)" in connection.calls[1][0]


@pytest.mark.parametrize("reason", ["unknown", "", "callback"])
def test_enqueue_rejects_unsupported_reason_before_database_access(reason):
    connection = FakeConnection([])
    with pytest.raises(ValueError, match="reason"):
        enqueue_payment_reconciliation(
            connection, tenant_id=str(uuid4()), intent_id=str(uuid4()),
            request_key="request-1", reason=reason,
        )
    assert connection.calls == []


def test_enqueue_rejects_non_pending_or_disabled_intent():
    connection = FakeConnection([
        Result(("bkash", "merchant_12345678", "confirmed", "active")),
    ])
    with pytest.raises(ValueError, match="pending"):
        enqueue_payment_reconciliation(
            connection, tenant_id=str(uuid4()), intent_id=str(uuid4()),
            request_key="request-1", reason="operator_requested",
        )


def test_lease_uses_skip_locked_and_returns_fencing_generation():
    token = uuid4()
    connection = FakeConnection([Result(rows=[(
        uuid4(), uuid4(), uuid4(), "sslcommerz", "merchant_12345678",
        "stale_intent", 2, token, 7, datetime.now(UTC), datetime.now(UTC),
    )])])
    jobs = lease_payment_reconciliation_jobs(
        connection, worker_id=str(uuid4()), providers=("sslcommerz",),
        limit=4, lease_seconds=60,
    )
    assert len(jobs) == 1
    assert jobs[0]["lease_token"] == str(token)
    assert jobs[0]["lease_generation"] == 7
    assert "FOR UPDATE SKIP LOCKED" in connection.calls[0][0]
    assert "provider = ANY(%s)" in connection.calls[0][0]
    assert connection.calls[0][1][0] == ["sslcommerz"]


def test_finish_rejects_stale_or_expired_fencing_token():
    connection = FakeConnection([Result(row=None)])
    job = {
        "tenant_id": str(uuid4()), "id": str(uuid4()),
        "lease_token": str(uuid4()), "lease_generation": 3,
    }
    assert not finish_payment_reconciliation_job(
        connection, job=job, outcome="confirmed",
    )
    assert len(connection.calls) == 1


def test_confirmed_finish_is_atomic_and_records_append_only_attempt():
    started = datetime.now(UTC)
    connection = FakeConnection([
        Result((1, 8, started)),
        Result(rowcount=1),
        Result(rowcount=1),
    ])
    job = {
        "tenant_id": str(uuid4()), "id": str(uuid4()),
        "lease_token": str(uuid4()), "lease_generation": 1,
    }
    assert finish_payment_reconciliation_job(
        connection, job=job, outcome="confirmed", provider_status="paid",
    )
    assert "status = 'leased'" in connection.calls[0][0]
    assert "lease_generation = %s" in connection.calls[1][0]
    assert "INSERT INTO payment_gateway_reconciliation_attempts" in connection.calls[2][0]
    assert connection.calls[2][1][-1] == started


def test_pending_outcome_retries_and_uses_bounded_delay():
    connection = FakeConnection([
        Result((1, 8, datetime.now(UTC))),
        Result(rowcount=1),
        Result(rowcount=1),
    ])
    job = {
        "tenant_id": str(uuid4()), "id": str(uuid4()),
        "lease_token": str(uuid4()), "lease_generation": 2,
    }
    assert finish_payment_reconciliation_job(
        connection, job=job, outcome="pending", retry_after_seconds=45,
    )
    assert connection.calls[1][1][0] == "retry_wait"
    assert connection.calls[1][1][1] == 45


def test_finish_rejects_untrusted_error_code():
    connection = FakeConnection([])
    job = {
        "tenant_id": str(uuid4()), "id": str(uuid4()),
        "lease_token": str(uuid4()), "lease_generation": 1,
    }
    with pytest.raises(ValueError, match="safe lowercase"):
        finish_payment_reconciliation_job(
            connection, job=job, outcome="unknown", error_code="provider secret!",
        )
    assert connection.calls == []


def test_expired_lease_recovery_is_bounded_by_attempt_limit():
    connection = FakeConnection([Result(rowcount=3)])
    assert recover_expired_payment_reconciliation_leases(
        connection, providers=("sslcommerz",), max_attempts=6,
    ) == 3
    assert "lease_expires_at <= now()" in connection.calls[0][0]
    assert "provider = ANY(%s)" in connection.calls[0][0]
    assert connection.calls[0][1] == (6, 6, ["sslcommerz"])


def test_lease_returns_without_database_access_for_empty_provider_registry():
    connection = FakeConnection([])
    assert lease_payment_reconciliation_jobs(
        connection, worker_id=str(uuid4()), providers=(),
    ) == []
    assert connection.calls == []


@pytest.mark.parametrize("providers", [("Stripe",), ("x",), ("bad provider",), ("a;b",)])
def test_lease_rejects_invalid_provider_filter(providers):
    connection = FakeConnection([])
    with pytest.raises(ValueError, match="provider filters"):
        lease_payment_reconciliation_jobs(
            connection, worker_id=str(uuid4()), providers=providers,
        )
    assert connection.calls == []



def test_expired_lease_recovery_is_provider_scoped():
    connection = FakeConnection([Result(rowcount=2)])
    assert recover_expired_payment_reconciliation_leases(
        connection, providers=("sslcommerz", "stripe"),
    ) == 2
    assert connection.calls[0][1] == (8, 8, ["sslcommerz", "stripe"])


def test_expired_lease_recovery_does_nothing_for_empty_registry():
    connection = FakeConnection([])
    assert recover_expired_payment_reconciliation_leases(
        connection, providers=(),
    ) == 0
    assert connection.calls == []


def test_expired_lease_recovery_rejects_invalid_provider_filter():
    connection = FakeConnection([])
    with pytest.raises(ValueError, match="provider filters"):
        recover_expired_payment_reconciliation_leases(
            connection, providers=("Stripe",),
        )
    assert connection.calls == []
