"""Durable email/SMS delivery worker for subscriber contact verification codes."""
from __future__ import annotations

import json
import logging
import os
import signal
import smtplib
import ssl
import time
from dataclasses import dataclass
from email.message import EmailMessage
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from psycopg_pool import ConnectionPool

from isp_radius.persistence.subscriber_contact_verification_repository import (
    finish_subscriber_contact_verification_delivery,
    lease_subscriber_contact_verification_deliveries,
)
from isp_radius.persistence.subscriber_contacts_repository import (
    get_subscriber_contact_profile_metadata,
)
from isp_radius.security.subscriber_contacts import (
    decrypt_contact_verification_code,
    decrypt_subscriber_contact_profile,
)

logger = logging.getLogger("isp_radius.contact_verification_worker")


class PermanentDeliveryError(Exception):
    """A provider rejected a delivery that will not succeed by retrying."""


@dataclass(frozen=True, slots=True)
class ContactVerificationWorkerConfig:
    database_url: str
    smtp_host: str | None
    smtp_from: str | None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_ssl: bool = False
    sms_url: str | None = None
    sms_token: str | None = None
    batch_size: int = 10
    poll_interval: float = 2.0
    lease_seconds: int = 60
    max_attempts: int = 8
    retry_base_seconds: int = 5
    retry_max_seconds: int = 900

    def __post_init__(self) -> None:
        if not self.database_url:
            raise ValueError("DATABASE_URL is required")
        if bool(self.smtp_host) != bool(self.smtp_from):
            raise ValueError("SMTP_HOST and SMTP_FROM must be configured together")
        if bool(self.smtp_username) != bool(self.smtp_password):
            raise ValueError("SMTP username and password must be configured together")
        if bool(self.sms_url) != bool(self.sms_token):
            raise ValueError("SMS URL and token must be configured together")
        if not self.smtp_host and not self.sms_url:
            raise ValueError("Configure SMTP email or subscriber contact SMS delivery")
        if not 1 <= self.smtp_port <= 65535:
            raise ValueError("SMTP_PORT is invalid")
        if not 1 <= self.batch_size <= 100 or not 5 <= self.lease_seconds <= 300:
            raise ValueError("worker batch or lease bounds are invalid")
        if not 1 <= self.max_attempts <= 8:
            raise ValueError("max_attempts must be between 1 and 8")
        if not 0.1 <= self.poll_interval <= 60:
            raise ValueError("poll_interval must be between 0.1 and 60 seconds")
        if not 1 <= self.retry_base_seconds <= self.retry_max_seconds <= 3600:
            raise ValueError("retry backoff bounds are invalid")
        if self.sms_url:
            parsed = urlsplit(self.sms_url)
            if (
                parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or len(self.sms_url) > 2048
            ):
                raise ValueError("SUBSCRIBER_CONTACT_SMS_URL must be a fixed HTTPS endpoint")

    @property
    def enabled_channels(self) -> tuple[str, ...]:
        channels = []
        if self.smtp_host:
            channels.append("email")
        if self.sms_url:
            channels.append("phone")
        return tuple(channels)


def config_from_environment() -> ContactVerificationWorkerConfig:
    def integer(name: str, default: int) -> int:
        try:
            return int(os.environ.get(name, str(default)))
        except ValueError as exc:
            raise RuntimeError(f"{name} must be an integer") from exc

    return ContactVerificationWorkerConfig(
        database_url=os.environ.get("DATABASE_URL", ""),
        smtp_host=os.environ.get("SMTP_HOST") or None,
        smtp_from=os.environ.get("SMTP_FROM") or None,
        smtp_port=integer("SMTP_PORT", 587),
        smtp_username=os.environ.get("SMTP_USERNAME") or None,
        smtp_password=os.environ.get("SMTP_PASSWORD") or None,
        smtp_ssl=os.environ.get("SMTP_USE_SSL", "false").strip().lower() == "true",
        sms_url=os.environ.get("SUBSCRIBER_CONTACT_SMS_URL") or None,
        sms_token=os.environ.get("SUBSCRIBER_CONTACT_SMS_TOKEN") or None,
        batch_size=integer("SUBSCRIBER_CONTACT_DELIVERY_BATCH_SIZE", 10),
        poll_interval=float(os.environ.get("SUBSCRIBER_CONTACT_DELIVERY_POLL_INTERVAL", "2")),
        lease_seconds=integer("SUBSCRIBER_CONTACT_DELIVERY_LEASE_SECONDS", 60),
        max_attempts=integer("SUBSCRIBER_CONTACT_DELIVERY_MAX_ATTEMPTS", 8),
        retry_base_seconds=integer("SUBSCRIBER_CONTACT_DELIVERY_RETRY_BASE_SECONDS", 5),
        retry_max_seconds=integer("SUBSCRIBER_CONTACT_DELIVERY_RETRY_MAX_SECONDS", 900),
    )


def retry_delay(attempt: int, *, base: int, maximum: int) -> int:
    if attempt < 1:
        raise ValueError("attempt must be positive")
    return min(maximum, base * (2 ** min(attempt - 1, 20)))


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ContactVerificationSender:
    """SMTP email and fixed-contract HTTPS JSON SMS delivery."""

    def __init__(self, config: ContactVerificationWorkerConfig) -> None:
        self.config = config
        self._sms_opener = build_opener(_NoRedirect())

    def send_email(self, recipient: str, code: str, *, challenge_id: str) -> None:
        if not self.config.smtp_host or not self.config.smtp_from:
            raise PermanentDeliveryError("email_delivery_not_configured")
        message = EmailMessage()
        message["From"] = self.config.smtp_from
        message["To"] = recipient
        message["Subject"] = "Your ISP RADIUS verification code"
        message["Message-ID"] = f"<{challenge_id}@isp-radius.local>"
        message.set_content(
            f"Your subscriber contact verification code is {code}.\n\n"
            "It expires in 10 minutes. If you did not request this code, ignore this message.\n"
            "Do not share this code with anyone."
        )
        context = ssl.create_default_context()
        if self.config.smtp_ssl:
            with smtplib.SMTP_SSL(
                self.config.smtp_host, self.config.smtp_port, timeout=10, context=context,
            ) as client:
                self._smtp_authenticate(client)
                client.send_message(message)
        else:
            with smtplib.SMTP(self.config.smtp_host, self.config.smtp_port, timeout=10) as client:
                client.ehlo()
                client.starttls(context=context)
                client.ehlo()
                self._smtp_authenticate(client)
                client.send_message(message)

    def send_portal_login_email(self, recipient: str, code: str, *, challenge_id: str) -> None:
        if not self.config.smtp_host or not self.config.smtp_from:
            raise PermanentDeliveryError("email_delivery_not_configured")
        message = EmailMessage()
        message["From"] = self.config.smtp_from
        message["To"] = recipient
        message["Subject"] = "Your subscriber portal sign-in code"
        message["Message-ID"] = f"<{challenge_id}@isp-radius.local>"
        message.set_content(
            f"Your subscriber portal sign-in code is {code}.\\n\\n"
            "It expires in five minutes. If you did not request this code, ignore this message.\\n"
            "Do not share this code with anyone."
        )
        context = ssl.create_default_context()
        if self.config.smtp_ssl:
            with smtplib.SMTP_SSL(
                self.config.smtp_host, self.config.smtp_port, timeout=10, context=context,
            ) as client:
                self._smtp_authenticate(client)
                client.send_message(message)
        else:
            with smtplib.SMTP(self.config.smtp_host, self.config.smtp_port, timeout=10) as client:
                client.ehlo()
                client.starttls(context=context)
                client.ehlo()
                self._smtp_authenticate(client)
                client.send_message(message)

    def send_portal_login_sms(self, recipient: str, code: str, *, challenge_id: str) -> None:
        if not self.config.sms_url or not self.config.sms_token:
            raise PermanentDeliveryError("sms_delivery_not_configured")
        body = json.dumps(
            {
                "to": recipient,
                "message": (
                    f"Your subscriber portal sign-in code is {code}. "
                    "It expires in five minutes. Do not share it."
                ),
                "reference": challenge_id,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        request = Request(
            self.config.sms_url, data=body,
            headers={
                "Authorization": f"Bearer {self.config.sms_token}",
                "Content-Type": "application/json", "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with self._sms_opener.open(request, timeout=10) as response:
                response.read(4096)
                if not 200 <= response.status < 300:
                    raise RuntimeError("sms_provider_rejected_delivery")
        except HTTPError as exc:
            if 400 <= exc.code < 600 and exc.code != 429:
                raise PermanentDeliveryError("sms_provider_rejected_delivery") from None
            raise RuntimeError("sms_provider_temporarily_unavailable") from None
        except (URLError, TimeoutError, OSError):
            raise RuntimeError("sms_provider_temporarily_unavailable") from None

    def _smtp_authenticate(self, client: smtplib.SMTP) -> None:
        if self.config.smtp_username:
            client.login(self.config.smtp_username, self.config.smtp_password or "")

    def send_sms(self, recipient: str, code: str, *, challenge_id: str) -> None:
        if not self.config.sms_url or not self.config.sms_token:
            raise PermanentDeliveryError("sms_delivery_not_configured")
        body = json.dumps(
            {
                "to": recipient,
                "message": (
                    f"Your ISP RADIUS verification code is {code}. "
                    "It expires in 10 minutes. Do not share it."
                ),
                "reference": challenge_id,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        request = Request(
            self.config.sms_url,
            data=body,
            headers={
                "Authorization": f"Bearer {self.config.sms_token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with self._sms_opener.open(request, timeout=10) as response:
                response.read(4096)
                if not 200 <= response.status < 300:
                    raise RuntimeError("sms_provider_rejected_delivery")
        except HTTPError as exc:
            if 400 <= exc.code < 500 and exc.code != 429:
                raise PermanentDeliveryError("sms_provider_rejected_delivery") from None
            raise RuntimeError("sms_provider_temporarily_unavailable") from None
        except (URLError, TimeoutError, OSError):
            raise RuntimeError("sms_provider_temporarily_unavailable") from None


class SubscriberContactVerificationWorker:
    def __init__(self, *, pool: ConnectionPool, config: ContactVerificationWorkerConfig,
                 key_provider, sender: ContactVerificationSender | None = None) -> None:
        self.pool = pool
        self.config = config
        self.key_provider = key_provider
        self.sender = sender or ContactVerificationSender(config)
        self._running = True

    def stop(self, *_args) -> None:
        self._running = False

    def _lease(self):
        with self.pool.connection() as connection, connection.transaction():
            return lease_subscriber_contact_verification_deliveries(
                connection,
                channels=self.config.enabled_channels,
                limit=self.config.batch_size,
                lease_seconds=self.config.lease_seconds,
                max_attempts=self.config.max_attempts,
            )

    def _finish(self, row, outcome: str, *, delay: int | None = None,
                error_code: str | None = None) -> bool:
        with self.pool.connection() as connection, connection.transaction():
            return finish_subscriber_contact_verification_delivery(
                connection, challenge_id=row["id"], lease_token=row["lease_token"],
                outcome=outcome, retry_after_seconds=delay, error_code=error_code,
            )

    def _deliver(self, row) -> None:
        with self.pool.connection() as connection, connection.transaction():
            locked_profile = connection.execute(
                """
                SELECT contact_version
                  FROM subscriber_contact_profiles
                 WHERE tenant_id = %s AND subscriber_id = %s
                 FOR SHARE
                """,
                (row["tenant_id"], row["subscriber_id"]),
            ).fetchone()
            if locked_profile is None or int(locked_profile[0]) != row["contact_version"]:
                raise PermanentDeliveryError("contact_profile_changed")
            metadata = get_subscriber_contact_profile_metadata(
                connection, tenant_id=row["tenant_id"], subscriber_id=row["subscriber_id"],
            )
            if metadata is None or metadata["contact_version"] != row["contact_version"]:
                raise PermanentDeliveryError("contact_profile_changed")
            profile = decrypt_subscriber_contact_profile(
                metadata["encrypted"], tenant_id=row["tenant_id"],
                subscriber_id=row["subscriber_id"], contact_version=row["contact_version"],
                key_provider=self.key_provider,
            )
            code = decrypt_contact_verification_code(
                row["encrypted_code"], tenant_id=row["tenant_id"],
                subscriber_id=row["subscriber_id"], challenge_id=row["id"],
                channel=row["channel"], contact_version=row["contact_version"],
                key_provider=self.key_provider,
            )
            destination = profile["email"] if row["channel"] == "email" else profile["phone"]
            if row["channel"] == "email":
                self.sender.send_email(destination, code, challenge_id=row["id"])
            else:
                self.sender.send_sms(destination, code, challenge_id=row["id"])
            finished = finish_subscriber_contact_verification_delivery(
                connection, challenge_id=row["id"], lease_token=row["lease_token"],
                outcome="delivered",
            )
        if not finished:
            logger.warning(
                "subscriber_contact_delivery_lease_rejected challenge_id=%s",
                row["id"],
            )

    def process_batch(self) -> int:
        rows = self._lease()
        for row in rows:
            try:
                self._deliver(row)
            except PermanentDeliveryError as exc:
                self._finish(row, "dead_letter", error_code=str(exc))
                logger.warning(
                    "subscriber_contact_delivery_permanent_failure challenge_id=%s channel=%s",
                    row["id"], row["channel"],
                )
            except Exception:  # noqa: BLE001 - never log PII, codes or provider payloads.
                attempts = row["delivery_attempts"]
                if attempts >= self.config.max_attempts:
                    self._finish(row, "dead_letter", error_code="delivery_attempts_exhausted")
                else:
                    delay = retry_delay(
                        attempts, base=self.config.retry_base_seconds,
                        maximum=self.config.retry_max_seconds,
                    )
                    self._finish(
                        row, "retry", delay=delay, error_code="delivery_temporarily_unavailable",
                    )
                logger.warning(
                    "subscriber_contact_delivery_failed challenge_id=%s channel=%s attempt=%s",
                    row["id"], row["channel"], attempts,
                )
        return len(rows)

    def run(self) -> None:
        while self._running:
            try:
                processed = self.process_batch()
            except Exception:
                logger.exception("subscriber_contact_delivery_batch_failed")
                processed = 0
            if processed == 0:
                time.sleep(self.config.poll_interval)


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    config = config_from_environment()
    from isp_radius.security.aws_kms import subscriber_contact_key_provider

    pool = ConnectionPool(
        conninfo=config.database_url, min_size=1, max_size=5,
        timeout=5, open=True, name="isp-radius-contact-verification-worker",
    )
    worker = SubscriberContactVerificationWorker(
        pool=pool, config=config, key_provider=subscriber_contact_key_provider(),
    )
    signal.signal(signal.SIGTERM, worker.stop)
    signal.signal(signal.SIGINT, worker.stop)
    try:
        worker.run()
    finally:
        pool.close()


if __name__ == "__main__":
    main()
