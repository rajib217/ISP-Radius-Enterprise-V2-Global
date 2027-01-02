"""Test-only framing contract for Samba ntlm-server-1.

This file does not implement MS-CHAP cryptography, contact winbind, or enable
any production authentication path. It validates request/response framing and
mock process boundaries only.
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

    wire_values = (
        username,
        domain,
        challenge.hex().encode("ascii"),
        nt_response.hex().encode("ascii"),
    )
    lines = [
        field + b":: " + base64.b64encode(value)
        for field, value in zip(EXPECTED_FIELDS, wire_values, strict=True)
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
        value = base64.b64decode(line[len(prefix) :], validate=True)
        if expected == b"LANMAN-Challenge":
            if re.fullmatch(rb"[0-9A-Fa-f]{16}", value) is None:
                raise ValueError("LANMAN challenge must be 16 ASCII hex characters")
            value = bytes.fromhex(value.decode("ascii"))
        elif expected == b"NT-Response":
            if re.fullmatch(rb"[0-9A-Fa-f]{48}", value) is None:
                raise ValueError("MS-CHAPv2 NT response must be 48 ASCII hex characters")
            value = bytes.fromhex(value.decode("ascii"))
        decoded[expected] = value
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
        return False
    if verdict != "Yes" or "Error" in fields or "Authentication-Error" in fields:
        return False

    user_key = fields.get("User-Session-Key")
    if user_key is not None and re.fullmatch(r"[0-9A-Fa-f]{32}", user_key) is None:
        return False
    lanman_key = fields.get("LANMAN-Session-Key")
    return lanman_key is None or re.fullmatch(r"[0-9A-Fa-f]{16}", lanman_key) is not None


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



def test_challenge_and_nt_response_are_base64_encoded_ascii_hex_on_the_wire():
    challenge = bytes.fromhex("0102030405060708")
    nt_response = bytes.fromhex("AB" * 24)
    payload = build_request(
        username=b"alice",
        domain=b"A.LAB",
        challenge=challenge,
        nt_response=nt_response,
    )

    challenge_wire = base64.b64encode(challenge.hex().encode("ascii"))
    response_wire = base64.b64encode(nt_response.hex().encode("ascii"))
    assert b"LANMAN-Challenge:: " + challenge_wire in payload
    assert b"NT-Response:: " + response_wire in payload
    assert b"LANMAN-Challenge:: " + base64.b64encode(challenge) not in payload
    assert b"NT-Response:: " + base64.b64encode(nt_response) not in payload


def test_request_parser_rejects_non_hex_or_wrong_length_wire_challenge_values():
    valid = build_request(
        username=b"alice",
        domain=b"A.LAB",
        challenge=b"12345678",
        nt_response=b"R" * 24,
    )
    lines = valid.splitlines()
    lines[2] = b"LANMAN-Challenge:: " + base64.b64encode(b"not-hex")
    malformed_challenge = b"\n".join(lines) + b"\n"
    try:
        parse_request(malformed_challenge)
    except ValueError:
        pass
    else:
        raise AssertionError("malformed challenge hex must fail closed")

    lines = valid.splitlines()
    lines[3] = b"NT-Response:: " + base64.b64encode(b"AA")
    malformed_response = b"\n".join(lines) + b"\n"
    try:
        parse_request(malformed_response)
    except ValueError:
        pass
    else:
        raise AssertionError("malformed NT response hex must fail closed")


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

    result = run_mock_process(helper, payload)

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

    assert run_mock_process(helper, payload) is False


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

    assert run_mock_process(helper, payload, timeout_seconds=0.01) is False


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


def split_protocol_requests(payload: bytes) -> list[bytes]:
    """Split a bounded stream into complete period-terminated test frames."""
    if not isinstance(payload, bytes) or len(payload) > MAX_REQUEST_BYTES * 8:
        raise ValueError("protocol stream exceeds size bound")
    if not payload:
        return []
    lines = payload.splitlines(keepends=True)
    frames = []
    current = []
    current_size = 0
    for line in lines:
        current.append(line)
        current_size += len(line)
        if current_size > MAX_REQUEST_BYTES:
            raise ValueError("request frame exceeds size bound")
        if line.rstrip(b"\\r\\n") == b".":
            frame = b"".join(current)
            parse_request(frame)
            frames.append(frame)
            current = []
            current_size = 0
    if current:
        raise ValueError("protocol stream ends with an incomplete request")
    return frames


def test_protocol_stream_splits_two_complete_requests_without_cross_contamination():
    first = build_request(
        username=b"alice",
        domain=b"A.LAB",
        challenge=b"12345678",
        nt_response=b"A" * 24,
    )
    second = build_request(
        username=b"bob",
        domain=b"B.LAB",
        challenge=b"abcdefgh",
        nt_response=b"B" * 24,
    )

    frames = split_protocol_requests(first + second)

    assert frames == [first, second]
    assert parse_request(frames[0])[b"Username"] == b"alice"
    assert parse_request(frames[1])[b"Username"] == b"bob"
    assert parse_request(frames[0])[b"NT-Domain"] == b"A.LAB"
    assert parse_request(frames[1])[b"NT-Domain"] == b"B.LAB"


def test_protocol_stream_rejects_incomplete_or_oversized_request():
    request = build_request(
        username=b"alice",
        domain=b"A.LAB",
        challenge=b"12345678",
        nt_response=b"A" * 24,
    )

    try:
        split_protocol_requests(request[:-3])
    except ValueError:
        pass
    else:
        raise AssertionError("incomplete request must fail closed")

    try:
        split_protocol_requests(request + b"x" * (MAX_REQUEST_BYTES * 8))
    except ValueError:
        pass
    else:
        raise AssertionError("oversized stream must fail closed")
