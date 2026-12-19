import pytest

from isp_radius.worker.subscriber_contact_verification_dispatcher import (
    ContactVerificationWorkerConfig,
    retry_delay,
)


def test_contact_verification_worker_requires_at_least_one_delivery_channel():
    with pytest.raises(ValueError, match="Configure SMTP email"):
        ContactVerificationWorkerConfig(database_url="postgresql://test", smtp_host=None, smtp_from=None)


def test_contact_verification_sms_requires_https_and_paired_token():
    with pytest.raises(ValueError, match="fixed HTTPS"):
        ContactVerificationWorkerConfig(
            database_url="postgresql://test", smtp_host=None, smtp_from=None,
            sms_url="http://sms.example.test/send", sms_token="token",
        )
    with pytest.raises(ValueError, match="configured together"):
        ContactVerificationWorkerConfig(
            database_url="postgresql://test", smtp_host=None, smtp_from=None,
            sms_url="https://sms.example.test/send",
        )


def test_contact_verification_worker_enables_only_configured_channels():
    config = ContactVerificationWorkerConfig(
        database_url="postgresql://test", smtp_host="smtp.example.test",
        smtp_from="noreply@example.test",
    )
    assert config.enabled_channels == ("email",)


def test_contact_verification_retry_backoff_is_bounded():
    assert retry_delay(1, base=5, maximum=60) == 5
    assert retry_delay(2, base=5, maximum=60) == 10
    assert retry_delay(8, base=5, maximum=60) == 60
