from uuid import uuid4

import pytest
from argon2 import PasswordHasher

from isp_radius.aaa.authentication import AuthenticatedSubscriber
from isp_radius.aaa.authentication_dispatcher import (
    DEFAULT_AUTHENTICATION_DISPATCHER,
    AuthenticationDispatcher,
    AuthenticationMethod,
    UnsupportedAuthenticationMethod,
)


class Cursor:
    def __init__(self, rows):
        self.rows = rows
        self.parameters = None
        self.statement = None
        self.closed = False

    def execute(self, statement, parameters):
        self.statement = statement
        self.parameters = parameters

    def fetchall(self):
        return self.rows

    def close(self):
        self.closed = True


class Connection:
    def __init__(self, rows=()):
        self.query_cursor = Cursor(rows)

    def cursor(self):
        return self.query_cursor


def test_default_dispatcher_registers_only_pap():
    assert DEFAULT_AUTHENTICATION_DISPATCHER.supported_methods == {
        AuthenticationMethod.PAP
    }


def test_pap_dispatch_uses_existing_argon2id_authentication():
    tenant_id = uuid4()
    password_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash(
        "correct-password"
    )
    connection = Connection(
        [(tenant_id, "user-100", password_hash, 50_000_000, 10_000_000)]
    )

    result = DEFAULT_AUTHENTICATION_DISPATCHER.authenticate(
        AuthenticationMethod.PAP,
        connection,
        nas_ip="192.0.2.10",
        username="user-100",
        credentials={"password": "correct-password"},
    )

    assert result == AuthenticatedSubscriber(
        tenant_id=str(tenant_id),
        username="user-100",
        download_bps=50_000_000,
        upload_bps=10_000_000,
    )
    assert connection.query_cursor.closed


@pytest.mark.parametrize(
    "method",
    [AuthenticationMethod.CHAP, AuthenticationMethod.MSCHAP, AuthenticationMethod.EAP],
)
def test_unsupported_protocols_fail_before_database_access(method):
    class NoDatabaseAccess:
        def cursor(self):
            raise AssertionError("unsupported method must not access the database")

    with pytest.raises(UnsupportedAuthenticationMethod):
        DEFAULT_AUTHENTICATION_DISPATCHER.authenticate(
            method,
            NoDatabaseAccess(),
            nas_ip="192.0.2.10",
            username="user-100",
            credentials={"password": "must-not-fallback"},
        )


def test_unknown_method_fails_closed():
    with pytest.raises(UnsupportedAuthenticationMethod):
        DEFAULT_AUTHENTICATION_DISPATCHER.authenticate(
            "unknown",  # type: ignore[arg-type]
            Connection(),
            nas_ip="192.0.2.10",
            username="user-100",
            credentials={"password": "password"},
        )


def test_dispatcher_accepts_a_separately_registered_verifier():
    expected = AuthenticatedSubscriber(
        tenant_id=str(uuid4()),
        username="external-user",
        download_bps=1_000_000,
        upload_bps=500_000,
    )
    observed = {}

    class TestVerifier:
        def verify(self, connection, *, nas_ip, username, credentials):
            observed.update(
                connection=connection,
                nas_ip=nas_ip,
                username=username,
                credentials=dict(credentials),
            )
            return expected

    connection = Connection()
    dispatcher = AuthenticationDispatcher({AuthenticationMethod.EAP: TestVerifier()})

    result = dispatcher.authenticate(
        AuthenticationMethod.EAP,
        connection,
        nas_ip="192.0.2.20",
        username="external-user",
        credentials={"opaque": "test-token"},
    )

    assert result == expected
    assert dispatcher.supported_methods == {AuthenticationMethod.EAP}
    assert observed == {
        "connection": connection,
        "nas_ip": "192.0.2.20",
        "username": "external-user",
        "credentials": {"opaque": "test-token"},
    }


def test_dispatcher_rejects_empty_or_invalid_verifier_registries():
    with pytest.raises(ValueError, match="at least one"):
        AuthenticationDispatcher({})

    with pytest.raises(ValueError, match="AuthenticationMethod"):
        AuthenticationDispatcher({"pap": object()})  # type: ignore[dict-item]
