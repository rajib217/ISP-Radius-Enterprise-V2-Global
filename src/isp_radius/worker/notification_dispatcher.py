"""Durable SMTP delivery worker for non-secret operator security notifications."""
from __future__ import annotations

import logging
import os
import signal
import smtplib
import ssl
import time
from dataclasses import dataclass
from email.message import EmailMessage

from prometheus_client import CollectorRegistry, Counter, Gauge, start_http_server
from psycopg_pool import ConnectionPool

from isp_radius.persistence.operator_repository import (
    finish_operator_security_notification,
    get_operator_notification_queue_metrics,
    lease_operator_security_notifications,
)

logger = logging.getLogger("isp_radius.notification_worker")

_EVENT_TEXT = {
    "mfa.recovery_code.redeemed": (
        "A recovery code was used to sign in to your ISP RADIUS operator account.",
        "If this was not you, contact your system administrator immediately.",
    ),
    "mfa.factor_reset.requested": (
        "A multi-factor authentication reset was requested for your operator account.",
        "If you did not request this, contact your system administrator.",
    ),
    "mfa.factor_reset.completed": (
        "Your multi-factor authentication factors were reset by an authorized administrator.",
        "Sign in and enroll a new factor. Existing sessions may have been revoked.",
    ),
    "mfa.privileged_provisioning.pending_approval": (
        "A privileged MFA enrollment invitation is awaiting a second administrator's approval.",
        "No enrollment token or authentication secret is included in this message.",
    ),
    "mfa.privileged_provisioning.approved": (
        "A privileged MFA enrollment invitation was approved by a second administrator.",
        "Complete enrollment using the secure invitation flow provided by your administrator.",
    ),
    "mfa.provisioning_invitation.revoked": (
        "An administrator revoked an MFA enrollment invitation for your operator account.",
        "If you still need to enroll an authenticator, contact your system administrator.",
    ),
    "billing.risk_review.requested": (
        "A payment gateway transaction is awaiting your independent risk review.",
        "Open the operator console to inspect the tenant-scoped provider evidence. Do not approve a review you requested.",
    ),
    "billing.risk_review.cleared": (
        "Your requested payment gateway risk review was cleared by another operator.",
        "The review decision does not itself post a payment or credit a subscriber balance.",
    ),
    "billing.risk_review.rejected": (
        "Your requested payment gateway risk review was rejected by another operator.",
        "No payment or subscriber credit was posted. Contact an authorized administrator if further investigation is required.",
    ),
}


@dataclass(frozen=True, slots=True)
class NotificationWorkerConfig:
    database_url: str
    smtp_host: str
    smtp_from: str
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_ssl: bool = False
    batch_size: int = 10
    poll_interval: float = 2.0
    lease_seconds: int = 60
    max_attempts: int = 8
    retry_base_seconds: int = 5
    retry_max_seconds: int = 900
    metrics_host: str = "127.0.0.1"
    metrics_port: int = 9108

    def __post_init__(self) -> None:
        if not self.database_url or not self.smtp_host or not self.smtp_from:
            raise ValueError("DATABASE_URL, SMTP_HOST and SMTP_FROM are required")
        if not 1 <= self.smtp_port <= 65535:
            raise ValueError("SMTP_PORT is invalid")
        if not 1 <= self.batch_size <= 100 or not 5 <= self.lease_seconds <= 300:
            raise ValueError("worker batch or lease bounds are invalid")
        if not 1 <= self.max_attempts <= 20:
            raise ValueError("max_attempts must be between 1 and 20")
        if not 0.1 <= self.poll_interval <= 60:
            raise ValueError("poll_interval must be between 0.1 and 60 seconds")
        if not 1 <= self.retry_base_seconds <= self.retry_max_seconds <= 3600:
            raise ValueError("retry backoff bounds are invalid")
        if not self.metrics_host or not 1 <= self.metrics_port <= 65535:
            raise ValueError("notification worker metrics bind settings are invalid")
        if bool(self.smtp_username) != bool(self.smtp_password):
            raise ValueError("SMTP username and password must be configured together")


def config_from_environment() -> NotificationWorkerConfig:
    def integer(name: str, default: int) -> int:
        try:
            return int(os.environ.get(name, str(default)))
        except ValueError as exc:
            raise RuntimeError(f"{name} must be an integer") from exc

    return NotificationWorkerConfig(
        database_url=os.environ.get("DATABASE_URL", ""),
        smtp_host=os.environ.get("SMTP_HOST", ""),
        smtp_from=os.environ.get("SMTP_FROM", ""),
        smtp_port=integer("SMTP_PORT", 587),
        smtp_username=os.environ.get("SMTP_USERNAME") or None,
        smtp_password=os.environ.get("SMTP_PASSWORD") or None,
        smtp_ssl=os.environ.get("SMTP_USE_SSL", "false").lower() == "true",
        batch_size=integer("OPERATOR_NOTIFICATION_BATCH_SIZE", 10),
        poll_interval=float(os.environ.get("OPERATOR_NOTIFICATION_POLL_INTERVAL", "2")),
        lease_seconds=integer("OPERATOR_NOTIFICATION_LEASE_SECONDS", 60),
        max_attempts=integer("OPERATOR_NOTIFICATION_MAX_ATTEMPTS", 8),
        retry_base_seconds=integer("OPERATOR_NOTIFICATION_RETRY_BASE_SECONDS", 5),
        retry_max_seconds=integer("OPERATOR_NOTIFICATION_RETRY_MAX_SECONDS", 900),
        metrics_host=os.environ.get("OPERATOR_NOTIFICATION_METRICS_HOST", "127.0.0.1"),
        metrics_port=integer("OPERATOR_NOTIFICATION_METRICS_PORT", 9108),
    )


def retry_delay(attempt: int, *, base: int, maximum: int) -> int:
    if attempt < 1:
        raise ValueError("attempt must be positive")
    return min(maximum, base * (2 ** min(attempt - 1, 20)))


class SMTPNotificationSender:
    def __init__(self, config: NotificationWorkerConfig) -> None:
        self.config = config

    def send(
        self, recipient: str, event_type: str, *, notification_id: str | None = None,
    ) -> None:
        if event_type not in _EVENT_TEXT:
            raise ValueError("unsupported notification event")
        subject, detail = _EVENT_TEXT[event_type]
        message = EmailMessage()
        message["From"] = self.config.smtp_from
        message["To"] = recipient
        message["Subject"] = f"ISP RADIUS security alert: {subject}"
        if notification_id is not None:
            # Stable across retries. SMTP itself cannot guarantee deduplicated delivery.
            message["Message-ID"] = f"<{notification_id}@isp-radius.local>"
            message["X-ISP-RADIUS-Notification-ID"] = notification_id
        message.set_content(
            f"{subject}\n\n{detail}\n\n"
            "This is an automated security notification. Do not reply."
        )
        context = ssl.create_default_context()
        if self.config.smtp_ssl:
            with smtplib.SMTP_SSL(
                self.config.smtp_host, self.config.smtp_port, timeout=10,
                context=context,
            ) as client:
                self._authenticate(client)
                client.send_message(message)
        else:
            with smtplib.SMTP(self.config.smtp_host, self.config.smtp_port, timeout=10) as client:
                client.ehlo()
                client.starttls(context=context)
                client.ehlo()
                self._authenticate(client)
                client.send_message(message)

    def _authenticate(self, client: smtplib.SMTP) -> None:
        if self.config.smtp_username:
            client.login(self.config.smtp_username, self.config.smtp_password or "")


class OperatorNotificationWorker:
    def __init__(self, *, pool: ConnectionPool, config: NotificationWorkerConfig, sender=None,
                 registry: CollectorRegistry | None = None):
        self.pool = pool
        self.config = config
        self.sender = sender or SMTPNotificationSender(config)
        self.registry = registry or CollectorRegistry()
        self.deliveries = Counter(
            "isp_radius_notification_deliveries_total", "Notification delivery outcomes.",
            labelnames=("outcome",), registry=self.registry,
        )
        self.queue_depth = Gauge(
            "isp_radius_notification_queue_depth", "Notification queue depth by state.",
            labelnames=("state",), registry=self.registry,
        )
        self.oldest_pending_age = Gauge(
            "isp_radius_notification_oldest_pending_age_seconds",
            "Age in seconds of the oldest pending security notification.",
            registry=self.registry,
        )
        self.pending_age_quantile = Gauge(
            "isp_radius_notification_pending_age_seconds",
            "Pending notification age quantiles in seconds.",
            labelnames=("quantile",), registry=self.registry,
        )
        self.oldest_processing_age = Gauge(
            "isp_radius_notification_oldest_processing_age_seconds",
            "Age in seconds of the oldest notification currently being processed.",
            registry=self.registry,
        )
        self.worker_up = Gauge(
            "isp_radius_notification_worker_up", "Worker process is running.", registry=self.registry,
        )
        self.database_up = Gauge(
            "isp_radius_notification_database_up", "Database connectivity status.", registry=self.registry,
        )
        self.last_success_timestamp = Gauge(
            "isp_radius_notification_last_success_timestamp_seconds",
            "Unix timestamp of the last successful notification delivery.", registry=self.registry,
        )
        self.delivery_errors = Counter(
            "isp_radius_notification_delivery_errors_total", "Notification delivery errors.",
            labelnames=("reason",), registry=self.registry,
        )
        self.lease_reclaims = Counter(
            "isp_radius_notification_lease_reclaims_total",
            "Notifications reclaimed after a previous worker lease expired.",
            registry=self.registry,
        )
        self.lease_ack_rejections = Counter(
            "isp_radius_notification_lease_ack_rejections_total",
            "Notification acknowledgements rejected because the lease is no longer valid.",
            registry=self.registry,
        )
        self.expired_processing_leases = Gauge(
            "isp_radius_notification_expired_processing_leases",
            "Processing notifications whose leases expired and await reclaim.",
            registry=self.registry,
        )
        self.worker_up.set(1)

    def _lease(self):
        with self.pool.connection() as connection, connection.transaction():
            return lease_operator_security_notifications(
                connection, limit=self.config.batch_size,
                lease_seconds=self.config.lease_seconds,
                max_attempts=self.config.max_attempts,
            )

    def _finish(self, row, outcome: str, *, delay: int | None = None, error: str | None = None):
        notification_id, _tenant_id, _recipient_id, _event, _payload, _attempts, lease = row
        with self.pool.connection() as connection, connection.transaction():
            finished = finish_operator_security_notification(
                connection, notification_id=str(notification_id), lease_token=str(lease),
                outcome=outcome, retry_after_seconds=delay, error_code=error,
            )
        if not finished:
            self.lease_ack_rejections.inc()
        return finished

    def _record_delivery_failure(self, row, *, reason: str, permanent: bool = False) -> None:
        notification_id, _tenant_id, _recipient_id, _event, _payload, attempts, _lease = row
        exhausted = int(attempts) >= self.config.max_attempts
        if permanent:
            outcome, error = "dead_letter", "smtp_permanent_failure"
        elif exhausted:
            outcome, error = "dead_letter", "delivery_attempts_exhausted"
        else:
            outcome, error = "retry", reason
        if outcome == "retry":
            self._finish(
                row, outcome,
                delay=retry_delay(
                    int(attempts), base=self.config.retry_base_seconds,
                    maximum=self.config.retry_max_seconds,
                ),
                error=error,
            )
        else:
            self._finish(row, outcome, error=error)
        self.deliveries.labels(outcome=outcome).inc()
        self.delivery_errors.labels(reason=reason).inc()
        logger.warning(
            "operator_notification_delivery_failed id=%s outcome=%s reason=%s",
            notification_id, outcome, reason,
        )

    def _deliver_one(self, row) -> None:
        notification_id, tenant_id, recipient_id, event_type, _payload, attempts, _lease = row
        try:
            with self.pool.connection() as connection:
                cursor = connection.cursor()
                try:
                    cursor.execute(
                        """SELECT u.email FROM operator_users AS u
                             JOIN operator_tenant_memberships AS membership
                               ON membership.user_id = u.id AND membership.tenant_id = %s
                            WHERE u.id = %s AND u.status = 'active'
                              AND membership.status = 'active'""",
                        (tenant_id, recipient_id),
                    )
                    recipient = cursor.fetchone()
                finally:
                    cursor.close()
            if recipient is None or not recipient[0]:
                self._finish(row, "dead_letter", error="recipient_unavailable")
                self.deliveries.labels(outcome="dead_letter").inc()
                self.delivery_errors.labels(reason="recipient_unavailable").inc()
                return
            self.sender.send(
                str(recipient[0]), str(event_type), notification_id=str(notification_id),
            )
        except smtplib.SMTPRecipientsRefused as exc:
            codes = [int(response[0]) for response in exc.recipients.values()]
            self._record_delivery_failure(
                row, reason="smtp_recipient_refused",
                permanent=bool(codes) and all(500 <= code < 600 for code in codes),
            )
            return
        except smtplib.SMTPResponseException as exc:
            self._record_delivery_failure(
                row, reason="smtp_delivery_failed",
                permanent=500 <= int(exc.smtp_code) < 600,
            )
            return
        except (OSError, smtplib.SMTPException, TimeoutError):
            self._record_delivery_failure(row, reason="smtp_delivery_failed")
            logger.exception("operator_notification_delivery_failed id=%s", notification_id)
            return
        except Exception:
            if int(attempts) >= self.config.max_attempts:
                self._finish(row, "dead_letter", error="delivery_attempts_exhausted")
            else:
                self._finish(
                    row, "retry",
                    delay=retry_delay(
                        int(attempts), base=self.config.retry_base_seconds,
                        maximum=self.config.retry_max_seconds,
                    ),
                    error="worker_internal_error",
                )
            self.deliveries.labels(outcome="dead_letter" if int(attempts) >= self.config.max_attempts else "retry").inc()
            self.delivery_errors.labels(reason="worker_internal_error").inc()
            logger.exception("operator_notification_worker_error id=%s", notification_id)
            return
        if not self._finish(row, "delivered"):
            logger.warning("operator_notification_lease_lost_after_send id=%s", notification_id)
        else:
            self.deliveries.labels(outcome="delivered").inc()
            self.last_success_timestamp.set(time.time())

    def refresh_metrics(self) -> None:
        try:
            with self.pool.connection() as connection:
                (
                    pending, processing, dead_letter, oldest_pending_age,
                    pending_age_p50, pending_age_p95, oldest_processing_age,
                    expired_processing_leases,
                ) = get_operator_notification_queue_metrics(connection)
            self.database_up.set(1)
            for state, value in (
                ("pending", pending), ("processing", processing), ("dead_letter", dead_letter),
            ):
                self.queue_depth.labels(state=state).set(value)
            self.oldest_pending_age.set(oldest_pending_age)
            self.pending_age_quantile.labels(quantile="0.50").set(pending_age_p50)
            self.pending_age_quantile.labels(quantile="0.95").set(pending_age_p95)
            self.oldest_processing_age.set(oldest_processing_age)
            self.expired_processing_leases.set(expired_processing_leases)
        except Exception:
            self.database_up.set(0)
            self.delivery_errors.labels(reason="metrics_database_query_failed").inc()
            logger.exception("operator_notification_metrics_refresh_failed")

    def run_once(self) -> int:
        self.refresh_metrics()
        rows = self._lease()
        for row in rows:
            if int(row[5]) > 1:
                self.lease_reclaims.inc()
            self._deliver_one(row)
        return len(rows)

    def run_forever(self, should_stop) -> None:
        while not should_stop():
            started = time.monotonic()
            try:
                processed = self.run_once()
            except Exception:
                logger.exception("operator_notification_worker_cycle_failed")
                processed = 0
            self.refresh_metrics()
            if processed == 0:
                time.sleep(max(0.1, self.config.poll_interval - (time.monotonic() - started)))


def main() -> int:
    config = config_from_environment()
    pool = ConnectionPool(
        conninfo=config.database_url, min_size=1, max_size=4, timeout=5,
        open=False, name="isp-radius-notification-worker",
    )
    stopping = False

    def request_stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    pool.open(wait=True, timeout=10)
    worker = OperatorNotificationWorker(pool=pool, config=config)
    try:
        start_http_server(config.metrics_port, addr=config.metrics_host, registry=worker.registry)
        worker.run_forever(
            should_stop=lambda: stopping,
        )
    finally:
        worker.worker_up.set(0)
        pool.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
