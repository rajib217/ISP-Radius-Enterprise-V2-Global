#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${1:-http://127.0.0.1:8000}"
BASE_URL="${BASE_URL%/}"

if [[ "$BASE_URL" == http://* ]]; then
    case "$BASE_URL" in
        http://127.0.0.1|http://127.0.0.1:*|http://localhost|http://localhost:*) ;;
        *)
            printf 'ERROR: Non-local API smoke tests require HTTPS.\\n' >&2
            exit 2
            ;;
    esac
elif [[ "$BASE_URL" != https://* ]]; then
    printf 'ERROR: API smoke-test URL must use HTTPS or local HTTP.\\n' >&2
    exit 2
fi

command -v curl >/dev/null 2>&1 || {
    printf 'ERROR: curl is required.\n' >&2
    exit 2
}
command -v python3 >/dev/null 2>&1 || {
    printf 'ERROR: python3 is required.\n' >&2
    exit 2
}

check_json() {
    local path="$1"
    local expected="$2"
    local response
    response="$(curl --fail --silent --show-error --max-time 5 "$BASE_URL$path")"
    printf '%s' "$response" | python3 -c '
import json
import sys
data = json.load(sys.stdin)
expected_key, expected_value = sys.argv[1].split("=", 1)
if data.get(expected_key) != expected_value:
    raise SystemExit(f"unexpected response: {data!r}")
' "$expected"
    printf 'PASS  %s\n' "$path"
}

printf 'ISP RADIUS API smoke test: %s\n' "$BASE_URL"
check_json "/health/live" "status=ok"
check_json "/health/ready" "status=ready"

capabilities="$(curl --fail --silent --show-error --max-time 5 "$BASE_URL/radius/capabilities")"
printf '%s' "$capabilities" | python3 -c '
import json
import sys
data = json.load(sys.stdin)
if not isinstance(data, dict) or not data:
    raise SystemExit("RADIUS capability response is empty or invalid")
'
printf 'PASS  /radius/capabilities (valid JSON)\n'
printf 'Smoke test passed. This does not validate subscriber credentials or NAS interoperability.\n'
