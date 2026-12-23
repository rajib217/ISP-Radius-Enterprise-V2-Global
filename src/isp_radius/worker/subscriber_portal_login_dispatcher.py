"""Durable encrypted OTP delivery worker for subscriber portal sign-in."""
from __future__ import annotations

import logging
import signal
import time

from psycopg_pool import ConnectionPool

from isp_radius.persistence.subscriber_contact_verification_repository import (
    get_subscriber_contact_profile_metadata,
)
from isp_radius.persistence.subscriber_portal_repository import (
    finish_subscriber_portal_login_delivery,
    lease_subscriber_portal_login_deliveries,
)
from isp_radius.security.subscriber_contacts import (
    decrypt_contact_verification_code,
    decrypt_subscriber_contact_profile,
)
from isp_radius.worker.subscriber_contact_verification_dispatcher import (
    ContactVerificationSender,
    ContactVerificationWorkerConfig,
    PermanentDeliveryError,
    config_from_environment,
    retry_delay,
)

logger = logging.getLogger("isp_radius.subscriber_portal_login_worker")


class SubscriberPortalLoginWorker:
    """Deliver short-lived portal OTPs without persisting or logging plaintext."""

    def __init__(
        self, *, pool: ConnectionPool, config: ContactVerificationWorkerConfig,
        key_provider, sender: ContactVerificationSender | None = None,
    ) -> None:
        self.pool = pool
        self.config = config
        self.key_provider = key_provider
        self.sender = sender or ContactVerificationSender(config)

    def _lease(self) -> list[dict[str, object]]:
        with self.pool.connection() as connection, connection.transaction():
            return lease_subscriber_portal_login_deliveries(
                connection, channels=self.config.enabled_channels,
                limit=self.config.batch_size, lease_seconds=self.config.lease_seconds,
                max_attempts=self.config.max_attempts,
            )

    def _finish(
        self, row: dict[str, object], outcome: str, *,
        delay: int | None = None, error_code: str | None = None,
    ) -> bool:
        with self.pool.connection() as connection, connection.transaction():
            return finish_subscriber_portal_login_delivery(
                connection, challenge_id=str(row["id"]),
                lease_token=str(row["lease_token"]), outcome=outcome,
                retry_after_seconds=delay, error_code=error_code,
            )

    def _deliver(self, row: dict[str, object]) -> None:
        with self.pool.connection() as connection, connection.transaction():
            challenge = connection.execute(
                """
                SELECT status, expires_at, delivery_status, lease_token
                  FROM subscriber_portal_login_challenges
                 WHERE id = %s
                 FOR UPDATE
                """,
                (row["id"],),
            ).fetchone()
            if (
                challenge is None or challenge[0] != "pending"
                or challenge[1] <= connection.execute("SELECT now()").fetchone()[0]
                or challenge[2] != "processing"
                or str(challenge[3]) != str(row["lease_token"])
            ):
                raise PermanentDeliveryError("challenge_no_longer_deliverable")

            profile_lock = connection.execute(
                """
                SELECT contact_version
                  FROM subscriber_contact_profiles
                 WHERE tenant_id = %s AND subscriber_id = %s
                 FOR SHARE
                """,
                (row["tenant_id"], row["subscriber_id"]),
            ).fetchone()
            if profile_lock is None or int(profile_lock[0]) != int(row["contact_version"]):
                raise PermanentDeliveryError("contact_profile_changed")

            metadata = get_subscriber_contact_profile_metadata(
                connection, tenant_id=str(row["tenant_id"]),
                subscriber_id=str(row["subscriber_id"]),
            )
            if metadata is None or int(metadata["contact_version"]) != int(row["contact_version"]):
                raise PermanentDeliveryError("contact_profile_changed")
            profile = decrypt_subscriber_contact_profile(
                metadata["encrypted"], tenant_id=str(row["tenant_id"]),
                subscriber_id=str(row["subscriber_id"]),
                contact_version=int(row["contact_version"]),
                key_provider=self.key_provider,
            )
            code = decrypt_contact_verification_code(
                row["encrypted_code"], tenant_id=str(row["tenant_id"]),
                subscriber_id=str(row["subscriber_id"]), challenge_id=str(row["id"]),
                channel=str(row["channel"]), contact_version=int(row["contact_version"]),
                key_provider=self.key_provider,
            )
            destination = profile["email"] if row["channel"] == "email" else profile["phone"]
            if row["channel"] == "email":
                self.sender.send_portal_login_email(
                    destination, code, challenge_id=str(row["id"]),
                )
            else:
                self.sender.send_portal_login_sms(
                    destination, code, challenge_id=str(row["id"]),
                )
            acknowledged = finish_subscriber_portal_login_delivery(
                connection, challenge_id=str(row["id"]),
                lease_token=str(row["lease_token"]), outcome="delivered",
            )
        if not acknowledged:
            logger.warning(
                "subscriber_portal_login_delivery_lease_rejected challenge_id=%s",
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
                    "subscriber_portal_login_delivery_permanent_failure challenge_id=%s channel=%s",
                    row["id"], row["channel"],
                )
            except Exception:  # noqa: BLE001 - never log OTP, contact or provider payload.
                attempts = int(row["delivery_attempts"])
                if attempts >= self.config.max_attempts:
                    self._finish(
                        row, "dead_letter", error_code="delivery_attempts_exhausted",
                    )
                else:
                    self._finish(
                        row, "retry",
                        delay=retry_delay(
                            attempts, base=self.config.retry_base_seconds,
                            maximum=self.config.retry_max_seconds,
                        ),
                        error_code="delivery_temporarily_unavailable",
                    )
                logger.warning(
                    "subscriber_portal_login_delivery_failed challenge_id=%s channel=%s attempt=%s",
                    row["id"], row["channel"], attempts,
                )
        return len(rows)

    def run_forever(self, should_stop) -> None:
        while not should_stop():
            started = time.monotonic()
            try:
                processed = self.process_batch()
            except Exception:
                logger.exception("subscriber_portal_login_worker_cycle_failed")
                processed = 0
            if processed == 0:
                time.sleep(max(0.1, self.config.poll_interval - (time.monotonic() - started)))


def main() -> int:
    import os

    import psycopg_pool

    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    config = config_from_environment()
    from isp_radius.security.aws_kms import subscriber_contact_key_provider

    pool = psycopg_pool.ConnectionPool(
        conninfo=config.database_url, min_size=1, max_size=4,
        timeout=5, open=False, name="isp-radius-subscriber-portal-login-worker",
    )
    stopping = False

    def request_stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    pool.open(wait=True, timeout=10)
    worker = SubscriberPortalLoginWorker(
        pool=pool, config=config, key_provider=subscriber_contact_key_provider(),
    )
    try:
        worker.run_forever(should_stop=lambda: stopping)
    finally:
        pool.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
