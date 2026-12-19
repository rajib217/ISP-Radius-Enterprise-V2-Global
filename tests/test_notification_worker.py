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
        def send(self, _recipient, _event, *, notification_id=None):
            raise smtplib.SMTPDataError(550, b"mailbox unavailable")

    worker = OperatorNotificationWorker(pool=Pool(), config=_config(), sender=Sender())
    finished = []
    worker._finish = lambda *args, _finished=finished, **kwargs: _finished.append((args, kwargs)) or True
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
        def send(self, _recipient, _event, *, notification_id=None):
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
        def send(self, recipient, event, *, notification_id=None):
            assert recipient == "operator@example.test"
            assert event == "mfa.factor_reset.completed"
            assert notification_id == "notification-id"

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
            return (3, 2, 1, 420.5, 90.0, 300.0, 35.0, 1)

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
    assert "isp_radius_notification_expired_processing_leases 1.0" in output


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


def test_smtp_sender_performs_starttls_auth_and_delivers_message(tmp_path, monkeypatch):
    import socket
    import ssl
    import threading
    from datetime import UTC, datetime, timedelta

    from aiosmtpd.controller import Controller
    from aiosmtpd.smtp import AuthResult
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    from isp_radius.worker.notification_dispatcher import SMTPNotificationSender

    class CaptureHandler:
        def __init__(self):
            self.messages = []
            self.lock = threading.Lock()

        async def handle_DATA(self, _server, _session, envelope):
            with self.lock:
                self.messages.append(envelope.content)
            return "250 Message accepted"

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("localhost")]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "smtp-test-cert.pem"
    key_path = tmp_path / "smtp-test-key.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )

    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.load_cert_chain(str(cert_path), str(key_path))
    client_tls = ssl.create_default_context(cafile=str(cert_path))
    handler = CaptureHandler()


    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        smtp_port = reservation.getsockname()[1]

    def authenticate(_server, _session, _envelope, _mechanism, auth_data):
        return AuthResult(
            success=(
                auth_data.login == b"test-user"
                and auth_data.password == b"test-password"
            )
        )

    controller = Controller(
        handler,
        hostname="localhost",
        port=smtp_port,
        tls_context=server_tls,
        require_starttls=True,
        auth_required=True,
        auth_require_tls=True,
        authenticator=authenticate,
    )
    try:
        controller.start()
        assert controller.server is not None
        port = controller.server.sockets[0].getsockname()[1]
        monkeypatch.setattr(
            "isp_radius.worker.notification_dispatcher.ssl.create_default_context",
            lambda: client_tls,
        )
        config = NotificationWorkerConfig(
            database_url="postgresql://localhost/test",
            smtp_host="localhost",
            smtp_port=port,
            smtp_from="security@example.test",
            smtp_username="test-user",
            smtp_password="test-password",
        )
        SMTPNotificationSender(config).send(
            "operator@example.test", "mfa.factor_reset.completed",
            notification_id="12345678-1234-5678-1234-567812345678",
        )
        with handler.lock:
            assert len(handler.messages) == 1
            message = handler.messages[0].decode("utf-8")
        assert "To: operator@example.test" in message
        assert "Message-ID: <12345678-1234-5678-1234-567812345678@isp-radius.local>" in message
        assert "X-ISP-RADIUS-Notification-ID: 12345678-1234-5678-1234-567812345678" in message
        assert "ISP RADIUS security alert:" in message
        assert "multi-factor authentication factors were reset" in message
        assert "Existing sessions may have been revoked" in message
    finally:
        controller.stop()


def test_smtp_sender_authenticates_when_credentials_are_configured():
    from isp_radius.worker.notification_dispatcher import SMTPNotificationSender

    class SMTPClient:
        def __init__(self):
            self.credentials = None

        def login(self, username, password):
            self.credentials = (username, password)

    config = NotificationWorkerConfig(
        database_url="postgresql://localhost/test",
        smtp_host="smtp.example.test",
        smtp_from="security@example.test",
        smtp_username="test-user",
        smtp_password="test-password",
    )
    client = SMTPClient()
    SMTPNotificationSender(config)._authenticate(client)
    assert client.credentials == ("test-user", "test-password")



def test_smtp_transport_failures_retry_but_authentication_rejection_dead_letters():
    import smtplib
    import ssl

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
        def __init__(self, error):
            self.error = error

        def send(self, _recipient, _event, *, notification_id=None):
            raise self.error

    cases = (
        (TimeoutError("SMTP connection timed out"), "retry", "smtp_delivery_failed"),
        (ssl.SSLError("TLS handshake failed"), "retry", "smtp_delivery_failed"),
        (
            smtplib.SMTPAuthenticationError(535, b"authentication credentials invalid"),
            "dead_letter",
            "smtp_permanent_failure",
        ),
    )
    for error, expected_outcome, expected_error in cases:
        worker = OperatorNotificationWorker(
            pool=Pool(), config=_config(), sender=Sender(error)
        )
        finished = []
        worker._finish = (
            lambda *args, _finished=finished, **kwargs:
                _finished.append((args, kwargs)) or True
        )
        row = (
            "notification-id",
            "tenant-id",
            "user-id",
            "mfa.factor_reset.completed",
            {},
            1,
            "lease-token",
        )
        worker._deliver_one(row)

        assert finished[0][0][1] == expected_outcome
        assert finished[0][1]["error"] == expected_error
        if expected_outcome == "retry":
            assert finished[0][1]["delay"] == 5
        else:
            assert "delay" not in finished[0][1]


def test_payment_gateway_risk_review_notifications_are_non_crediting():
    from isp_radius.worker.notification_dispatcher import _EVENT_TEXT

    assert "billing.risk_review.requested" in _EVENT_TEXT
    assert "billing.risk_review.cleared" in _EVENT_TEXT
    assert "billing.risk_review.rejected" in _EVENT_TEXT
    assert (
        "does not itself post a payment"
        in _EVENT_TEXT["billing.risk_review.cleared"][1]
    )
    assert (
        "No payment or subscriber credit was posted"
        in _EVENT_TEXT["billing.risk_review.rejected"][1]
    )
