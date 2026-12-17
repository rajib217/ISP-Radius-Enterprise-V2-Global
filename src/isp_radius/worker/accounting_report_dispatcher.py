"""Durable scheduler and SMTP worker for tenant accounting report exports."""
from __future__ import annotations

import json
import logging
import os
import signal
import smtplib
import ssl
import time
from datetime import UTC, datetime
from email.message import EmailMessage
from uuid import uuid4

import psycopg
from prometheus_client import CollectorRegistry, Counter, Gauge, start_http_server
from psycopg_pool import ConnectionPool

from isp_radius.billing.financial_statement_xlsx import (
    render_balance_sheet_xlsx,
    render_cash_flow_statement_xlsx,
    render_income_statement_xlsx,
)
from isp_radius.billing.report_schedules import next_occurrence, report_period
from isp_radius.billing.reports import (
    get_balance_sheet,
    get_cash_flow_statement,
    get_income_statement,
)
from isp_radius.worker.notification_dispatcher import retry_delay

logger = logging.getLogger("isp_radius.accounting_report_worker")
_MAX_REPORT_ROWS = 500


def _enqueue_due_schedules(connection: psycopg.Connection) -> int:
    schedules = connection.execute(
        """SELECT id, tenant_id, recipient_user_id, report_type, frequency,
                  timezone, send_time, weekday, month_day, next_run_at
             FROM accounting_report_schedules
            WHERE is_active = true AND next_run_at <= now()
            ORDER BY next_run_at, id
            FOR UPDATE SKIP LOCKED
            LIMIT 50"""
    ).fetchall()
    created = 0
    now = datetime.now(UTC)
    for row in schedules:
        (
            schedule_id, tenant_id, recipient_user_id, report_type, frequency,
            timezone, send_time, weekday, month_day, scheduled_for,
        ) = row
        date_from, date_to = report_period(
            frequency=frequency, scheduled_for=scheduled_for, timezone=timezone,
        )
        delivery_id = str(uuid4())
        connection.execute(
            """INSERT INTO accounting_report_deliveries (
                   id, schedule_id, tenant_id, recipient_user_id, report_type,
                   report_format, scheduled_for, date_from, date_to, as_of
               ) VALUES (%s, %s, %s, %s, %s, 'xlsx', %s, %s, %s, %s)
               ON CONFLICT (schedule_id, scheduled_for) DO NOTHING""",
            (
                delivery_id, schedule_id, tenant_id, recipient_user_id, report_type,
                scheduled_for, None if report_type == "balance_sheet" else date_from,
                None if report_type == "balance_sheet" else date_to,
                date_to if report_type == "balance_sheet" else None,
            ),
        )
        next_run = next_occurrence(
            after=max(now, scheduled_for), frequency=frequency, timezone=timezone,
            send_time=send_time, weekday=weekday, month_day=month_day,
        )
        connection.execute(
            """UPDATE accounting_report_schedules
                  SET next_run_at = %s, last_run_at = %s, updated_at = now()
                WHERE id = %s""",
            (next_run, scheduled_for, schedule_id),
        )
        created += 1
    return created


def _lease_deliveries(
    connection: psycopg.Connection, *, limit: int = 10, lease_seconds: int = 300,
    max_attempts: int = 8,
):
    connection.execute(
        """UPDATE accounting_report_deliveries
              SET status = 'dead_letter', lease_token = NULL, lease_expires_at = NULL,
                  last_error_code = 'max_attempts_exhausted'
            WHERE attempts >= %s AND (
                (status = 'pending' AND next_attempt_at <= now())
                OR (status = 'processing' AND lease_expires_at <= now())
            )""",
        (max_attempts,),
    )
    return connection.execute(
        """WITH candidates AS (
               SELECT id FROM accounting_report_deliveries
                WHERE attempts < %s AND (
                    (status = 'pending' AND next_attempt_at <= now())
                    OR (status = 'processing' AND lease_expires_at <= now())
                )
                ORDER BY next_attempt_at, created_at, id
                LIMIT %s FOR UPDATE SKIP LOCKED
           )
           UPDATE accounting_report_deliveries AS delivery
              SET status = 'processing', attempts = delivery.attempts + 1,
                  lease_token = gen_random_uuid(),
                  lease_expires_at = now() + (%s * interval '1 second')
             FROM candidates
            WHERE delivery.id = candidates.id
           RETURNING delivery.id, delivery.tenant_id, delivery.recipient_user_id,
                     delivery.report_type, delivery.date_from, delivery.date_to,
                     delivery.as_of, delivery.attempts, delivery.lease_token""",
        (max_attempts, limit, lease_seconds),
    ).fetchall()


def _finish_delivery(
    connection: psycopg.Connection, *, delivery_id: str, lease_token: str,
    outcome: str, delay: int | None = None, error: str | None = None,
) -> bool:
    if outcome not in {"delivered", "retry", "dead_letter"}:
        raise ValueError("invalid delivery outcome")
    status = {"delivered": "delivered", "retry": "pending", "dead_letter": "dead_letter"}[outcome]
    row = connection.execute(
        """UPDATE accounting_report_deliveries
              SET status = %s,
                  delivered_at = CASE WHEN %s = 'delivered' THEN now() ELSE NULL END,
                  next_attempt_at = CASE WHEN %s = 'retry'
                      THEN now() + (%s * interval '1 second') ELSE next_attempt_at END,
                  lease_token = NULL, lease_expires_at = NULL, last_error_code = %s
            WHERE id = %s AND status = 'processing' AND lease_token = %s
            RETURNING id, tenant_id""",
        (status, outcome, outcome, delay or 0, error, delivery_id, lease_token),
    ).fetchone()
    if row is None:
        return False
    connection.execute(
        """INSERT INTO operator_audit_events (
               id, tenant_id, actor_kind, action, target_type, target_id, metadata
           ) VALUES (%s, %s, 'system', %s, 'accounting_report_delivery', %s, %s::jsonb)""",
        (
            str(uuid4()), row[1], f"accounting.report_delivery.{outcome}",
            str(row[0]), json.dumps({"error_code": error} if error else {}),
        ),
    )
    return True


class AccountingReportDeliveryWorker:
    def __init__(
        self, *, pool: ConnectionPool, smtp_host: str, smtp_from: str,
        smtp_port: int = 587, smtp_username: str | None = None,
        smtp_password: str | None = None, batch_size: int = 10,
        poll_interval: float = 2.0, max_attempts: int = 8,
        retry_base_seconds: int = 5, retry_max_seconds: int = 900,
        registry: CollectorRegistry | None = None,
    ) -> None:
        if not smtp_host or not smtp_from or not 1 <= smtp_port <= 65535:
            raise ValueError("SMTP_HOST, SMTP_FROM and a valid SMTP_PORT are required")
        if bool(smtp_username) != bool(smtp_password):
            raise ValueError("SMTP username and password must be configured together")
        if not 1 <= batch_size <= 50 or not 1 <= max_attempts <= 20:
            raise ValueError("invalid report worker batch or retry settings")
        if not 0.1 <= poll_interval <= 60:
            raise ValueError("poll interval must be between 0.1 and 60 seconds")
        if not 1 <= retry_base_seconds <= retry_max_seconds <= 3600:
            raise ValueError("invalid report delivery retry backoff bounds")
        self.pool = pool
        self.smtp_host = smtp_host
        self.smtp_from = smtp_from
        self.smtp_port = smtp_port
        self.smtp_username = smtp_username
        self.smtp_password = smtp_password
        self.batch_size = batch_size
        self.poll_interval = poll_interval
        self.max_attempts = max_attempts
        self.retry_base_seconds = retry_base_seconds
        self.retry_max_seconds = retry_max_seconds
        self.registry = registry or CollectorRegistry()
        self.deliveries = Counter(
            "isp_radius_accounting_report_deliveries_total",
            "Scheduled accounting report delivery outcomes.", ("outcome",),
            registry=self.registry,
        )
        self.errors = Counter(
            "isp_radius_accounting_report_delivery_errors_total",
            "Scheduled accounting report delivery errors.", ("reason",),
            registry=self.registry,
        )
        self.queue_depth = Gauge(
            "isp_radius_accounting_report_queue_depth",
            "Scheduled accounting report deliveries by state.", ("state",),
            registry=self.registry,
        )
        self.worker_up = Gauge(
            "isp_radius_accounting_report_worker_up",
            "Scheduled accounting report worker process is running.",
            registry=self.registry,
        )
        self.database_up = Gauge(
            "isp_radius_accounting_report_database_up",
            "Scheduled accounting report worker database connectivity.",
            registry=self.registry,
        )
        self.worker_up.set(1)

    def _render(self, connection, row):
        delivery_id, tenant_id, recipient_user_id, report_type, date_from, date_to, as_of, attempts, lease = row
        recipient = connection.execute(
            """SELECT user_record.email
                 FROM operator_users user_record
                 JOIN operator_tenant_memberships membership
                   ON membership.user_id = user_record.id
                WHERE user_record.id = %s AND user_record.status = 'active'
                  AND membership.tenant_id = %s AND membership.status = 'active'
                  AND membership.role IN ('owner', 'admin', 'billing', 'viewer')""",
            (recipient_user_id, tenant_id),
        ).fetchone()
        if recipient is None or not recipient[0]:
            raise PermanentDeliveryError("recipient_unavailable")
        if report_type == "balance_sheet":
            report = get_balance_sheet(connection, tenant_id=str(tenant_id), as_of=as_of)
            count = sum(len(report[key]) for key in ("assets", "liabilities", "equity_accounts"))
            if count > _MAX_REPORT_ROWS:
                raise PermanentDeliveryError("report_row_limit_exceeded")
            content = render_balance_sheet_xlsx(report)
            filename = f"balance-sheet-{as_of.isoformat()}.xlsx"
            subject = f"Balance Sheet as of {as_of.isoformat()}"
        elif report_type == "income_statement":
            report = get_income_statement(
                connection, tenant_id=str(tenant_id), date_from=date_from, date_to=date_to,
            )
            if len(report["accounts"]) > _MAX_REPORT_ROWS:
                raise PermanentDeliveryError("report_row_limit_exceeded")
            content = render_income_statement_xlsx(report)
            filename = f"income-statement-{date_from.isoformat()}-to-{date_to.isoformat()}.xlsx"
            subject = f"Income Statement {date_from.isoformat()} to {date_to.isoformat()}"
        elif report_type == "cash_flow_statement":
            report = get_cash_flow_statement(
                connection, tenant_id=str(tenant_id), date_from=date_from, date_to=date_to,
            )
            if len(report["cash_accounts"]) > _MAX_REPORT_ROWS:
                raise PermanentDeliveryError("report_row_limit_exceeded")
            content = render_cash_flow_statement_xlsx(report)
            filename = f"cash-flow-statement-{date_from.isoformat()}-to-{date_to.isoformat()}.xlsx"
            subject = f"Cash Flow Statement {date_from.isoformat()} to {date_to.isoformat()}"
        else:
            raise PermanentDeliveryError("unsupported_report_type")
        return str(recipient[0]), content, filename, subject

    def _send(
        self, delivery_id: str, recipient: str, content: bytes, filename: str, subject: str,
    ) -> None:
        message = EmailMessage()
        message["From"] = self.smtp_from
        message["To"] = recipient
        message["Subject"] = f"ISP RADIUS scheduled report: {subject}"
        message["Message-ID"] = f"<{delivery_id}@isp-radius.local>"
        message["X-ISP-RADIUS-Delivery-ID"] = delivery_id
        message.set_content(
            "Your scheduled accounting report is attached.\n\n"
            "This report contains tenant financial information. Keep it secure."
        )
        message.add_attachment(
            content,
            maintype="application",
            subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename=filename,
        )
        context = ssl.create_default_context()
        with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=15) as client:
            client.ehlo()
            client.starttls(context=context)
            client.ehlo()
            if self.smtp_username:
                client.login(self.smtp_username, self.smtp_password or "")
            client.send_message(message)

    def _deliver_one(self, row) -> None:
        delivery_id, _tenant, _recipient, _report_type, _from, _to, _as_of, attempts, lease = row
        try:
            with self.pool.connection() as connection:
                recipient, content, filename, subject = self._render(connection, row)
            self._send(str(delivery_id), recipient, content, filename, subject)
        except (PermanentDeliveryError, ValueError, LookupError) as exc:
            reason = str(exc)[:80] or "report_configuration_invalid"
            with self.pool.connection() as connection, connection.transaction():
                _finish_delivery(
                    connection, delivery_id=str(delivery_id), lease_token=str(lease),
                    outcome="dead_letter", error=reason,
                )
            self.deliveries.labels(outcome="dead_letter").inc()
            self.errors.labels(reason=reason).inc()
            return
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPResponseException) as exc:
            code = (
                int(exc.smtp_code) if isinstance(exc, smtplib.SMTPResponseException)
                else max((int(item[0]) for item in exc.recipients.values()), default=451)
            )
            permanent = 500 <= code < 600
            outcome = "dead_letter" if permanent or int(attempts) >= self.max_attempts else "retry"
            delay = retry_delay(
                int(attempts), base=self.retry_base_seconds, maximum=self.retry_max_seconds,
            ) if outcome == "retry" else None
            with self.pool.connection() as connection, connection.transaction():
                _finish_delivery(
                    connection, delivery_id=str(delivery_id), lease_token=str(lease),
                    outcome=outcome, delay=delay, error="smtp_recipient_or_response_error",
                )
            self.deliveries.labels(outcome=outcome).inc()
            self.errors.labels(reason="smtp_delivery_failed").inc()
            return
        except (OSError, smtplib.SMTPException, TimeoutError):
            outcome = "dead_letter" if int(attempts) >= self.max_attempts else "retry"
            delay = retry_delay(
                int(attempts), base=self.retry_base_seconds, maximum=self.retry_max_seconds,
            ) if outcome == "retry" else None
            with self.pool.connection() as connection, connection.transaction():
                _finish_delivery(
                    connection, delivery_id=str(delivery_id), lease_token=str(lease),
                    outcome=outcome, delay=delay, error="smtp_delivery_failed",
                )
            self.deliveries.labels(outcome=outcome).inc()
            self.errors.labels(reason="smtp_delivery_failed").inc()
            logger.exception("accounting_report_delivery_failed id=%s", delivery_id)
            return
        except Exception:
            outcome = "dead_letter" if int(attempts) >= self.max_attempts else "retry"
            delay = retry_delay(
                int(attempts), base=self.retry_base_seconds, maximum=self.retry_max_seconds,
            ) if outcome == "retry" else None
            with self.pool.connection() as connection, connection.transaction():
                _finish_delivery(
                    connection, delivery_id=str(delivery_id), lease_token=str(lease),
                    outcome=outcome, delay=delay, error="report_generation_or_worker_error",
                )
            self.deliveries.labels(outcome=outcome).inc()
            self.errors.labels(reason="report_generation_or_worker_error").inc()
            logger.exception("accounting_report_worker_error id=%s", delivery_id)
            return
        with self.pool.connection() as connection, connection.transaction():
            finished = _finish_delivery(
                connection, delivery_id=str(delivery_id), lease_token=str(lease),
                outcome="delivered",
            )
        if finished:
            self.deliveries.labels(outcome="delivered").inc()
        else:
            logger.warning("accounting_report_lease_lost_after_send id=%s", delivery_id)

    def refresh_metrics(self) -> None:
        try:
            with self.pool.connection() as connection:
                counts = connection.execute(
                    """SELECT status, count(*) FROM accounting_report_deliveries
                         GROUP BY status"""
                ).fetchall()
            self.database_up.set(1)
            values = {row[0]: int(row[1]) for row in counts}
            for state in ("pending", "processing", "dead_letter", "delivered"):
                self.queue_depth.labels(state=state).set(values.get(state, 0))
        except Exception:
            self.database_up.set(0)
            self.errors.labels(reason="metrics_database_query_failed").inc()
            logger.exception("accounting_report_metrics_refresh_failed")

    def run_once(self) -> int:
        with self.pool.connection() as connection, connection.transaction():
            _enqueue_due_schedules(connection)
            rows = _lease_deliveries(
                connection, limit=self.batch_size, max_attempts=self.max_attempts,
            )
        for row in rows:
            self._deliver_one(row)
        self.refresh_metrics()
        return len(rows)

    def run_forever(self, should_stop) -> None:
        while not should_stop():
            started = time.monotonic()
            try:
                processed = self.run_once()
            except Exception:
                logger.exception("accounting_report_worker_cycle_failed")
                processed = 0
            if processed == 0:
                time.sleep(max(0.1, self.poll_interval - (time.monotonic() - started)))


class PermanentDeliveryError(Exception):
    """A report cannot be delivered without changing tenant configuration."""


def main() -> int:
    database_url = os.environ.get("DATABASE_URL", "")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required")
    worker = None
    pool = ConnectionPool(
        conninfo=database_url, min_size=1, max_size=4, timeout=5,
        open=False, name="isp-radius-accounting-report-worker",
    )
    stopping = False

    def request_stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    pool.open(wait=True, timeout=10)
    try:
        worker = AccountingReportDeliveryWorker(
            pool=pool,
            smtp_host=os.environ.get("SMTP_HOST", ""),
            smtp_from=os.environ.get("SMTP_FROM", ""),
            smtp_port=int(os.environ.get("SMTP_PORT", "587")),
            smtp_username=os.environ.get("SMTP_USERNAME") or None,
            smtp_password=os.environ.get("SMTP_PASSWORD") or None,
            batch_size=int(os.environ.get("ACCOUNTING_REPORT_BATCH_SIZE", "10")),
            poll_interval=float(os.environ.get("ACCOUNTING_REPORT_POLL_INTERVAL", "2")),
            max_attempts=int(os.environ.get("ACCOUNTING_REPORT_MAX_ATTEMPTS", "8")),
            retry_base_seconds=int(os.environ.get("ACCOUNTING_REPORT_RETRY_BASE_SECONDS", "5")),
            retry_max_seconds=int(os.environ.get("ACCOUNTING_REPORT_RETRY_MAX_SECONDS", "900")),
        )
        metrics_host = os.environ.get("ACCOUNTING_REPORT_METRICS_HOST", "127.0.0.1")
        metrics_port = int(os.environ.get("ACCOUNTING_REPORT_METRICS_PORT", "9110"))
        start_http_server(metrics_port, addr=metrics_host, registry=worker.registry)
        worker.run_forever(should_stop=lambda: stopping)
    finally:
        if worker is not None:
            worker.worker_up.set(0)
        pool.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
