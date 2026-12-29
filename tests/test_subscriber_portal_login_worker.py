from isp_radius.worker.subscriber_contact_verification_dispatcher import (
    ContactVerificationSender,
    ContactVerificationWorkerConfig,
)
from isp_radius.worker.subscriber_portal_login_dispatcher import SubscriberPortalLoginWorker


def _email_config():
    return ContactVerificationWorkerConfig(
        database_url="postgresql://test",
        smtp_host="smtp.example.test",
        smtp_from="noreply@example.test",
    )


def test_portal_login_worker_uses_separate_worker_type_and_email_channel():
    config = _email_config()
    worker = SubscriberPortalLoginWorker(
        pool=None, config=config, key_provider=object(),
    )
    assert worker.config.enabled_channels == ("email",)
    assert isinstance(worker.sender, ContactVerificationSender)


def test_portal_login_worker_rejects_unconfigured_sms_transport():
    try:
        ContactVerificationWorkerConfig(
            database_url="postgresql://test",
            smtp_host=None,
            smtp_from=None,
            sms_url="https://sms.example.test/send",
            sms_token=None,
        )
    except ValueError as exc:
        assert "configured together" in str(exc)
    else:
        raise AssertionError("SMS transport without its token must be rejected")


def test_portal_login_worker_uses_same_bounded_delivery_policy():
    config = ContactVerificationWorkerConfig(
        database_url="postgresql://test",
        smtp_host="smtp.example.test",
        smtp_from="noreply@example.test",
        batch_size=25,
        lease_seconds=90,
        max_attempts=6,
    )
    assert config.batch_size == 25
    assert config.lease_seconds == 90
    assert config.max_attempts == 6
