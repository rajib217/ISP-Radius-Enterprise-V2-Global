#!/usr/bin/env bash
set -euo pipefail

INVENTORY_FILE="${PACKAGE_INVENTORY_FILE:-${RUNNER_TEMP:-/tmp}/ubuntu-24.04-radius-package-inventory.txt}"
mkdir -p "$(dirname "$INVENTORY_FILE")"

{
    . /etc/os-release
    printf 'OS: %s %s (%s)\n' "$NAME" "$VERSION_ID" "$VERSION_CODENAME"
    printf 'Architecture: %s\n' "$(dpkg --print-architecture)"
    printf '\nAPT policy:\n'
    apt-cache policy freeradius freeradius-config freeradius-rest freeradius-utils freeradius-common samba-common-bin winbind
    printf '\nInstalled package versions:\n'
    dpkg-query -W -f='${binary:Package} ${Version} ${Architecture}\n' \
        freeradius freeradius-config freeradius-rest freeradius-utils freeradius-common samba-common-bin winbind
    printf '\nFreeRADIUS version:\n'
    freeradius -v
    printf '\nSamba helper versions:\n'
    winbindd --version
    printf '\nntlm_auth path:\n'
    command -v ntlm_auth
} | tee "$INVENTORY_FILE"

. /etc/os-release
if [[ "$VERSION_ID" != "24.04" || "$VERSION_CODENAME" != "noble" ]]; then
    echo "ERROR: Expected Ubuntu 24.04 LTS (Noble), detected $PRETTY_NAME." >&2
    exit 1
fi

if [[ "$(dpkg --print-architecture)" != "amd64" ]]; then
    echo "ERROR: Initial supported architecture is amd64 only." >&2
    exit 1
fi

if ! freeradius -v 2>&1 | grep -Eq 'FreeRADIUS Version 3\.2\.[0-9]+'; then
    echo "ERROR: Ubuntu package is not FreeRADIUS 3.2.x." >&2
    exit 1
fi

REST_MODULE="$(find /usr/lib -type f -name 'rlm_rest.so' -print -quit)"
if [[ -z "$REST_MODULE" ]]; then
    echo "ERROR: freeradius-rest package did not install rlm_rest.so." >&2
    exit 1
fi
if ldd "$REST_MODULE" | grep -q 'not found'; then
    echo "ERROR: rlm_rest.so has unresolved shared-library dependencies." >&2
    ldd "$REST_MODULE" >&2
    exit 1
fi

for command_name in ntlm_auth winbindd; do
    command -v "$command_name" >/dev/null 2>&1 || {
        echo "ERROR: Required Samba/Winbind executable is missing: $command_name" >&2
        exit 1
    }
done

CONFIG_FILE="$(dpkg-query -L freeradius-config | grep -E '/radiusd\\.conf
echo "PASS: Ubuntu 24.04 amd64 FreeRADIUS, REST module and Samba/Winbind package smoke test"
 | head -n 1 || true)"
if [[ -z "$CONFIG_FILE" || ! -f "$CONFIG_FILE" ]]; then
    echo "ERROR: freeradius-config did not provide an installed radiusd.conf." >&2
    echo "Package-owned configuration paths:" >&2
    dpkg-query -L freeradius-config >&2
    echo "Existing FreeRADIUS configuration paths:" >&2
    find /etc -maxdepth 4 -iname '*radius*' -print >&2 || true
    exit 1
fi
CONFIG_DIR="$(dirname "$CONFIG_FILE")"

echo "Checking Ubuntu-packaged FreeRADIUS active configuration at $CONFIG_DIR"
freeradius -XC -d "$CONFIG_DIR"

echo "PASS: Ubuntu 24.04 amd64 FreeRADIUS, REST module and Samba/Winbind package smoke test"
