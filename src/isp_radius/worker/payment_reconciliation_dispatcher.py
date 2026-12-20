"""Worker for durable payment reconciliation jobs.

A provider reconciler must perform an authoritative server-side query and, for a
confirmed result, call the canonical verified-event payment processor before it
returns "confirmed". This worker never posts payments or ledger entries itself.
"""
from __future__ import annotations

import logging
import os
import signal
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import Event
from types import MappingProxyType
from uuid import uuid4

import psycopg
from prometheus_client import CollectorRegistry, Counter, Gauge, start_http_server
from psycopg_pool import ConnectionPool

from isp_radius.persistence.payment_reconciliation_repository import (
    finish_payment_reconciliation_job,
    lease_payment_reconciliation_jobs,
    recover_expired_payment_reconciliation_leases,
)

logger = logging.getLogger("isp_radius.payment_reconciliation_worker")


@dataclass(frozen=True, slots=True)
class ReconciliationWorkerConfig:
    database_url: str
    batch_size: int = 10
    poll_interval: float = 2.0
    lease_seconds: int = 90
    max_attempts: int = 8
    retry_base_seconds: int = 15
    retry_max_seconds: int = 1800
    metrics_host: str = "127.0.0.1"
    metrics_port: int = 9120

    def __post_init__(self) -> None:
        if not self.database_url:
            raise ValueError("DATABASE_URL is required")
        if not 1 <= self.batch_size <= 100:
            raise ValueError("batch_size must be between 1 and 100")
        if not 0.1 <= self.poll_interval <= 60:
            raise ValueError("poll_interval must be between 0.1 and 60 seconds")
        if not 5 <= self.lease_seconds <= 300:
            raise ValueError("lease_seconds must be between 5 and 300 seconds")
        if not 1 <= self.max_attempts <= 100:
            raise ValueError("max_attempts must be between 1 and 100")
        if not 1 <= self.retry_base_seconds <= self.retry_max_seconds <= 86400:
            raise ValueError("retry backoff bounds are invalid")
        if not self.metrics_host or not 1 <= self.metrics_port <= 65535:
            raise ValueError("metrics bind settings are invalid")


def config_from_environment() -> ReconciliationWorkerConfig:
    def integer(name: str, default: int) -> int:
        try:
            return int(os.environ.get(name, str(default)))
        except ValueError as exc:
            raise RuntimeError(f"{name} must be an integer") from exc

    try:
        poll_interval = float(os.environ.get("PAYMENT_RECONCILIATION_POLL_INTERVAL", "2"))
    except ValueError as exc:
        raise RuntimeError("PAYMENT_RECONCILIATION_POLL_INTERVAL must be numeric") from exc
    return ReconciliationWorkerConfig(
        database_url=os.environ.get("DATABASE_URL", ""),
        batch_size=integer("PAYMENT_RECONCILIATION_BATCH_SIZE", 10),
        poll_interval=poll_interval,
        lease_seconds=integer("PAYMENT_RECONCILIATION_LEASE_SECONDS", 90),
        max_attempts=integer("PAYMENT_RECONCILIATION_MAX_ATTEMPTS", 8),
        retry_base_seconds=integer("PAYMENT_RECONCILIATION_RETRY_BASE_SECONDS", 15),
        retry_max_seconds=integer("PAYMENT_RECONCILIATION_RETRY_MAX_SECONDS", 1800),
        metrics_host=os.environ.get("PAYMENT_RECONCILIATION_METRICS_HOST", "127.0.0.1"),
        metrics_port=integer("PAYMENT_RECONCILIATION_METRICS_PORT", 9120),
    )


def retry_delay(attempt: int, *, base: int, maximum: int) -> int:
    if attempt < 1:
        raise ValueError("attempt must be positive")
    return min(maximum, base * (2 ** min(attempt - 1, 20)))


class PaymentReconciliationWorker:
    """Lease and execute reconciliation using an explicitly injected provider service."""

    def __init__(
        self,
        *,
        pool: ConnectionPool,
        config: ReconciliationWorkerConfig,
        reconcilers: Mapping[str, Callable[[dict[str, object]], dict[str, str]]],
        registry: CollectorRegistry | None = None,
    ) -> None:
        self.pool = pool
        self.config = config
        normalized: dict[str, Callable[[dict[str, object]], dict[str, str]]] = {}
        for provider, adapter in reconcilers.items():
            if (
                not isinstance(provider, str)
                or not provider.isascii()
                or not provider.replace("_", "").isalnum()
                or provider.lower() != provider
                or not provider[0].isalpha()
                or len(provider) < 2
                or len(provider) > 64
            ):
                raise ValueError("reconciliation provider key is invalid")
            if not callable(adapter):
                raise TypeError("reconciliation adapter must be callable")
            normalized[provider] = adapter
        self.reconcilers = MappingProxyType(normalized)
        self.worker_id = str(uuid4())
        self.registry = registry or CollectorRegistry()
        self.jobs_total = Counter(
            "isp_radius_payment_reconciliation_jobs_total",
            "Payment reconciliation job outcomes.", ("outcome",), registry=self.registry,
        )
        self.queue_depth = Gauge(
            "isp_radius_payment_reconciliation_queue_depth",
            "Payment reconciliation jobs by state.", ("state",), registry=self.registry,
        )
        self.oldest_pending_age = Gauge(
            "isp_radius_payment_reconciliation_oldest_pending_age_seconds",
            "Age of the oldest queued reconciliation job.", registry=self.registry,
        )
        self.worker_up = Gauge(
            "isp_radius_payment_reconciliation_worker_up",
            "Payment reconciliation worker process is running.", registry=self.registry,
        )
        self.worker_up.set(1)

    def _lease(self) -> list[dict[str, object]]:
        with self.pool.connection() as connection, connection.transaction():
            return lease_payment_reconciliation_jobs(
                connection, worker_id=self.worker_id,
                providers=tuple(self.reconcilers),
                limit=self.config.batch_size, lease_seconds=self.config.lease_seconds,
            )

    def _finish(self, job: dict[str, object], result: dict[str, str]) -> bool:
        outcome = result.get("outcome", "unknown")
        delay = retry_delay(
            int(job["attempts"]), base=self.config.retry_base_seconds,
            maximum=self.config.retry_max_seconds,
        )
        with self.pool.connection() as connection, connection.transaction():
            return finish_payment_reconciliation_job(
                connection, job=job, outcome=outcome,
                error_code=result.get("error_code"),
                provider_status=result.get("provider_status"),
                retry_after_seconds=delay,
                correlation_id=result.get("correlation_id"),
            )

    def _process(self, job: dict[str, object]) -> None:
        provider = job.get("provider")
        reconcile = self.reconcilers.get(provider) if isinstance(provider, str) else None
        if reconcile is None:
            # Defensive guard: provider-filtered leasing should make this unreachable.
            logger.error(
                "payment_reconciliation_unregistered_provider job_id=%s provider=%s",
                job["id"], provider,
            )
            result = {"outcome": "review_required", "error_code": "adapter_registry_mismatch"}
        else:
            try:
                result = reconcile(job)
            except (TimeoutError, OSError, psycopg.Error):
                logger.warning("payment_reconciliation_transient_error job_id=%s", job["id"])
                result = {"outcome": "provider_unavailable", "error_code": "provider_unavailable"}
            except Exception:
                logger.exception("payment_reconciliation_adapter_error job_id=%s", job["id"])
                result = {"outcome": "unknown", "error_code": "adapter_internal_error"}
        if not isinstance(result, dict):
            result = {"outcome": "review_required", "error_code": "adapter_invalid_result"}
        try:
            finished = self._finish(job, result)
        except ValueError:
            logger.warning("payment_reconciliation_invalid_adapter_result job_id=%s", job["id"])
            result = {"outcome": "review_required", "error_code": "adapter_invalid_result"}
            try:
                finished = self._finish(job, result)
            except (ValueError, psycopg.Error):
                logger.exception("payment_reconciliation_finish_error job_id=%s", job["id"])
                return
        except psycopg.Error:
            logger.exception("payment_reconciliation_finish_error job_id=%s", job["id"])
            return
        if not finished:
            logger.warning("payment_reconciliation_stale_lease job_id=%s", job["id"])
            return
        metric_outcome = result.get("outcome", "unknown")
        if metric_outcome not in {
            "confirmed", "pending", "failed", "cancelled", "unknown",
            "review_required", "provider_unavailable", "unsupported",
        }:
            metric_outcome = "unknown"
        self.jobs_total.labels(outcome=metric_outcome).inc()

    def run_cycle(self) -> int:
        if not self.reconcilers:
            # Do not recover or consume work until at least one server-owned adapter is registered.
            return 0
        with self.pool.connection() as connection, connection.transaction():
            recover_expired_payment_reconciliation_leases(
                connection, providers=tuple(self.reconcilers),
                max_attempts=self.config.max_attempts,
            )
        jobs = self._lease()
        for job in jobs:
            self._process(job)
        return len(jobs)

    def refresh_metrics(self) -> None:
        try:
            with self.pool.connection() as connection:
                rows = connection.execute(
                    """SELECT status, count(*)
                         FROM payment_gateway_reconciliation_jobs
                        GROUP BY status"""
                ).fetchall()
                oldest = connection.execute(
                    """SELECT COALESCE(
                               EXTRACT(EPOCH FROM now() - min(created_at)), 0
                           )
                         FROM payment_gateway_reconciliation_jobs
                        WHERE status IN ('queued', 'retry_wait')"""
                ).fetchone()
            self.database_up.set(1)
            known_states = (
                "queued", "leased", "retry_wait", "completed",
                "review_required", "dead_letter", "cancelled",
            )
            counts = {str(status): int(count) for status, count in rows}
            for state in known_states:
                self.queue_depth.labels(state=state).set(counts.get(state, 0))
            self.oldest_pending_age.set(float(oldest[0] or 0))
        except Exception:
            self.database_up.set(0)
            self.worker_errors.labels(reason="metrics_refresh_failed").inc()
            logger.exception("payment_reconciliation_metrics_refresh_failed")

    def run_forever(self, stop_event: Event) -> None:
        while not stop_event.is_set():
            started = time.monotonic()
            try:
                self.run_cycle()
                self.last_cycle_timestamp.set(time.time())
            except (psycopg.Error, OSError):
                self.worker_errors.labels(reason="cycle_failed").inc()
                logger.exception("payment_reconciliation_cycle_failed")
            self.refresh_metrics()
            stop_event.wait(max(0.1, self.config.poll_interval - (time.monotonic() - started)))


def main() -> int:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    config = config_from_environment()
    provider_flags = {
        "sslcommerz": os.environ.get(
            "PAYMENT_RECONCILIATION_SSLCOMMERZ_ENABLED", "false"
        ).strip().lower(),
        "stripe": os.environ.get(
            "PAYMENT_RECONCILIATION_STRIPE_ENABLED", "false"
        ).strip().lower(),
        "bkash": os.environ.get(
            "PAYMENT_RECONCILIATION_BKASH_ENABLED", "false"
        ).strip().lower(),
    }
    invalid_flags = [name for name, value in provider_flags.items() if value not in {"true", "false"}]
    if invalid_flags:
        raise RuntimeError("Payment reconciliation provider flags must be true or false")
    enabled_providers = {
        name: value == "true" for name, value in provider_flags.items()
    }
    if not any(enabled_providers.values()):
        raise SystemExit(
            "Payment reconciliation worker is disabled; explicitly enable a certified provider"
        )

    # Resolve the KMS-backed provider at startup so a missing optional dependency,
    # key ID, region or KMS permission fails before any queue job is leased.
    from isp_radius.security.aws_kms import payment_gateway_credential_key_provider
    from isp_radius.worker.payment_reconciliation_registry import (
        create_server_owned_reconciliation_registry,
    )

    key_provider = payment_gateway_credential_key_provider()
    pool = ConnectionPool(
        conninfo=config.database_url, min_size=1, max_size=4, timeout=5,
        open=False, name="isp-radius-payment-reconciliation-worker",
    )
    stopping = Event()

    def request_stop(_signum, _frame):
        stopping.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    pool.open(wait=True, timeout=10)
    worker = PaymentReconciliationWorker(
        pool=pool,
        config=config,
        reconcilers=create_server_owned_reconciliation_registry(
            pool=pool,
            sslcommerz_enabled=enabled_providers["sslcommerz"],
            stripe_enabled=enabled_providers["stripe"],
            bkash_enabled=enabled_providers["bkash"],
            credential_key_provider_factory=lambda: key_provider,
        ),
    )
    try:
        start_http_server(config.metrics_port, addr=config.metrics_host, registry=worker.registry)
        worker.run_forever(stopping)
    finally:
        worker.worker_up.set(0)
        pool.close()
    return 0


if __name__ == "__main__":
    main()
