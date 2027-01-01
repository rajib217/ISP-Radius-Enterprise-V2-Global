#!/usr/bin/env bash
set -euo pipefail
OUTPUT_FILE="${SAMBA_SOURCE_REPORT:-${RUNNER_TEMP:-/tmp}/samba-ntlm-server-source-inspection.txt}"
WORK_DIR="${RUNNER_TEMP:-/tmp}/samba-source-inspection"
mkdir -p "$WORK_DIR" "$(dirname "$OUTPUT_FILE")"
: > "$OUTPUT_FILE"
. /etc/os-release
[[ "${VERSION_ID:-}" == "24.04" && "${VERSION_CODENAME:-}" == "noble" ]] || { echo "ERROR: requires Ubuntu 24.04 Noble." >&2; exit 1; }
[[ "$(dpkg --print-architecture)" == "amd64" ]] || { echo "ERROR: baseline is amd64 only." >&2; exit 1; }
SAMBA_VERSION="$(dpkg-query -W -f='${Version}' samba-common-bin)"
WINBIND_VERSION="$(dpkg-query -W -f='${Version}' winbind)"
[[ "$SAMBA_VERSION" == "$WINBIND_VERSION" ]] || { echo "ERROR: samba-common-bin and winbind versions differ." >&2; exit 1; }
SOURCE_LIST="/etc/apt/sources.list.d/ubuntu.sources"
[[ -r "$SOURCE_LIST" ]] || { echo "ERROR: expected $SOURCE_LIST." >&2; exit 1; }
if [[ ! -r /etc/apt/sources.list.d/ubuntu-source-inspection.sources ]]; then
    sudo awk '/^Types:[[:space:]]*deb[[:space:]]*$/ { sub(/^Types:[[:space:]]*deb/, "Types: deb-src") } { print }' "$SOURCE_LIST" | sudo tee /etc/apt/sources.list.d/ubuntu-source-inspection.sources >/dev/null
    sudo apt-get update
fi
cd "$WORK_DIR"
apt-get source "samba=$SAMBA_VERSION"
SOURCE_DIR="$(find "$WORK_DIR" -mindepth 1 -maxdepth 1 -type d -name 'samba-*' -print -quit)"
[[ -n "$SOURCE_DIR" ]] || { echo "ERROR: exact Samba source tree missing." >&2; exit 1; }
NTLM_AUTH_SOURCE="$SOURCE_DIR/source3/utils/ntlm_auth.c"
[[ -r "$NTLM_AUTH_SOURCE" ]] || { echo "ERROR: ntlm_auth source missing." >&2; exit 1; }
grep -Fq 'manage_ntlm_server_1_request' "$NTLM_AUTH_SOURCE" || { echo "ERROR: ntlm-server-1 handler missing." >&2; exit 1; }
grep -Fq 'manage_ntlm_change_password_1_request' "$NTLM_AUTH_SOURCE" || { echo "ERROR: password-change handler missing." >&2; exit 1; }
SOURCE_VERSION="$(dpkg-parsechangelog -l "$SOURCE_DIR/debian/changelog" -S Version)"
[[ "$SOURCE_VERSION" == "$SAMBA_VERSION" ]] || { echo "ERROR: source version $SOURCE_VERSION != binary $SAMBA_VERSION." >&2; exit 1; }
{
    printf 'OS: %s %s (%s)\n' "$NAME" "$VERSION_ID" "$VERSION_CODENAME"
    printf 'Architecture: %s\n' "$(dpkg --print-architecture)"
    printf 'samba-common-bin binary version: %s\n' "$SAMBA_VERSION"
    printf 'winbind binary version: %s\n' "$WINBIND_VERSION"
    printf 'Samba source package version: %s\n' "$SOURCE_VERSION"
    printf '\nSource package patch series:\n'
    if [[ -f "$SOURCE_DIR/debian/patches/series" ]]; then cat "$SOURCE_DIR/debian/patches/series"; else printf '(no debian/patches/series file)\n'; fi
    printf '\nSource archive checksums:\n'
    find "$WORK_DIR" -maxdepth 1 -type f \( -name '*.dsc' -o -name '*.orig.tar.*' -o -name '*.debian.tar.*' \) -print0 | sort -z | xargs -0 -r sha256sum
    printf '\nComplete ntlm-server-1 handler (manual review evidence):\n'
    awk '
        /^static void manage_ntlm_server_1_request\(enum/ { in_handler = 1 }
        in_handler { print }
        /^static void manage_ntlm_change_password_1_request\(enum/ { if (in_handler) exit }
    ' "$NTLM_AUTH_SOURCE"
    printf '\nAdditional helper and privilege references:\n'
    grep -n -I -C 8 -E 'winbindd_privileged|NTLM_SERVER_1|NTLM_CHANGE_PASSWORD_1' "$NTLM_AUTH_SOURCE" 2>/dev/null || true
    printf '\nInterpretation boundary:\n'
    printf 'This report indexes exact-version Samba source and Debian patches. It does not establish FreeRADIUS integration compatibility, tenant-safe principal mapping, runtime behavior, or production approval. Review request/response framing, exit status, key material and privilege checks, then verify them in the isolated two-domain lab.\n'
} | tee "$OUTPUT_FILE"
echo "PASS: exact Samba source package retrieved and indexed: $SAMBA_VERSION"
