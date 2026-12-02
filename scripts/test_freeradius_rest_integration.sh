#!/usr/bin/env bash
set -euo pipefail

IMAGE="${FREERADIUS_TEST_IMAGE:-freeradius/freeradius-server:3.2.11@sha256:41846934e7c38c17ac43be6a9e66413849a63d76d6457c1683822063f8392219}"
MOCK_IMAGE="${FREERADIUS_MOCK_IMAGE:-python:3.12-slim}"
CONFIG_SOURCE_PATH="${FREERADIUS_CONFIG_SOURCE_PATH:-/etc/raddb}"
CONFIG_MOUNT_PATH="${FREERADIUS_CONFIG_MOUNT_PATH:-/etc/raddb}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
CONTAINER="isp-radius-freeradius-test-$$"
MOCK_CONTAINER="${CONTAINER}-mock"
NETWORK="${CONTAINER}-network"

cleanup() {
    docker rm -f "$CONTAINER" "$MOCK_CONTAINER" >/dev/null 2>&1 || true
    docker network rm "$NETWORK" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

command -v docker >/dev/null 2>&1 || {
    echo "ERROR: Docker is required for the FreeRADIUS integration test." >&2
    exit 127
}
command -v python3 >/dev/null 2>&1 || {
    echo "ERROR: Python 3 is required to prepare the test configuration." >&2
    exit 127
}

echo "Pulling pinned FreeRADIUS test image: $IMAGE"
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
    docker pull "$IMAGE"
fi
docker pull "$MOCK_IMAGE"
docker network create "$NETWORK" >/dev/null

seed="$(docker create "$IMAGE")"
mkdir -p "$WORK/raddb"
docker cp "$seed:$CONFIG_SOURCE_PATH/." "$WORK/raddb/"
docker rm "$seed" >/dev/null

CONFIG="$WORK/raddb"
mkdir -p "$CONFIG/sites-enabled" "$CONFIG/mods-enabled"

# Debug mode prints received RADIUS attributes. Explicitly enable FreeRADIUS
# secret suppression in this disposable test config before sending PAP traffic.
python3 - "$CONFIG/radiusd.conf" <<'PY'
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
config = path.read_text()
match = re.search(r"(?ms)^([ \\t]*log[ \\t]*\\{)(.*?)(^[ \\t]*\\})", config)
if not match:
    raise SystemExit(f"No log {{...}} section found in {path}")
body = match.group(2)
directive = re.compile(r"(?m)^[ \\t]*#?[ \\t]*suppress_secrets[ \\t]*=[^\\n]*")
if directive.search(body):
    body = directive.sub("    suppress_secrets = yes", body, count=1)
else:
    body = "\\n    suppress_secrets = yes" + body
config = config[:match.start(2)] + body + config[match.end(2):]
path.write_text(config)
if not re.search(r"(?m)^\\s*suppress_secrets\\s*=\\s*yes\\s*$", body):
    raise SystemExit("Failed to enable FreeRADIUS debug secret suppression")
PY
if [[ ! -d "$CONFIG/mods-available" ]]; then
    echo "ERROR: FreeRADIUS mods-available directory is missing." >&2
    exit 1
fi

# Use the production REST module as the source, changing only the transport
# for this isolated mock test. Production remains HTTPS with certificate checks.
python3 - "$ROOT/deploy/freeradius/3.2/mods-available/rest_isp_radius" \
    "$CONFIG/mods-available/rest_isp_radius" <<'PY'
from pathlib import Path
import re
import sys

source = Path(sys.argv[1]).read_text()
source = source.replace(
    "https://127.0.0.1:8443",
    "http://freeradius-mock:18080",
)
source = re.sub(
    r"(?ms)^[ \t]*tls[ \t]*\{\n.*?^[ \t]*\}\n",
    "",
    source,
)
source = re.sub(r"(?m)^[ \t]*tls[ \t]*=[ \t]*\$\{\.\.tls\}[ \t]*\n", "", source)
source = source.rstrip()
if not source.endswith("}"):
    raise SystemExit("REST module source does not end with its instance block")
source = source[:-1] + """
    # The mock API is started separately; do not connect during module startup.
    pool {
        start = 0
        min = 0
        max = 4
        spare = 1
    }
}
"""
Path(sys.argv[2]).write_text(source)
PY

# Keep only the modules required by this isolated policy.
find "$CONFIG/mods-enabled" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
ln -s ../mods-available/expr "$CONFIG/mods-enabled/expr"
ln -s ../mods-available/always "$CONFIG/mods-enabled/reject"
ln -s ../mods-available/rest_isp_radius "$CONFIG/mods-enabled/rest_isp_radius"

# The actual production policy fragment is wrapped in a dedicated test server.
{
    cat <<'EOF'
server isp_radius_integration {
    listen {
        type = auth
        ipaddr = 127.0.0.1
        port = 18120
    }
    listen {
        type = acct
        ipaddr = 127.0.0.1
        port = 18130
    }
EOF
    cat "$ROOT/deploy/freeradius/3.2/sites-available/isp-radius-auth"
    printf '\n}\n'
} > "$CONFIG/sites-available/isp_radius_integration"

find "$CONFIG/sites-enabled" -mindepth 1 -maxdepth 1 -exec rm -f {} +
ln -s ../sites-available/isp_radius_integration \
    "$CONFIG/sites-enabled/isp_radius_integration"

cat > "$CONFIG/clients.conf" <<'EOF'
client integration_test {
    ipaddr = 127.0.0.1
    secret = testing123
}
EOF

echo "Starting isolated mock REST API"
docker run -d --name "$MOCK_CONTAINER" --network "$NETWORK" \
    --network-alias freeradius-mock \
    -v "$ROOT/tests/integration:/app:ro" \
    --entrypoint python3 "$MOCK_IMAGE" /app/freeradius_mock_api.py >/dev/null

mock_ready=0
for _ in $(seq 1 50); do
    if docker logs "$MOCK_CONTAINER" 2>&1 | grep -q "Mock REST API ready"; then
        mock_ready=1
        break
    fi
    if ! docker inspect -f '{{.State.Running}}' "$MOCK_CONTAINER" 2>/dev/null | grep -q true; then
        docker logs "$MOCK_CONTAINER" >&2
        exit 1
    fi
    sleep 0.2
done
if [[ "$mock_ready" -ne 1 ]]; then
    docker logs "$MOCK_CONTAINER" >&2
    echo "ERROR: Mock REST API did not become ready." >&2
    exit 1
fi

echo "Checking active FreeRADIUS configuration"
docker run --rm --network "$NETWORK" \
    -v "$CONFIG:$CONFIG_MOUNT_PATH" \
    --entrypoint freeradius \
    "$IMAGE" -XC -d "$CONFIG_MOUNT_PATH"

docker run -d --name "$CONTAINER" --network "$NETWORK" \
    -v "$CONFIG:$CONFIG_MOUNT_PATH" \
    --entrypoint freeradius \
    "$IMAGE" -X -d "$CONFIG_MOUNT_PATH" >/dev/null

ready=0
for _ in $(seq 1 50); do
    if docker logs "$CONTAINER" 2>&1 | grep -q "Ready to process requests"; then
        ready=1
        break
    fi
    if ! docker inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null | grep -q true; then
        docker logs "$CONTAINER" >&2
        exit 1
    fi
    sleep 0.2
done
if [[ "$ready" -ne 1 ]]; then
    docker logs "$CONTAINER" >&2
    echo "ERROR: FreeRADIUS did not become ready." >&2
    exit 1
fi

run_radius() {
    local port="$1"
    local packet_type="$2"
    local expected="$3"
    local packet="$4"
    local output
    output="$(printf '%s\n' "$packet" | docker exec -i "$CONTAINER" \
        radclient -r 1 -t 8 "127.0.0.1:${port}" "$packet_type" testing123 2>&1 || true)"
    if ! grep -Fq "$expected" <<<"$output"; then
        echo "ERROR: Expected $expected from $packet_type on port $port." >&2
        echo "$output" >&2
        docker logs "$CONTAINER" >&2
        docker logs "$MOCK_CONTAINER" >&2
        exit 1
    fi
    echo "PASS: $expected"
}

PAP_PACKET=$'User-Name = "integration-user"\nUser-Password = "correct-test-password"\nNAS-IP-Address = 127.0.0.1\nNAS-Port = 1'
run_radius 18120 auth "Access-Accept" "$PAP_PACKET"

BAD_PASSWORD_PACKET=$'User-Name = "integration-user"\nUser-Password = "wrong-test-password"\nNAS-IP-Address = 127.0.0.1\nNAS-Port = 1'
run_radius 18120 auth "Access-Reject" "$BAD_PASSWORD_PACKET"

CHAP_PACKET=$'User-Name = "integration-user"\nCHAP-Password = 0x010123456789abcdef0123456789abcdef\nCHAP-Challenge = 0x0123456789abcdef0123456789abcdef'
run_radius 18120 auth "Access-Reject" "$CHAP_PACKET"

MSCHAP_PACKET=$'User-Name = "integration-user"\nMS-CHAP-Challenge = 0x0123456789abcdef0123456789abcdef\nMS-CHAP2-Response = 0x00000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000'
run_radius 18120 auth "Access-Reject" "$MSCHAP_PACKET"

EAP_PACKET=$'User-Name = "integration-user"\nEAP-Message = 0x02000005\nMessage-Authenticator = 0x00000000000000000000000000000000'
run_radius 18120 auth "Access-Reject" "$EAP_PACKET"

ACCOUNTING_PACKET=$'User-Name = "integration-user"\nAcct-Status-Type = Start\nAcct-Session-Id = "integration-session"\nAcct-Delay-Time = 0'
run_radius 18130 acct "Accounting-Response" "$ACCOUNTING_PACKET"

# Verify that FreeRADIUS debug output did not disclose the synthetic PAP secret.
if docker logs "$CONTAINER" 2>&1 | grep -Fq "correct-test-password"; then
    echo "ERROR: FreeRADIUS debug output exposed the PAP test password." >&2
    exit 1
fi

echo "FreeRADIUS REST integration checks passed against $IMAGE"
