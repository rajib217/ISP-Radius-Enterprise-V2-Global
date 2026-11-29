from contextlib import nullcontext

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


def test_permanent_smtp_response_is_dead_lettered_without_retry():
    import smtplib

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
        def send(self, _recipient, _event):
            raise smtplib.SMTPDataError(550, b"mailbox unavailable")

    worker = OperatorNotificationWorker(pool=Pool(), config=_config(), sender=Sender())
    finished = []
    worker._finish = lambda *args, **kwargs: finished.append((args, kwargs)) or True
    row = ("notification-id", "tenant-id", "user-id", "mfa.factor_reset.completed",
           {}, 1, "lease-token")
    worker._deliver_one(row)
    assert finished[0][0][1] == "dead_letter"
    assert finished[0][1]["error"] == "smtp_permanent_failure"


def test_temporary_smtp_response_is_scheduled_for_retry():
    import smtplib

    class Pool:
        def connection(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def transaction(self):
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
        def send(self, _recipient, _event):
            raise smtplib.SMTPDataError(451, b"temporary local problem")

    worker = OperatorNotificationWorker(pool=Pool(), config=_config(), sender=Sender())
    finished = []
    worker._finish = lambda *args, **kwargs: finished.append((args, kwargs)) or True
    row = ("notification-id", "tenant-id", "user-id", "mfa.factor_reset.completed",
           {}, 1, "lease-token")
    worker._deliver_one(row)
    assert finished[0][0][1] == "retry"
    assert finished[0][1]["delay"] == 5
    assert finished[0][1]["error"] == "smtp_delivery_failed"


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



def test_notification_worker_exports_queue_and_database_metrics():
    from prometheus_client import generate_latest

    class Pool:
        def connection(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def cursor(self):
            return self

        def execute(self, *_args):
            pass

        def fetchone(self):
            return (3, 2, 1, 420.5, 90.0, 300.0, 35.0)

        def close(self):
            pass

    worker = OperatorNotificationWorker(pool=Pool(), config=_config())
    worker.refresh_metrics()
    output = generate_latest(worker.registry).decode()
    assert 'isp_radius_notification_worker_up 1.0' in output
    assert 'isp_radius_notification_database_up 1.0' in output
    assert 'isp_radius_notification_queue_depth{state="pending"} 3.0' in output
    assert 'isp_radius_notification_queue_depth{state="processing"} 2.0' in output
    assert 'isp_radius_notification_queue_depth{state="dead_letter"} 1.0' in output
    assert "isp_radius_notification_oldest_pending_age_seconds 420.5" in output
    assert 'isp_radius_notification_pending_age_seconds{quantile="0.50"} 90.0' in output
    assert 'isp_radius_notification_pending_age_seconds{quantile="0.95"} 300.0' in output
    assert "isp_radius_notification_oldest_processing_age_seconds 35.0" in output


def test_notification_worker_metrics_mark_database_unhealthy():
    from prometheus_client import generate_latest

    class BrokenPool:
        def connection(self):
            raise RuntimeError("database unavailable")

    worker = OperatorNotificationWorker(pool=BrokenPool(), config=_config())
    worker.refresh_metrics()
    output = generate_latest(worker.registry).decode()
    assert 'isp_radius_notification_database_up 0.0' in output
    assert 'reason="metrics_database_query_failed"' in output


def test_notification_metrics_bind_configuration_is_validated():
    import pytest

    with pytest.raises(ValueError):
        NotificationWorkerConfig(
            database_url="postgresql://localhost/test",
            smtp_host="smtp.example.test", smtp_from="security@example.test",
            metrics_port=70000,
        )
