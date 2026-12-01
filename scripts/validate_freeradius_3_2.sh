#!/usr/bin/env bash
set -euo pipefail

FREERADIUS_BIN="${FREERADIUS_BIN:-freeradius}"
FREERADIUS_CONFIG_DIR="${FREERADIUS_CONFIG_DIR:-/etc/freeradius/3.0}"

if ! command -v "$FREERADIUS_BIN" >/dev/null 2>&1; then
    printf 'ERROR: FreeRADIUS executable not found: %s\n' "$FREERADIUS_BIN" >&2
    exit 127
fi

if [[ ! -d "$FREERADIUS_CONFIG_DIR" ]]; then
    printf 'ERROR: FreeRADIUS configuration directory not found: %s\n' "$FREERADIUS_CONFIG_DIR" >&2
    exit 2
fi

if ! version_output="$("$FREERADIUS_BIN" -v 2>&1)"; then
    printf 'ERROR: Unable to read FreeRADIUS version.\n%s\n' "$version_output" >&2
    exit 3
fi

if ! grep -Eq 'FreeRADIUS Version 3\.2\.[0-9]+' <<<"$version_output"; then
    printf 'ERROR: This deployment validator requires FreeRADIUS 3.2.x. Detected:\n%s\n' "$version_output" >&2
    exit 4
fi

printf '%s\n' "$version_output"
printf 'Checking active configuration in %s\n' "$FREERADIUS_CONFIG_DIR"

exec "$FREERADIUS_BIN" -XC -d "$FREERADIUS_CONFIG_DIR"
