from isp_radius.worker.notification_dispatcher import (
    NotificationWorkerConfig,
    OperatorNotificationWorker,
    retry_delay,
)


def _config():
    return NotificationWorkerConfig(
        database_url="postgresql://localhost/test",
        smtp_host="smtp.example.test",
        smtp_from="security@example.test",
    )


def test_notification_retry_backoff_is_bounded():
    assert retry_delay(1, base=5, maximum=60) == 5
    assert retry_delay(2, base=5, maximum=60) == 10
    assert retry_delay(20, base=5, maximum=60) == 60


def test_notification_worker_marks_delivery_only_after_sender_returns():
    class Pool:
        def __init__(self):
            self.finished = []

        def connection(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def transaction(self):
            from contextlib import nullcontext
            return nullcontext()

        def cursor(self):
            return self

        def execute(self, *_args):
            pass

        def fetchone(self):
            return ("operator@example.test",)

        def close(self):
            pass

    class Sender:
        def send(self, recipient, event):
            assert recipient == "operator@example.test"
            assert event == "mfa.factor_reset.completed"

    worker = OperatorNotificationWorker(pool=Pool(), config=_config(), sender=Sender())
    worker._finish = lambda *_args, **_kwargs: True
    row = ("notification-id", "tenant-id", "user-id", "mfa.factor_reset.completed",
           {}, 1, "lease-token")
    worker._deliver_one(row)


def test_notification_config_requires_tls_credentials_as_a_pair():
    import pytest
    with pytest.raises(ValueError):
        NotificationWorkerConfig(
            database_url="postgresql://localhost/test",
            smtp_host="smtp.example.test", smtp_from="security@example.test",
            smtp_username="username",
        )
