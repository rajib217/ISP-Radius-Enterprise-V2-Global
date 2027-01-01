"""Test-only framing contract for Samba ntlm-server-1.

This file does not implement MS-CHAP cryptography, contact winbind, or enable
any production authentication path. It validates only the documented stdio
request envelope and a mock child's stdin/argv separation.
"""

import base64
import json
import re
import subprocess
import sys

MAX_REQUEST_BYTES = 4096
MAX_RESPONSE_BYTES = 1024
EXPECTED_FIELDS = (
    b"Username",
    b"NT-Domain",
    b"LANMAN-Challenge",
    b"NT-Response",
)


def build_request(
    *,
    username: bytes,
    domain: bytes,
    challenge: bytes,
    nt_response: bytes,
) -> bytes:
    """Build a bounded ntlm-server-1 request using Base64 for every value."""
    if not isinstance(username, bytes) or not username:
        raise ValueError("username must be non-empty bytes")
    if not isinstance(domain, bytes) or not domain:
        raise ValueError("domain must be non-empty bytes")
    if not isinstance(challenge, bytes) or len(challenge) != 8:
        raise ValueError("MS-CHAPv2 LANMAN challenge must be exactly 8 bytes")
    if not isinstance(nt_response, bytes) or len(nt_response) != 24:
        raise ValueError("MS-CHAPv2 NT response must be exactly 24 bytes")

    values = (username, domain, challenge, nt_response)
    lines = [
        field + b":: " + base64.b64encode(value)
        for field, value in zip(EXPECTED_FIELDS, values, strict=True)
    ]
    payload = b"\n".join(lines) + b"\n.\n"
    if len(payload) > MAX_REQUEST_BYTES:
        raise ValueError("helper request exceeds the test harness size bound")
    return payload


def parse_request(payload: bytes) -> dict[bytes, bytes]:
    """Strict test parser for the request shape emitted by build_request."""
    if len(payload) > MAX_REQUEST_BYTES:
        raise ValueError("request exceeds size bound")
    lines = payload.splitlines()
    if len(lines) != len(EXPECTED_FIELDS) + 1 or lines[-1] != b".":
        raise ValueError("request must contain four fields and one terminator")

    decoded: dict[bytes, bytes] = {}
    for expected, line in zip(EXPECTED_FIELDS, lines[:-1], strict=True):
        prefix = expected + b":: "
        if not line.startswith(prefix):
            raise ValueError("unexpected field name or encoding")
        if expected in decoded:
            raise ValueError("duplicate field")
        decoded[expected] = base64.b64decode(line[len(prefix) :], validate=True)
    return decoded



def parse_response(payload: bytes) -> bool:
    """Return only a boolean verdict; discard helper diagnostics and key bytes."""
    if not isinstance(payload, bytes) or len(payload) > MAX_RESPONSE_BYTES:
        return False
    if not payload.endswith(b".\n"):
        return False
    try:
        lines = payload.decode("ascii").splitlines()
    except UnicodeDecodeError:
        return False
    if not lines or lines[-1] != ".":
        return False

    allowed = {
        "Authenticated",
        "Authentication-Error",
        "Error",
        "User-Session-Key",
        "LANMAN-Session-Key",
    }
    fields = {}
    for line in lines[:-1]:
        if ": " not in line:
            return False
        name, value = line.split(": ", 1)
        if name not in allowed or name in fields:
            return False
        fields[name] = value

    verdict = fields.get("Authenticated")
    if verdict == "No":
        return "User-Session-Key" not in fields and "LANMAN-Session-Key" not in fields
    if verdict != "Yes" or "Error" in fields or "Authentication-Error" in fields:
        return False

    user_key = fields.get("User-Session-Key")
    if user_key is not None and re.fullmatch(r"[0-9A-Fa-f]{32}", user_key) is None:
        return False
    lanman_key = fields.get("LANMAN-Session-Key")
    if lanman_key is not None and re.fullmatch(r"[0-9A-Fa-f]{16}", lanman_key) is None:
        return False
    return True

def test_request_uses_exact_fields_and_base64_for_every_dynamic_value():
    values = {
        b"Username": b"alice",
        b"NT-Domain": b"A.LAB",
        b"LANMAN-Challenge": bytes.fromhex("0102030405060708"),
        b"NT-Response": bytes.fromhex("11" * 24),
    }

    payload = build_request(
        username=values[b"Username"],
        domain=values[b"NT-Domain"],
        challenge=values[b"LANMAN-Challenge"],
        nt_response=values[b"NT-Response"],
    )

    assert parse_request(payload) == values
    assert payload.endswith(b"\n.\n")
    assert b"Password:" not in payload
    assert b"Tenant-ID:" not in payload
    assert b"Realm:" not in payload


def test_newline_and_protocol_delimiter_in_identity_values_cannot_inject_fields():
    username = b"alice\nNT-Domain: B.LAB\nPassword: forbidden"
    domain = b"A.LAB\nUsername: attacker"

    payload = build_request(
        username=username,
        domain=domain,
        challenge=b"12345678",
        nt_response=b"R" * 24,
    )

    assert parse_request(payload)[b"Username"] == username
    assert parse_request(payload)[b"NT-Domain"] == domain
    assert payload.count(b"\n") == 5
    assert b"Password:" not in payload


def test_invalid_field_values_fail_closed():
    invalid_cases = (
        ("username", b""),
        ("domain", b""),
        ("challenge", b"short"),
        ("nt_response", b"short"),
    )
    for field, value in invalid_cases:
        values = {
            "username": b"alice",
            "domain": b"A.LAB",
            "challenge": b"12345678",
            "nt_response": b"R" * 24,
        }
        values[field] = value
        try:
            build_request(
                username=values["username"],
                domain=values["domain"],
                challenge=values["challenge"],
                nt_response=values["nt_response"],
            )
        except ValueError:
            continue
        raise AssertionError(f"invalid {field} must fail closed")



def run_mock_process(script, payload: bytes, *, timeout_seconds: float = 5) -> bool:
    """Return process-lifecycle success only; not a per-request authentication verdict."""
    try:
        completed = subprocess.run(
            [
                sys.executable,
                str(script),
                "--helper-protocol=ntlm-server-1",
            ],
            input=payload,
            capture_output=True,
            check=False,
            shell=False,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        return False
    return completed.returncode == 0



def test_mock_process_clean_exit_is_transport_success_only(tmp_path):
    helper = tmp_path / "success_helper.py"
    helper.write_text(
        "import sys\n"
        "sys.stdin.buffer.read()\n",
        encoding="utf-8",
    )
    payload = build_request(
        username=b"alice",
        domain=b"A.LAB",
        challenge=b"12345678",
        nt_response=b"R" * 24,
    )

    assert run_mock_process(helper, payload) is True


def test_mock_process_nonzero_exit_fails_closed_without_exposing_stderr(tmp_path):
    helper = tmp_path / "denied_helper.py"
    helper.write_text(
        "import sys\n"
        "sys.stdin.buffer.read()\n"
        "print('SENSITIVE-MOCK-ERROR', file=sys.stderr)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    payload = build_request(
        username=b"alice",
        domain=b"A.LAB",
        challenge=b"12345678",
        nt_response=b"R" * 24,
    )

    result = run_mock_helper(helper, payload)

    assert result is False
    assert "SENSITIVE-MOCK-ERROR" not in repr(result)


def test_mock_process_unexpected_exit_fails_closed(tmp_path):
    helper = tmp_path / "error_helper.py"
    helper.write_text(
        "import sys\n"
        "sys.stdin.buffer.read()\n"
        "sys.exit(7)\n",
        encoding="utf-8",
    )
    payload = build_request(
        username=b"alice",
        domain=b"A.LAB",
        challenge=b"12345678",
        nt_response=b"R" * 24,
    )

    assert run_mock_helper(helper, payload) is False


def test_mock_process_timeout_fails_closed(tmp_path):
    helper = tmp_path / "slow_helper.py"
    helper.write_text(
        "import sys, time\n"
        "sys.stdin.buffer.read()\n"
        "time.sleep(1)\n",
        encoding="utf-8",
    )
    payload = build_request(
        username=b"alice",
        domain=b"A.LAB",
        challenge=b"12345678",
        nt_response=b"R" * 24,
    )

    assert run_mock_helper(helper, payload, timeout_seconds=0.01) is False


def test_mock_child_receives_protocol_on_stdin_not_in_process_arguments(tmp_path):
    helper = tmp_path / "mock_ntlm_auth.py"
    helper.write_text(
        "import json, sys\n"
        "payload = sys.stdin.buffer.read()\n"
        "print(json.dumps({'argv': sys.argv[1:], 'stdin_length': len(payload)}))\n",
        encoding="utf-8",
    )
    challenge = bytes.fromhex("0102030405060708")
    nt_response = bytes.fromhex("AB" * 24)
    payload = build_request(
        username=b"alice",
        domain=b"A.LAB",
        challenge=challenge,
        nt_response=nt_response,
    )

    completed = subprocess.run(
        [
            sys.executable,
            str(helper),
            "--helper-protocol=ntlm-server-1",
        ],
        input=payload,
        capture_output=True,
        check=False,
        shell=False,
        timeout=5,
    )

    assert completed.returncode == 0
    observed = json.loads(completed.stdout)
    assert observed == {
        "argv": ["--helper-protocol=ntlm-server-1"],
        "stdin_length": len(payload),
    }
    child_argv = " ".join(observed["argv"])
    assert challenge.hex() not in child_argv
    assert nt_response.hex() not in child_argv


def test_response_requires_explicit_authenticated_yes_and_terminator():
    assert parse_response(b"Authenticated: Yes\n.\n") is True
    assert parse_response(b"Authenticated: No\nAuthentication-Error: denied\n.\n") is False
    assert parse_response(b"Error: No username supplied!\n.\n") is False
    assert parse_response(b"Authenticated: Yes\n") is False


def test_response_rejects_duplicate_or_ambiguous_verdicts():
    assert parse_response(b"Authenticated: Yes\nAuthenticated: No\n.\n") is False
    assert parse_response(b"Authenticated: Yes\nError: helper error\n.\n") is False
    assert parse_response(b"Authenticated: Yes\nAuthentication-Error: failed\n.\n") is False
    assert parse_response(b"Authenticated: Maybe\n.\n") is False


def test_response_validates_optional_session_key_shapes_without_returning_key_material():
    assert (
        parse_response(
            b"Authenticated: Yes\n"
            b"User-Session-Key: " + b"A" * 32 + b"\n"
            b"LANMAN-Session-Key: " + b"B" * 16 + b"\n.\n"
        )
        is True
    )
    assert parse_response(b"Authenticated: Yes\nUser-Session-Key: short\n.\n") is False
    assert parse_response(b"Authenticated: No\nUser-Session-Key: " + b"A" * 32 + b"\n.\n") is False


def test_response_rejects_unknown_duplicate_and_oversized_fields():
    assert parse_response(b"Authenticated: Yes\nUnexpected: value\n.\n") is False
    assert parse_response(b"Authenticated: Yes\nUser-Session-Key: " + b"A" * 32 + b"\nUser-Session-Key: " + b"B" * 32 + b"\n.\n") is False
    assert parse_response(b"Authenticated: Yes\n" + b"x" * (MAX_RESPONSE_BYTES + 1)) is False
    assert parse_response(b"Authenticated: Yes\n\xff\n.\n") is False
