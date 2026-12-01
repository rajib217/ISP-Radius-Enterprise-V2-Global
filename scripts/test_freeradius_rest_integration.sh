#!/usr/bin/env bash
set -euo pipefail

IMAGE="${FREERADIUS_TEST_IMAGE:-freeradius/freeradius-server:3.2.11@sha256:41846934e7c38c17ac43be6a9e66413849a63d76d6457c1683822063f8392219}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
CONTAINER="isp-radius-freeradius-test-$$"
MOCK_PID=""

cleanup() {
    if [[ -n "$MOCK_PID" ]]; then
        kill "$MOCK_PID" >/dev/null 2>&1 || true
        wait "$MOCK_PID" 2>/dev/null || true
    fi
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

command -v docker >/dev/null 2>&1 || {
    echo "ERROR: Docker is required for the FreeRADIUS integration test." >&2
    exit 127
}
command -v python3 >/dev/null 2>&1 || {
    echo "ERROR: Python 3 is required for the mock REST API." >&2
    exit 127
}

echo "Pulling pinned FreeRADIUS test image: $IMAGE"
docker pull "$IMAGE"

seed="$(docker create "$IMAGE")"
mkdir -p "$WORK/raddb"
docker cp "$seed:/etc/raddb/." "$WORK/raddb/"
docker rm "$seed" >/dev/null

CONFIG="$WORK/raddb"
mkdir -p "$CONFIG/sites-enabled" "$CONFIG/mods-enabled"
if [[ ! -d "$CONFIG/mods-available" ]]; then
    echo "ERROR: FreeRADIUS mods-available directory is missing." >&2
    exit 1
fi

# Use the production REST module as the source, changing only the transport
# and pool startup behavior for this isolated HTTP mock test.
python3 - "$ROOT/deploy/freeradius/3.2/mods-available/rest_isp_radius" \
    "$CONFIG/mods-available/rest_isp_radius" <<'PY'
from pathlib import Path
import re
import sys

source = Path(sys.argv[1]).read_text()
source = source.replace(
    "https://127.0.0.1:8443",
    "http://127.0.0.1:18080",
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
    # Do not require the mock API to be reachable during module instantiation.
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

# Keep only the modules required by this isolated policy. This prevents unrelated
# default modules (for example EAP and preprocess) from imposing unrelated setup.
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

echo "Checking active FreeRADIUS configuration"
docker run --rm --network host \
    -v "$CONFIG:/etc/raddb" \
    --entrypoint freeradius \
    "$IMAGE" -XC -d /etc/raddb

python3 "$ROOT/tests/integration/freeradius_mock_api.py" \
    >"$WORK/mock-api.log" 2>&1 &
MOCK_PID=$!

python3 - <<'PY'
import time
import urllib.request

for _ in range(50):
    try:
        urllib.request.urlopen("http://127.0.0.1:18080/", timeout=0.2)
    except Exception as exc:
        if getattr(exc, "code", None) == 404:
            break
        time.sleep(0.1)
    else:
        break
else:
    raise SystemExit("Mock REST API did not start")
PY

docker run -d --name "$CONTAINER" --network host \
    -v "$CONFIG:/etc/raddb" \
    --entrypoint freeradius \
    "$IMAGE" -X -d /etc/raddb >/dev/null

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
        radclient -r 1 -t 3 "127.0.0.1:${port}" "$packet_type" testing123 2>&1 || true)"
    if ! grep -Fq "$expected" <<<"$output"; then
        echo "ERROR: Expected $expected from $packet_type on port $port." >&2
        echo "$output" >&2
        docker logs "$CONTAINER" >&2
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

echo "FreeRADIUS REST integration checks passed against $IMAGE"
