from datetime import UTC, datetime
from uuid import uuid4

from isp_radius.security.subscriber_portal_auth import (
    generate_subscriber_portal_code,
    hash_subscriber_portal_code,
    hash_subscriber_portal_token,
    issue_subscriber_portal_tokens,
    subscriber_portal_challenge_expiry,
    subscriber_portal_csrf_matches,
    subscriber_portal_idle_cutoff,
    verify_subscriber_portal_code,
)


def _ids():
    return {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
        "challenge_id": str(uuid4()),
    }


def test_subscriber_portal_tokens_are_independent_and_only_hashes_are_persisted():
    now = datetime(2026, 12, 23, tzinfo=UTC)
    issued = issue_subscriber_portal_tokens(now=now)
    assert len(issued.session_token) >= 40
    assert len(issued.csrf_token) >= 40
    assert issued.session_token != issued.csrf_token
    assert issued.session_hash == hash_subscriber_portal_token(issued.session_token)
    assert issued.csrf_hash == hash_subscriber_portal_token(issued.csrf_token)
    assert issued.expires_at > now


def test_subscriber_portal_tokens_reject_naive_clock():
    try:
        issue_subscriber_portal_tokens(now=datetime(2026, 12, 23))
    except ValueError:
        pass
    else:
        raise AssertionError("naive timestamps must be rejected")


def test_portal_code_is_eight_digits_and_bound_to_identity_and_challenge():
    ids = _ids()
    pepper = b"p" * 32
    code = generate_subscriber_portal_code()
    assert len(code) == 8 and code.isdigit()
    digest = hash_subscriber_portal_code(
        code, pepper=pepper, contact_version=3, **ids,
    )
    assert verify_subscriber_portal_code(
        code, expected_digest=digest, pepper=pepper, contact_version=3, **ids,
    )
    assert not verify_subscriber_portal_code(
        code, expected_digest=digest, pepper=pepper,
        **{**ids, "challenge_id": str(uuid4())}, contact_version=3,
    )
    assert not verify_subscriber_portal_code(
        "00000000", expected_digest=digest, pepper=pepper,
        contact_version=3, **ids,
    )


def test_portal_code_rejects_invalid_format_and_weak_pepper():
    ids = _ids()
    for code, pepper in (("1234567", b"p" * 32), ("123456789", b"p" * 32),
                         ("12ab5678", b"p" * 32), ("12345678", b"short")):
        try:
            hash_subscriber_portal_code(
                code, pepper=pepper, contact_version=1, **ids,
            )
        except ValueError:
            pass
        else:
            raise AssertionError("invalid code or pepper was accepted")


def test_subscriber_portal_csrf_requires_header_cookie_and_database_digest():
    tokens = issue_subscriber_portal_tokens()
    assert subscriber_portal_csrf_matches(
        supplied_header=tokens.csrf_token, csrf_cookie=tokens.csrf_token,
        stored_hash=tokens.csrf_hash,
    )
    assert not subscriber_portal_csrf_matches(
        supplied_header="wrong", csrf_cookie=tokens.csrf_token,
        stored_hash=tokens.csrf_hash,
    )
    assert not subscriber_portal_csrf_matches(
        supplied_header=tokens.csrf_token, csrf_cookie=None,
        stored_hash=tokens.csrf_hash,
    )
    assert not subscriber_portal_csrf_matches(
        supplied_header=tokens.csrf_token, csrf_cookie=tokens.csrf_token,
        stored_hash="0" * 64,
    )


def test_subscriber_portal_csrf_rejects_non_ascii_and_malformed_values():
    tokens = issue_subscriber_portal_tokens()
    assert not subscriber_portal_csrf_matches(
        supplied_header="csrf-é", csrf_cookie="csrf-é",
        stored_hash=tokens.csrf_hash,
    )
    assert not subscriber_portal_csrf_matches(
        supplied_header=tokens.csrf_token, csrf_cookie="csrf-é",
        stored_hash=tokens.csrf_hash,
    )
    assert not subscriber_portal_csrf_matches(
        supplied_header=tokens.csrf_token, csrf_cookie=tokens.csrf_token,
        stored_hash="é" * 64,
    )
    assert not subscriber_portal_csrf_matches(
        supplied_header=None, csrf_cookie=tokens.csrf_token,
        stored_hash=tokens.csrf_hash,
    )


def test_subscriber_portal_expiry_and_idle_windows_are_bounded():
    now = datetime(2026, 12, 23, tzinfo=UTC)
    assert (subscriber_portal_challenge_expiry(now=now) - now).total_seconds() == 300
    assert (now - subscriber_portal_idle_cutoff(now=now)).total_seconds() == 1800
