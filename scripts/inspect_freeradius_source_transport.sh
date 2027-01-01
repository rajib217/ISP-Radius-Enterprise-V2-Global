#!/usr/bin/env bash
set -euo pipefail

OUTPUT_FILE="${PACKAGE_SOURCE_REPORT:-${RUNNER_TEMP:-/tmp}/freeradius-source-transport-inspection.txt}"
WORK_DIR="${RUNNER_TEMP:-/tmp}/freeradius-source-inspection"
mkdir -p "$WORK_DIR" "$(dirname "$OUTPUT_FILE")"
: > "$OUTPUT_FILE"

. /etc/os-release
[[ "${VERSION_ID:-}" == "24.04" && "${VERSION_CODENAME:-}" == "noble" ]] || {
    echo "ERROR: source inspection requires Ubuntu 24.04 Noble." >&2
    exit 1
}
[[ "$(dpkg --print-architecture)" == "amd64" ]] || {
    echo "ERROR: source inspection baseline is amd64 only." >&2
    exit 1
}

BINARY_VERSION="$(dpkg-query -W -f='${Version}' freeradius)"
SOURCE_LIST="/etc/apt/sources.list.d/ubuntu.sources"
[[ -r "$SOURCE_LIST" ]] || {
    echo "ERROR: expected Ubuntu deb822 source file $SOURCE_LIST." >&2
    exit 1
}

# Enable source repositories without changing the runner's binary repository
# definitions. This file exists only for this ephemeral CI job.
sudo awk '
    /^Types:[[:space:]]*deb[[:space:]]*$/ { sub(/^Types:[[:space:]]*deb/, "Types: deb-src") }
    { print }
' "$SOURCE_LIST" | sudo tee /etc/apt/sources.list.d/ubuntu-source-inspection.sources >/dev/null
sudo apt-get update
cd "$WORK_DIR"
apt-get source "freeradius=$BINARY_VERSION"

SOURCE_DIR="$(find "$WORK_DIR" -mindepth 1 -maxdepth 1 -type d -name 'freeradius-*' -print -quit)"
[[ -n "$SOURCE_DIR" ]] || {
    echo "ERROR: exact FreeRADIUS source tree was not unpacked." >&2
    exit 1
}
SOURCE_VERSION="$(dpkg-parsechangelog -l "$SOURCE_DIR/debian/changelog" -S Version)"
[[ "$SOURCE_VERSION" == "$BINARY_VERSION" ]] || {
    echo "ERROR: source version $SOURCE_VERSION does not match binary $BINARY_VERSION." >&2
    exit 1
}

{
    printf 'OS: %s %s (%s)\n' "$NAME" "$VERSION_ID" "$VERSION_CODENAME"
    printf 'Architecture: %s\n' "$(dpkg --print-architecture)"
    printf 'Binary package version: %s\n' "$BINARY_VERSION"
    printf 'Source package version: %s\n' "$SOURCE_VERSION"
    printf '\nSource package patch series:\n'
    if [[ -f "$SOURCE_DIR/debian/patches/series" ]]; then
        cat "$SOURCE_DIR/debian/patches/series"
    else
        printf '(no debian/patches/series file)\n'
    fi
    printf '\nSource archive checksums:\n'
    find "$WORK_DIR" -maxdepth 1 -type f \
        \( -name '*.dsc' -o -name '*.orig.tar.*' -o -name '*.debian.tar.*' \) \
        -print0 | sort -z | xargs -0 -r sha256sum
    printf '\nRelevant source context (manual review evidence, not a verdict):\n'
    grep -R -n -I -C 6 -E 'ntlm_auth|nt-response|--challenge|ntlm-server-1|radius_exec_program|radius_start_program|execvp|execve|execv|popen|fork|argv' \
        "$SOURCE_DIR/src/modules/rlm_mschap" "$SOURCE_DIR/src/lib/util" "$SOURCE_DIR/doc" "$SOURCE_DIR/debian/patches" \
        2>/dev/null || true
    printf '\nInterpretation boundary:\n'
    printf 'This report indexes exact-version source evidence. It does not prove that rlm_mschap natively supports Samba ntlm-server-1 stdio, nor does it approve a helper invocation. Review source and package patches manually, then require runtime process-visibility and identity-handoff tests.\n'
} | tee "$OUTPUT_FILE"

echo "PASS: exact FreeRADIUS source package retrieved and indexed: $BINARY_VERSION"
