from uuid import uuid4

import pytest

from isp_radius.persistence.subscriber_portal_repository import (
    _canonical_subscriber_portal_remote_ip,
    _sanitize_subscriber_portal_user_agent,
    record_subscriber_portal_document_access,
    resolve_subscriber_portal_session,
    revoke_subscriber_portal_session,
)


class FakeResult:
    def __init__(self, row=None, rowcount=0):
        self._row = row
        self.rowcount = rowcount

    def fetchone(self):
        return self._row


class FakeConnection:
    def __init__(self, results):
        self.results = iter(results)
        self.calls = []

    def execute(self, query, params=()):
        self.calls.append((" ".join(query.split()), params))
        return next(self.results)



@pytest.mark.parametrize(
    "remote_ip,expected",
    [
        (None, None),
        ("192.0.2.10", "192.0.2.10"),
        ("2001:0db8:0000:0000:0000:0000:0000:0001", "2001:db8::1"),
    ],
)
def test_login_audit_remote_ip_is_canonicalized(remote_ip, expected):
    assert _canonical_subscriber_portal_remote_ip(remote_ip) == expected


@pytest.mark.parametrize(
    "remote_ip",
    ["testclient", "192.0.2.1\r\n", "not-an-ip", "fe80::1%eth0", 123],
)
def test_login_audit_rejects_invalid_remote_ip(remote_ip):
    with pytest.raises((TypeError, ValueError), match="remote IP"):
        _canonical_subscriber_portal_remote_ip(remote_ip)


@pytest.mark.parametrize(
    "user_agent,expected",
    [
        ("Mozilla/5.0\r\nX-Forged: yes", "Mozilla/5.0  X-Forged: yes"),
        ("agent\x00name", "agent name"),
        ("\t agent with tabs\t", "agent with tabs"),
        ("\x01\x7f", None),
        ("u" * 600, "u" * 512),
        (None, None),
    ],
)
def test_login_audit_sanitizes_user_agent(user_agent, expected):
    assert _sanitize_subscriber_portal_user_agent(user_agent) == expected


def test_login_audit_rejects_non_string_user_agent():
    with pytest.raises(TypeError, match="user agent"):
        _sanitize_subscriber_portal_user_agent(123)


def test_session_resolution_rejects_invalid_token_hash_before_database_access():
    connection = FakeConnection([])

    with pytest.raises(ValueError, match="token hash is invalid"):
        resolve_subscriber_portal_session(connection, token_hash="not-a-sha256-hash")

    assert connection.calls == []


def test_session_resolution_requires_all_current_session_security_guards():
    connection = FakeConnection([FakeResult(row=None)])

    assert resolve_subscriber_portal_session(
        connection, token_hash="a" * 64,
    ) is None

    query, params = connection.calls[0]
    assert "s.revoked_at IS NULL" in query
    assert "s.expires_at > now()" in query
    assert "s.last_seen_at > %s" in query
    assert "i.status = 'active'" in query
    assert "sub.status = 'active'" in query
    assert "p.contact_version = i.contact_version" in query
    assert "p.email_verified_at IS NOT NULL" in query
    assert "p.phone_verified_at IS NOT NULL" in query
    assert params[0] == "a" * 64
    assert len(params) == 2


def test_session_resolution_only_refreshes_activity_after_valid_session():
    session_id, tenant_id, subscriber_id, identity_id = (str(uuid4()) for _ in range(4))
    connection = FakeConnection([
        FakeResult(row=(session_id, tenant_id, subscriber_id, identity_id, "b" * 64)),
        FakeResult(rowcount=1),
    ])

    session = resolve_subscriber_portal_session(
        connection, token_hash="c" * 64,
    )

    assert session == {
        "session_id": session_id,
        "tenant_id": tenant_id,
        "subscriber_id": subscriber_id,
        "identity_id": identity_id,
        "csrf_token_hash": "b" * 64,
    }
    assert len(connection.calls) == 2
    assert connection.calls[1][0] == (
        "UPDATE subscriber_portal_sessions SET last_seen_at = now() WHERE id = %s"
    )
    assert connection.calls[1][1] == (session_id,)


def test_session_revocation_is_idempotent_and_audits_only_first_revocation():
    session_id, tenant_id, subscriber_id, identity_id = (str(uuid4()) for _ in range(4))
    connection = FakeConnection([
        FakeResult(row=(session_id, tenant_id, subscriber_id, identity_id)),
        FakeResult(rowcount=1),
    ])

    assert revoke_subscriber_portal_session(
        connection, token_hash="d" * 64,
    ) is True
    assert len(connection.calls) == 2
    revoke_query, revoke_params = connection.calls[0]
    audit_query, audit_params = connection.calls[1]
    assert "SET revoked_at = now()" in revoke_query
    assert "revoked_at IS NULL" in revoke_query
    assert revoke_params == ("d" * 64,)
    assert "subscriber_portal.logout" in audit_query
    assert audit_params[1:] == (tenant_id, subscriber_id, identity_id)

    already_revoked = FakeConnection([FakeResult(row=None)])
    assert revoke_subscriber_portal_session(
        already_revoked, token_hash="d" * 64,
    ) is False
    assert len(already_revoked.calls) == 1


def test_session_revocation_rejects_invalid_token_hash_before_database_access():
    connection = FakeConnection([])

    with pytest.raises(ValueError, match="token hash is invalid"):
        revoke_subscriber_portal_session(connection, token_hash="g" * 64)

    assert connection.calls == []


def test_document_access_audit_truncates_untrusted_request_metadata():
    connection = FakeConnection([FakeResult()])
    session = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }
    record_subscriber_portal_document_access(
        connection,
        session=session,
        action="subscriber_portal.invoice.pdf",
        remote_ip="192.0.2.10",
        user_agent="u" * 600,
        correlation_id="c" * 128,
        metadata={"outcome": "returned"},
    )

    query, params = connection.calls[0]
    assert "INSERT INTO subscriber_portal_audit_events" in query
    assert params[1:5] == (
        session["tenant_id"],
        session["subscriber_id"],
        session["identity_id"],
        "subscriber_portal.invoice.pdf",
    )
    assert params[5] == "192.0.2.10"
    assert params[6] == "u" * 512
    assert params[7] == "c" * 128


@pytest.mark.parametrize(
    "user_agent,expected",
    [
        ("Mozilla/5.0\r\nX-Forged: yes", "Mozilla/5.0  X-Forged: yes"),
        ("agent\x00name", "agent name"),
        ("\t agent with tabs\t", "agent with tabs"),
        ("\x01\x7f", None),
    ],
)
def test_document_access_audit_sanitizes_user_agent_control_characters(user_agent, expected):
    connection = FakeConnection([FakeResult()])
    session = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }

    record_subscriber_portal_document_access(
        connection,
        session=session,
        action="subscriber_portal.invoice.read",
        remote_ip=None,
        user_agent=user_agent,
        metadata={"outcome": "returned"},
    )

    assert connection.calls[0][1][6] == expected


@pytest.mark.parametrize("remote_ip", ["not-an-ip", "fe80::1%eth0", 123])
def test_document_access_audit_rejects_invalid_remote_ip_before_database_access(remote_ip):
    connection = FakeConnection([])
    session = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }

    with pytest.raises((TypeError, ValueError), match="remote IP"):
        record_subscriber_portal_document_access(
            connection,
            session=session,
            action="subscriber_portal.invoice.read",
            remote_ip=remote_ip,
            user_agent=None,
            metadata={"outcome": "returned"},
        )

    assert connection.calls == []


@pytest.mark.parametrize("correlation_id", ["bad id", "x" * 129, "é", ""])
def test_document_access_audit_rejects_invalid_correlation_id_before_database_access(
    correlation_id,
):
    connection = FakeConnection([])
    session = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }

    with pytest.raises(ValueError, match="correlation ID"):
        record_subscriber_portal_document_access(
            connection,
            session=session,
            action="subscriber_portal.invoice.read",
            remote_ip=None,
            user_agent=None,
            correlation_id=correlation_id,
            metadata={"outcome": "returned"},
        )

    assert connection.calls == []


def test_document_access_audit_rejects_non_string_user_agent_before_database_access():
    connection = FakeConnection([])
    session = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }

    with pytest.raises((TypeError, ValueError), match="user agent"):
        record_subscriber_portal_document_access(
            connection,
            session=session,
            action="subscriber_portal.invoice.read",
            remote_ip=None,
            user_agent=123,
            metadata={"outcome": "returned"},
        )

    assert connection.calls == []


@pytest.mark.parametrize("remote_ip", ["testclient", "192.0.2.1\r\n", "not-an-ip", "fe80::1%eth0"])
def test_document_access_audit_rejects_invalid_remote_ip_before_database_access(remote_ip):
    connection = FakeConnection([])
    session = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }

    with pytest.raises(ValueError, match="remote IP"):
        record_subscriber_portal_document_access(
            connection,
            session=session,
            action="subscriber_portal.invoice.read",
            remote_ip=remote_ip,
            user_agent=None,
            metadata={"outcome": "returned"},
        )

    assert connection.calls == []


def test_document_access_audit_normalizes_ipv6_remote_ip():
    connection = FakeConnection([FakeResult()])
    session = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }

    record_subscriber_portal_document_access(
        connection,
        session=session,
        action="subscriber_portal.invoice.read",
        remote_ip="2001:0db8:0000:0000:0000:0000:0000:0001",
        user_agent=None,
        metadata={"outcome": "returned"},
    )

    assert connection.calls[0][1][5] == "2001:db8::1"


def test_document_access_audit_rejects_unrecognized_action_before_database_access():
    connection = FakeConnection([])
    session = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }

    with pytest.raises(ValueError, match="unsupported subscriber portal audit action"):
        record_subscriber_portal_document_access(
            connection,
            session=session,
            action="subscriber_portal.admin.export",
            remote_ip=None,
            user_agent=None,
        )

    assert connection.calls == []



@pytest.mark.parametrize(
    "action,metadata",
    [
        ("subscriber_portal.invoice.read", {"outcome": "success"}),
        ("subscriber_portal.invoice.read", {"outcome": []}),
        ("subscriber_portal.invoice.read", {"outcome": None}),
        (
            "subscriber_portal.invoice.read",
            {"outcome": "returned", "subscriber_email": "x@example.com"},
        ),
        ("subscriber_portal.invoice.list", {"outcome": "returned"}),
        ("subscriber_portal.receipt.list", {"outcome": "returned", "result_count": True}),
        ("subscriber_portal.receipt.list", {"outcome": "returned", "result_count": -1}),
        ("subscriber_portal.receipt.pdf", {"outcome": "not_found", "result_count": 0}),
    ],
)
def test_document_access_audit_rejects_invalid_metadata_before_database_access(action, metadata):
    connection = FakeConnection([])
    session = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }

    with pytest.raises(ValueError, match="subscriber portal audit"):
        record_subscriber_portal_document_access(
            connection,
            session=session,
            action=action,
            remote_ip=None,
            user_agent=None,
            metadata=metadata,
        )

    assert connection.calls == []


@pytest.mark.parametrize("metadata", [[], (), "", 0, False])
def test_document_access_audit_rejects_non_object_metadata(metadata):
    connection = FakeConnection([])
    session = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }

    with pytest.raises(TypeError, match="subscriber portal audit metadata"):
        record_subscriber_portal_document_access(
            connection,
            session=session,
            action="subscriber_portal.invoice.read",
            remote_ip=None,
            user_agent=None,
            metadata=metadata,
        )

    assert connection.calls == []


@pytest.mark.parametrize("correlation_id", ["bad\r\nforged", "contains space", "x" * 129, "ñ"])
def test_document_access_audit_rejects_invalid_correlation_id(correlation_id):
    connection = FakeConnection([])
    session = {
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }

    with pytest.raises(ValueError, match="correlation ID"):
        record_subscriber_portal_document_access(
            connection,
            session=session,
            action="subscriber_portal.invoice.read",
            remote_ip=None,
            user_agent=None,
            correlation_id=correlation_id,
            metadata={"outcome": "returned"},
        )

    assert connection.calls == []
